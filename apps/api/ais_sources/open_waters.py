"""Open Waters（ais.openwaters.io）GeoJSON 即時 AIS 資料來源轉接器。"""

from __future__ import annotations

import math
from datetime import datetime, timedelta

from api.ais_sources.grid import dedupe_records, split_antimeridian_bbox
from api.ais_sources.http_client import (
    DEFAULT_TIMEOUT_S,
    DEFAULT_USER_AGENT,
    MAX_RETRY_AFTER_SEC,
    HttpRequest,
    HttpTransport,
    UrllibHttpTransport,
    empty_batch,
    http_status_severity,
    join_attributions,
    parse_geojson_point_coords,
    parse_iso_utc,
    parse_json_payload,
    parse_mmsi,
    parse_optional_float,
    parse_optional_str,
    parse_ship_type,
    utc_now,
    validate_non_empty_str,
    validate_positive_timeout,
)
from api.ais_sources.models import (
    AisBatch,
    AisBatchMetadata,
    AisRecord,
    AreaQuery,
)

OPEN_WATERS_VESSELS_URL = "https://ais.openwaters.io/v1/vessels"
DEFAULT_OPEN_WATERS_ATTRIBUTION = "Open Waters AIS (https://openwaters.io/ais/)"
DEFAULT_MIN_POLL_INTERVAL_S = 60.0


def _extract_attributions(payload: dict[str, object]) -> list[str]:
    """依鍵名排序擷取回應 attribution 字典的原文聲明。"""
    raw_attr = payload.get("attribution")
    if not isinstance(raw_attr, dict):
        return []
    values: list[str] = []
    for key in sorted(raw_attr):
        value = raw_attr[key]
        if isinstance(value, str):
            cleaned = value.strip()
            if cleaned:
                values.append(cleaned)
    return values


def _parse_open_waters_features(
    payload: object,
    *,
    received_at: datetime,
) -> tuple[list[AisRecord], bool, list[str]]:
    """解析 Open Waters GeoJSON FeatureCollection；時效僅採用 position_at（絕不使用 seen）。"""
    if not isinstance(payload, dict):
        raise ValueError("Open Waters payload must be a JSON object")
    if payload.get("type") != "FeatureCollection":
        raise ValueError("Open Waters payload must be a GeoJSON FeatureCollection")
    features = payload.get("features")
    if not isinstance(features, list):
        raise ValueError("Open Waters payload must contain a features list")

    truncated = payload.get("truncated") is True
    attributions = _extract_attributions(payload)
    records: list[AisRecord] = []
    for feature in features:
        if not isinstance(feature, dict):
            continue
        coords = parse_geojson_point_coords(feature.get("geometry"))
        if coords is None:
            continue
        lat, lon = coords

        props = feature.get("properties")
        if not isinstance(props, dict):
            continue
        mmsi = parse_mmsi(props.get("mmsi"))
        # 嚴格只取 position_at 作為定位時間；缺漏者略過，絕不以接收時間 seen 頂替
        position_at = parse_iso_utc(props.get("position_at"))
        if mmsi is None or position_at is None:
            continue

        records.append(
            AisRecord(
                mmsi=mmsi,
                position_at=position_at,
                received_at=received_at,
                lat=lat,
                lon=lon,
                sog=parse_optional_float(props.get("sog")),
                cog=parse_optional_float(props.get("cog")),
                ship_type=parse_ship_type(props.get("type")),
                name=parse_optional_str(props.get("name")),
                source="open_waters",
                station=parse_optional_str(props.get("station")),
            )
        )
    return records, truncated, attributions


