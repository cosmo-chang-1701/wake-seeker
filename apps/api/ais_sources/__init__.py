"""AIS 資料來源介面、網格覆蓋與路由模組。"""

from api.ais_sources.coverage import (
    COVERAGE_PRIORITY,
    CoverageDeclaration,
    CoverageRegistry,
    CoverageType,
)
from api.ais_sources.grid import (
    DEFAULT_GRID_STEP_DEG,
    GlobalGrid,
    GridCell,
    dedupe_records,
    split_antimeridian_bbox,
)
from api.ais_sources.models import (
    AisBatch,
    AisBatchMetadata,
    AisRecord,
    AreaQuery,
    BBox,
    BatchFreshnessStatus,
    SourceAdapter,
    StalenessLevel,
    ensure_utc,
)
from api.ais_sources.regions import (
    NAMED_REGIONS,
    NamedRegion,
    get_region,
    list_regions,
)
from api.ais_sources.router import (
    NO_LIVE_SOURCE_NOTICE,
    AisSourceRouter,
    RouterConfig,
    RouteResult,
    SourceHealthMetrics,
    SwitchAuditEvent,
    evaluate_source_health,
)
from api.ais_sources.staleness import (
    DEFAULT_STALENESS_THRESHOLDS,
    BatchStalenessReport,
    RecordStaleness,
    StalenessThresholds,
    evaluate_batch_staleness,
    evaluate_record_staleness,
    filter_situational_records,
)
from api.ais_sources.synthetic import (
    DEFAULT_SYNTHETIC_ATTRIBUTION,
    SyntheticAdapter,
)

__all__ = [
    "AisBatch",
    "AisBatchMetadata",
    "AisRecord",
    "AisSourceRouter",
    "AreaQuery",
    "BBox",
    "BatchFreshnessStatus",
    "BatchStalenessReport",
    "COVERAGE_PRIORITY",
    "CoverageDeclaration",
    "CoverageRegistry",
    "CoverageType",
    "DEFAULT_GRID_STEP_DEG",
    "DEFAULT_STALENESS_THRESHOLDS",
    "DEFAULT_SYNTHETIC_ATTRIBUTION",
    "GlobalGrid",
    "GridCell",
    "NAMED_REGIONS",
    "NO_LIVE_SOURCE_NOTICE",
    "NamedRegion",
    "RecordStaleness",
    "RouteResult",
    "RouterConfig",
    "SourceAdapter",
    "SourceHealthMetrics",
    "StalenessLevel",
    "StalenessThresholds",
    "SwitchAuditEvent",
    "SyntheticAdapter",
    "dedupe_records",
    "ensure_utc",
    "evaluate_batch_staleness",
    "evaluate_record_staleness",
    "evaluate_source_health",
    "filter_situational_records",
    "get_region",
    "list_regions",
    "split_antimeridian_bbox",
]
