"""BarentsWatch（Kystverket，NLOD，OAuth2 client_credentials）即時 AIS 資料來源轉接器。"""

from __future__ import annotations

import json
import os
import urllib.parse
from collections.abc import Mapping
from datetime import datetime, timedelta

from api.ais_sources.grid import dedupe_records, split_antimeridian_bbox
from api.ais_sources.http_client import (
    DEFAULT_TIMEOUT_S,
    HttpRequest,
    HttpTransport,
    UrllibHttpTransport,
    empty_batch,
    http_status_severity,
    parse_iso_utc,
    parse_json_payload,
    parse_mmsi,
    parse_optional_float,
    parse_optional_str,
    parse_ship_type,
    utc_now,
    validate_lat_lon,
    validate_positive_timeout,
)
from api.ais_sources.models import (
    AisBatch,
    AisBatchMetadata,
    AisRecord,
    AreaQuery,
    BBox,
)

BARENTSWATCH_TOKEN_URL = "https://id.barentswatch.no/connect/token"
BARENTSWATCH_COMBINED_URL = (
    "https://live.ais.barentswatch.no/v1/latest/combined"
    "?modelType=Simple&modelFormat=Json"
)
BARENTSWATCH_ATTRIBUTION = (
    "BarentsWatch / Kystverket — Norwegian Licence for Open Government Data "
    "(NLOD) (https://data.norge.no/nlod)"
)
BARENTSWATCH_CLIENT_ID_ENV = "BARENTSWATCH_CLIENT_ID"
BARENTSWATCH_CLIENT_SECRET_ENV = "BARENTSWATCH_CLIENT_SECRET"

DEFAULT_TOKEN_REFRESH_MARGIN_S = 60.0
DEFAULT_TOKEN_EXPIRES_IN_S = 3600.0
# 權杖有效期上限 24 小時，避免極端 expires_in 造成 timedelta 溢位
MAX_TOKEN_TTL_S = 86_400.0


def _bbox_polygon_payload(bbox: BBox) -> bytes:
    """依 BarentsWatch combined API 規格產生閉合 GeoJSON Polygon 查詢本文（[lon, lat]）。"""
    ring = [
        [bbox.min_lon, bbox.min_lat],
        [bbox.max_lon, bbox.min_lat],
        [bbox.max_lon, bbox.max_lat],
        [bbox.min_lon, bbox.max_lat],
        [bbox.min_lon, bbox.min_lat],
    ]
    body = {"geometry": {"type": "Polygon", "coordinates": [ring]}}
    return json.dumps(body).encode("utf-8")


def _parse_combined_records(
    payload: object,
    *,
    received_at: datetime,
) -> list[AisRecord]:
    """解析 BarentsWatch Simple Json 回應陣列為標準化 AisRecord。"""
    if not isinstance(payload, list):
        raise ValueError("BarentsWatch combined payload must be a JSON array")

    records: list[AisRecord] = []
    for item in payload:
        if not isinstance(item, dict):
            continue
        mmsi = parse_mmsi(item.get("mmsi"))
        position_at = parse_iso_utc(item.get("msgtime"))
        coords = validate_lat_lon(
            parse_optional_float(item.get("latitude")),
            parse_optional_float(item.get("longitude")),
        )
        if mmsi is None or position_at is None or coords is None:
            continue
        lat, lon = coords
        records.append(
            AisRecord(
                mmsi=mmsi,
                position_at=position_at,
                received_at=received_at,
                lat=lat,
                lon=lon,
                sog=parse_optional_float(item.get("speedOverGround")),
                cog=parse_optional_float(item.get("courseOverGround")),
                ship_type=parse_ship_type(item.get("shipType")),
                name=parse_optional_str(item.get("name")),
                source="barentswatch",
                station=None,
            )
        )
    return records


