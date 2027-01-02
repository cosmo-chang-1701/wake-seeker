"""真實 AIS 資料來源目錄與預設覆蓋登錄表建置函式。"""

from __future__ import annotations

from dataclasses import dataclass

from api.ais_sources.barentswatch import (
    BARENTSWATCH_ATTRIBUTION,
    BARENTSWATCH_CLIENT_ID_ENV,
    BARENTSWATCH_CLIENT_SECRET_ENV,
)
from api.ais_sources.coverage import CoverageDeclaration, CoverageRegistry, CoverageType
from api.ais_sources.digitraffic import DIGITRAFFIC_ATTRIBUTION
from api.ais_sources.models import BBox
from api.ais_sources.open_waters import DEFAULT_OPEN_WATERS_ATTRIBUTION


@dataclass(frozen=True)
class SourceCatalogEntry:
    """單一 AIS 來源目錄條目，含授權、憑證需求、限制說明與實作狀態。"""

    source_name: str
    coverage_type: CoverageType
    implemented: bool
    requires_credentials: bool
    credential_env_vars: tuple[str, ...]
    license_name: str
    attribution: str
    limitations: str
    declaration: CoverageDeclaration | None


SOURCE_CATALOG: tuple[SourceCatalogEntry, ...] = (
    SourceCatalogEntry(
        source_name="digitraffic",
        coverage_type="official_live",
        implemented=True,
        requires_credentials=False,
        credential_env_vars=(),
        license_name="CC BY 4.0",
        attribution=DIGITRAFFIC_ATTRIBUTION,
        limitations=(
            "涵蓋芬蘭與波羅的海／芬蘭灣沿岸；/locations 不支援 bbox 參數，需客戶端過濾。"
        ),
        declaration=CoverageDeclaration(
            source_name="digitraffic",
            coverage_type="official_live",
            bboxes=(BBox(min_lat=58.0, min_lon=19.0, max_lat=66.5, max_lon=31.0),),
            attribution=DIGITRAFFIC_ATTRIBUTION,
            notes="Fintraffic 官方即時 AIS（無需金鑰，需帶 gzip 與 Digitraffic-User）。",
        ),
    ),
    SourceCatalogEntry(
        source_name="barentswatch",
        coverage_type="official_live",
        implemented=True,
        requires_credentials=True,
        credential_env_vars=(
            BARENTSWATCH_CLIENT_ID_ENV,
            BARENTSWATCH_CLIENT_SECRET_ENV,
        ),
        license_name="NLOD",
        attribution=BARENTSWATCH_ATTRIBUTION,
        limitations=(
            "涵蓋挪威沿岸與鄰近海域；需透過環境變數提供 OAuth2 client_credentials 憑證，"
            "未設定時自動略過。"
        ),
        declaration=CoverageDeclaration(
            source_name="barentswatch",
            coverage_type="official_live",
            bboxes=(BBox(min_lat=57.0, min_lon=3.0, max_lat=72.5, max_lon=32.0),),
            attribution=BARENTSWATCH_ATTRIBUTION,
            notes="挪威 Kystverket 官方即時 AIS（NLOD，OAuth2 scope=ais）。",
        ),
    ),
    SourceCatalogEntry(
        source_name="open_waters",
        coverage_type="volunteer_live",
        implemented=True,
        requires_credentials=False,
        credential_env_vars=(),
        license_name="Aggregated upstream terms (verbatim attribution)",
        attribution=DEFAULT_OPEN_WATERS_ATTRIBUTION,
        limitations=(
            "全球沿岸志工與彙整來源覆蓋；部分海域可能為單站或快照凍結，且有結果截斷與"
            "輪詢節流（建議間隔 >=60 秒）。"
        ),
        declaration=CoverageDeclaration(
            source_name="open_waters",
            coverage_type="volunteer_live",
            global_coverage=True,
            attribution=DEFAULT_OPEN_WATERS_ATTRIBUTION,
            notes="Open Waters GeoJSON API；須保留回應 attribution 字典原文並僅以 position_at 判時效。",
        ),
    ),
    SourceCatalogEntry(
        source_name="aishub",
        coverage_type="volunteer_live",
        implemented=False,
        requires_credentials=True,
        credential_env_vars=(),
        license_name="Contribution-based AIS sharing",
        attribution="AISHub (https://www.aishub.net) — docs-only placeholder",
        limitations="僅文件佔位：需貢獻地面 AIS 接收站串流方可取得即時共享存取資格，尚未實作連線。",
        declaration=None,
    ),
    SourceCatalogEntry(
        source_name="global_fishing_watch",
        coverage_type="historical",
        implemented=False,
        requires_credentials=True,
        credential_env_vars=(),
        license_name="GFW API Terms (non-live historical layer)",
        attribution="Global Fishing Watch — docs-only placeholder",
        limitations="僅文件佔位：屬歷史航跡與漁業活動圖層，非即時動態來源，尚未實作連線。",
        declaration=None,
    ),
    SourceCatalogEntry(
        source_name="satellite_ais",
        coverage_type="official_live",
        implemented=False,
        requires_credentials=True,
        credential_env_vars=(),
        license_name="Commercial license required",
        attribution="Commercial Satellite AIS provider — docs-only placeholder",
        limitations="僅文件佔位：需商業授權與衛星資料合約以補足公海盲區，尚未實作連線。",
        declaration=None,
    ),
)


def build_default_registry() -> CoverageRegistry:
    """僅註冊已實作的真實 AIS 來源；不含未實作佔位項與 synthetic 合成來源。"""
    registry = CoverageRegistry()
    for entry in SOURCE_CATALOG:
        if (
            entry.implemented
            and entry.declaration is not None
            and entry.coverage_type != "synthetic"
        ):
            registry.register(entry.declaration)
    return registry