class OpenWatersAdapter:
    """存取 Open Waters AIS GeoJSON API，內建 >=60 秒輪詢節流與 HTTP 429 退避防護。"""

    # 內部已實作跨國際換日線分段查詢並共享單次輪詢節流計時，避免路由器重複拆分觸發自我 429
    handles_antimeridian: bool = True

    def __init__(
        self,
        *,
        transport: HttpTransport | None = None,
        user_agent: str = DEFAULT_USER_AGENT,
        min_poll_interval_s: float = DEFAULT_MIN_POLL_INTERVAL_S,
        timeout_s: float = DEFAULT_TIMEOUT_S,
    ) -> None:
        self._transport: HttpTransport = (
            transport if transport is not None else UrllibHttpTransport()
        )
        self._user_agent = validate_non_empty_str(user_agent, "user_agent")
        interval = parse_optional_float(min_poll_interval_s)
        if interval is None or interval < 0.0:
            raise ValueError("min_poll_interval_s must be a non-negative finite number")
        self._min_poll_interval_s = interval
        self._timeout_s = validate_positive_timeout(timeout_s)
        self._last_request_at: datetime | None = None
        self._backoff_until: datetime | None = None

    @property
    def name(self) -> str:
        return "open_waters"

    def _headers(self) -> dict[str, str]:
        return {
            "User-Agent": self._user_agent,
            "Accept": "application/geo+json, application/json",
        }

    def _rate_limit_remaining_sec(self, now_utc: datetime) -> int | None:
        """若仍在 429 退避或最小輪詢間隔內，回傳剩餘等待秒數以阻止過密請求。"""
        remaining_values: list[int] = []
        if self._backoff_until is not None and now_utc < self._backoff_until:
            remaining_s = (self._backoff_until - now_utc).total_seconds()
            remaining_values.append(max(1, math.ceil(remaining_s)))
        if self._last_request_at is not None and self._min_poll_interval_s > 0.0:
            elapsed_s = (now_utc - self._last_request_at).total_seconds()
            if elapsed_s < self._min_poll_interval_s:
                remaining_values.append(
                    max(1, math.ceil(self._min_poll_interval_s - elapsed_s))
                )
        return max(remaining_values) if remaining_values else None

    def fetch(self, area: AreaQuery, *, now: datetime | None = None) -> AisBatch:
        now_utc = utc_now(now)
        remaining = self._rate_limit_remaining_sec(now_utc)
        if remaining is not None:
            return empty_batch(
                http_status=429,
                retry_after_sec=remaining,
                attribution=DEFAULT_OPEN_WATERS_ATTRIBUTION,
            )

        self._last_request_at = now_utc
        segments = split_antimeridian_bbox(area.to_bbox())
        headers = self._headers()

        all_records: list[AisRecord] = []
        all_attributions: list[str] = []
        any_truncated = False
        worst_status: int | None = None
        any_success = False

        for seg in segments:
            url = (
                f"{OPEN_WATERS_VESSELS_URL}"
                f"?bbox={seg.min_lat},{seg.min_lon},{seg.max_lat},{seg.max_lon}"
            )
            resp = self._transport.send(
                HttpRequest(
                    method="GET",
                    url=url,
                    headers=headers,
                    timeout_s=self._timeout_s,
                )
            )
            if resp.status_code == 429:
                retry_after = resp.retry_after_sec(now_utc)
                default_backoff = min(
                    MAX_RETRY_AFTER_SEC,
                    max(
                        int(math.ceil(DEFAULT_MIN_POLL_INTERVAL_S)),
                        int(math.ceil(self._min_poll_interval_s)),
                    ),
                )
                backoff_s = min(
                    MAX_RETRY_AFTER_SEC,
                    max(0, retry_after if retry_after is not None else default_backoff),
                )
                if backoff_s > 0:
                    self._backoff_until = now_utc + timedelta(seconds=backoff_s)
                return empty_batch(
                    http_status=429,
                    retry_after_sec=backoff_s,
                    attribution=join_attributions(all_attributions)
                    or DEFAULT_OPEN_WATERS_ATTRIBUTION,
                )

            if http_status_severity(resp.status_code) > http_status_severity(worst_status):
                worst_status = resp.status_code

            if not (200 <= resp.status_code < 300):
                continue

            any_success = True
            payload = parse_json_payload(resp.body)
            seg_records, seg_truncated, seg_attrs = _parse_open_waters_features(
                payload,
                received_at=now_utc,
            )
            all_records.extend(seg_records)
            all_attributions.extend(seg_attrs)
            any_truncated = any_truncated or seg_truncated

        attribution = (
            join_attributions(all_attributions) or DEFAULT_OPEN_WATERS_ATTRIBUTION
        )
        if not any_success:
            return empty_batch(
                http_status=worst_status,
                attribution=attribution,
            )

        return AisBatch(
            records=dedupe_records(all_records),
            metadata=AisBatchMetadata(
                truncated=any_truncated,
                http_status=worst_status,
                retry_after_sec=None,
                attribution=attribution,
            ),
        )