class BarentsWatchAdapter:
    """存取挪威官方 BarentsWatch 即時 AIS API；缺省憑證時安全略過且不外洩機密。"""

    # 內部已實作跨國際換日線分段 Polygon 查詢，避免路由器重複拆分
    handles_antimeridian: bool = True

    def __init__(
        self,
        *,
        client_id: str | None = None,
        client_secret: str | None = None,
        transport: HttpTransport | None = None,
        token_refresh_margin_s: float = DEFAULT_TOKEN_REFRESH_MARGIN_S,
        timeout_s: float = DEFAULT_TIMEOUT_S,
    ) -> None:
        self._client_id = parse_optional_str(client_id)
        self._client_secret = parse_optional_str(client_secret)
        self._transport: HttpTransport = (
            transport if transport is not None else UrllibHttpTransport()
        )
        margin = parse_optional_float(token_refresh_margin_s)
        if margin is None or margin < 0.0:
            raise ValueError(
                "token_refresh_margin_s must be a non-negative finite number"
            )
        self._token_refresh_margin_s = margin
        self._timeout_s = validate_positive_timeout(timeout_s)
        self._access_token: str | None = None
        self._token_refresh_at: datetime | None = None

    def __repr__(self) -> str:
        # 避免物件表示字串意外輸出 client_secret 或 access_token
        return f"BarentsWatchAdapter(configured={self.is_configured})"

    @classmethod
    def from_env(
        cls,
        *,
        env: Mapping[str, str] | None = None,
        transport: HttpTransport | None = None,
        token_refresh_margin_s: float = DEFAULT_TOKEN_REFRESH_MARGIN_S,
        timeout_s: float = DEFAULT_TIMEOUT_S,
    ) -> BarentsWatchAdapter:
        """僅自環境變數 BARENTSWATCH_CLIENT_ID / BARENTSWATCH_CLIENT_SECRET 建立轉接器。"""
        source_env = os.environ if env is None else env
        return cls(
            client_id=source_env.get(BARENTSWATCH_CLIENT_ID_ENV),
            client_secret=source_env.get(BARENTSWATCH_CLIENT_SECRET_ENV),
            transport=transport,
            token_refresh_margin_s=token_refresh_margin_s,
            timeout_s=timeout_s,
        )

    @property
    def name(self) -> str:
        return "barentswatch"

    @property
    def is_configured(self) -> bool:
        return self._client_id is not None and self._client_secret is not None

    def _clear_token(self) -> None:
        self._access_token = None
        self._token_refresh_at = None

    def _acquire_token(
        self,
        now_utc: datetime,
    ) -> tuple[str | None, int | None, int | None]:
        """取得或重用快取的 OAuth2 bearer token；錯誤時不暴露任何機密與回應本文。"""
        if (
            self._access_token is not None
            and self._token_refresh_at is not None
            and now_utc < self._token_refresh_at
        ):
            return self._access_token, None, None

        assert self._client_id is not None
        assert self._client_secret is not None
        form_body = urllib.parse.urlencode(
            {
                "grant_type": "client_credentials",
                "scope": "ais",
                "client_id": self._client_id,
                "client_secret": self._client_secret,
            }
        ).encode("utf-8")
        resp = self._transport.send(
            HttpRequest(
                method="POST",
                url=BARENTSWATCH_TOKEN_URL,
                headers={
                    "Content-Type": "application/x-www-form-urlencoded",
                    "Accept": "application/json",
                },
                body=form_body,
                timeout_s=self._timeout_s,
            )
        )
        if not (200 <= resp.status_code < 300):
            self._clear_token()
            return None, resp.status_code, resp.retry_after_sec(now_utc)

        payload = parse_json_payload(resp.body)
        if not isinstance(payload, dict):
            self._clear_token()
            return None, 502, None

        access_token = parse_optional_str(payload.get("access_token"))
        if access_token is None:
            self._clear_token()
            return None, 502, None

        expires_raw = parse_optional_float(payload.get("expires_in"))
        expires_in_s = (
            min(MAX_TOKEN_TTL_S, expires_raw)
            if expires_raw is not None and expires_raw >= 0.0
            else DEFAULT_TOKEN_EXPIRES_IN_S
        )
        usable_s = max(0.0, expires_in_s - self._token_refresh_margin_s)
        self._access_token = access_token
        self._token_refresh_at = now_utc + timedelta(seconds=usable_s)
        return access_token, None, None

    def fetch(self, area: AreaQuery, *, now: datetime | None = None) -> AisBatch:
        now_utc = utc_now(now)
        if not self.is_configured:
            # 缺省環境變數時回傳 503 空批次，讓路由器安靜跳過而不阻礙平台啟動
            return empty_batch(
                http_status=503,
                attribution=BARENTSWATCH_ATTRIBUTION,
            )

        token, token_error_status, token_retry_after = self._acquire_token(now_utc)
        if token is None:
            return empty_batch(
                http_status=token_error_status,
                retry_after_sec=token_retry_after,
                attribution=BARENTSWATCH_ATTRIBUTION,
            )

        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        segments = split_antimeridian_bbox(area.to_bbox())
        all_records: list[AisRecord] = []
        worst_status: int | None = None
        any_success = False

        for seg in segments:
            resp = self._transport.send(
                HttpRequest(
                    method="POST",
                    url=BARENTSWATCH_COMBINED_URL,
                    headers=headers,
                    body=_bbox_polygon_payload(seg),
                    timeout_s=self._timeout_s,
                )
            )
            if resp.status_code == 401:
                # 伺服器拒絕現有 token 時主動清快取，確保下次抓取重新換證
                self._clear_token()
                return empty_batch(
                    http_status=401,
                    attribution=BARENTSWATCH_ATTRIBUTION,
                )
            if resp.status_code == 429:
                return empty_batch(
                    http_status=429,
                    retry_after_sec=resp.retry_after_sec(now_utc),
                    attribution=BARENTSWATCH_ATTRIBUTION,
                )

            if http_status_severity(resp.status_code) > http_status_severity(worst_status):
                worst_status = resp.status_code

            if not (200 <= resp.status_code < 300):
                continue

            any_success = True
            payload = parse_json_payload(resp.body)
            all_records.extend(
                _parse_combined_records(payload, received_at=now_utc)
            )

        if not any_success:
            return empty_batch(
                http_status=worst_status,
                attribution=BARENTSWATCH_ATTRIBUTION,
            )

        return AisBatch(
            records=dedupe_records(all_records),
            metadata=AisBatchMetadata(
                truncated=False,
                http_status=worst_status,
                retry_after_sec=None,
                attribution=BARENTSWATCH_ATTRIBUTION,
            ),
        )
