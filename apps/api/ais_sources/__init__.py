"""AIS 資料來源介面與型別定義。"""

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
    "AreaQuery",
    "BBox",
    "BatchFreshnessStatus",
    "BatchStalenessReport",
    "DEFAULT_STALENESS_THRESHOLDS",
    "DEFAULT_SYNTHETIC_ATTRIBUTION",
    "RecordStaleness",
    "SourceAdapter",
    "StalenessLevel",
    "StalenessThresholds",
    "SyntheticAdapter",
    "ensure_utc",
    "evaluate_batch_staleness",
    "evaluate_record_staleness",
    "filter_situational_records",
]
