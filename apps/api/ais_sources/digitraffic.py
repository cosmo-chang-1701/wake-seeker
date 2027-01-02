"""Digitraffic（Fintraffic，CC BY 4.0）即時 AIS 資料來源轉接器。"""

from __future__ import annotations

from datetime import datetime

from api.ais_sources.grid import dedupe_records
from api.ais_sources.http_client import (
    DEFAULT_TIMEOUT_S,
    DEFAULT_USER_AGENT,
    HttpRequest,
    HttpTransport,
    UrllibHttpTransport,
    empty_batch,
    parse_epoch_ms_utc,
    parse_geojson_point_coords,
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
    BBox,
)

DIGITRAFFIC_LOCATIONS_URL = "https://meri.digitraffic.fi/api/ais/v1/locations"
DIGITRAFFIC_VESSELS_URL = "https://meri.digitraffic.fi/api/ais/v1/vessels"
DIGITRAFFIC_ATTRIBUTION = (
    "Fintraffic / digitraffic.fi, CC BY 4.0 "
    "(https://creativecommons.org/licenses/by/4.0/) — normalized"
)


def _parse_vessels_index(payload: object) -> dict[str, tuple[str | None, str | None]]:
    """將 /vessels 靜態船籍陣列整理為 mmsi -> (name, ship_type) 對照表。"""
    if not isinstance(payload, list):
        return {}
    index: dict[str, tuple[str | None, str | None]] = {}
    for item in payload:
        if not isinstance(item, dict):
            continue
        mmsi = parse_mmsi(item.get("mmsi"))
        if mmsi is None:
            continue
        name = parse_optional_str(item.get("name"))
        ship_type = parse_ship_type(item.get("shipType"))
        index[mmsi] = (name, ship_type)
    return index


def _extract_location_candidates(
    payload: object,
    bbox: BBox,
) -> list[tuple[str, datetime, float, float, float | None, float | None]]:
    """解析 GeoJSON FeatureCollection 並於客戶端依查詢邊界框過濾（官方端點不支援 bbox 參數）。"""
    if not isinstance(payload, dict):
        raise ValueError("Digitraffic locations payload must be a JSON object")
    features = payload.get("features")
    if not isinstance(features, list):
        raise ValueError("Digitraffic locations payload must contain a features list")

    candidates: list[tuple[str, datetime, float, float, float | None, float | None]] = []
    for feature in features:
        if not isinstance(feature, dict):
            continue
        coords = parse_geojson_point_coords(feature.get("geometry"))
        if coords is None:
            continue
        lat, lon = coords
        if not bbox.contains(lat, lon):
            continue

        props = feature.get("properties")
        if not isinstance(props, dict):
            continue
        # 官方 /locations 特徵可能將 mmsi 置於頂層或 properties 內，兩處皆需相容
        mmsi = parse_mmsi(props.get("mmsi")) or parse_mmsi(feature.get("mmsi"))
        position_at = parse_epoch_ms_utc(props.get("timestampExternal"))
        if mmsi is None or position_at is None:
            continue

        sog = parse_optional_float(props.get("sog"))
        cog = parse_optional_float(props.get("cog"))
        candidates.append((mmsi, position_at, lat, lon, sog, cog))
    return candidates


class DigitrafficAdapter:
    """存取芬蘭官方 Digitraffic 海事 AIS API（無需金鑰，要求 gzip 與識別標頭）。"""

    def __init__(
        self,
        *,
        transport: HttpTransport | None = None,
        user_agent: str = DEFAULT_USER_AGENT,
        timeout_s: float = DEFAULT_TIMEOUT_S,
    ) -> None:
        self._transport: HttpTransport = (
            transport if transport is not None else UrllibHttpTransport()
        )
        self._user_agent = validate_non_empty_str(user_agent, "user_agent")
        self._timeout_s = validate_positive_timeout(timeout_s)

    @property
    def name(self) -> str:
        return "digitraffic"

    def _headers(self) -> dict[str, str]:
        return {
            "Accept-Encoding": "gzip",
            "Accept": "application/geo+json, application/json",
            "Digitraffic-User": self._user_agent,
        }

    def fetch(self, area: AreaQuery, *, now: datetime | None = None) -> AisBatch:
        received_at = utc_now(now)
        bbox = area.to_bbox()
        headers = self._headers()

        loc_resp = self._transport.send(
            HttpRequest(
                method="GET",
                url=DIGITRAFFIC_LOCATIONS_URL,
                headers=headers,
                timeout_s=self._timeout_s,
            )
        )
        if not (200 <= loc_resp.status_code < 300):
            return empty_batch(
                http_status=loc_resp.status_code,
                retry_after_sec=loc_resp.retry_after_sec(received_at),
                attribution=DIGITRAFFIC_ATTRIBUTION,
            )

        loc_payload = parse_json_payload(loc_resp.body)
        candidates = _extract_location_candidates(loc_payload, bbox)

        vessels_index: dict[str, tuple[str | None, str | None]] = {}
        if candidates:
            vessels_resp = self._transport.send(
                HttpRequest(
                    method="GET",
                    url=DIGITRAFFIC_VESSELS_URL,
                    headers=headers,
                    timeout_s=self._timeout_s,
                )
            )
            if vessels_resp.status_code == 429:
                return empty_batch(
                    http_status=429,
                    retry_after_sec=vessels_resp.retry_after_sec(received_at),
                    attribution=DIGITRAFFIC_ATTRIBUTION,
                )
            # 非 429 的船籍端點異常僅降級靜態中繼欄位，避免中斷即時定位顯示
            if 200 <= vessels_resp.status_code < 300:
                vessels_payload = parse_json_payload(vessels_resp.body)
                vessels_index = _parse_vessels_index(vessels_payload)

        records = [
            AisRecord(
                mmsi=mmsi,
                position_at=position_at,
                received_at=received_at,
                lat=lat,
                lon=lon,
                sog=sog,
                cog=cog,
                ship_type=vessels_index.get(mmsi, (None, None))[1],
                name=vessels_index.get(mmsi, (None, None))[0],
                source="digitraffic",
                station=None,
            )
            for mmsi, position_at, lat, lon, sog, cog in candidates
        ]
        deduped = dedupe_records(records)
        return AisBatch(
            records=deduped,
            metadata=AisBatchMetadata(
                truncated=False,
                http_status=loc_resp.status_code,
                retry_after_sec=None,
                attribution=DIGITRAFFIC_ATTRIBUTION,
            ),
        )
