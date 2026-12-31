"""模型版本與推論統計的回應 Schema。"""

from pydantic import BaseModel, ConfigDict

from api.schemas.common import ItemList


class LabelCounts(BaseModel):
    known_vessel: int
    unknown_target: int
    noise: int


class ModelItem(BaseModel):
    # 欄位以 model_ 開頭是 API 合約用語，關閉 pydantic 的保留字首警告
    model_config = ConfigDict(protected_namespaces=())

    model_name: str
    model_version: str
    feature_version: str
    is_active: bool
    inference_count: int
    detection_count: int
    label_counts: LabelCounts
    avg_duration_ms: float | None
    max_duration_ms: float | None
    first_inferred_at: str | None
    last_inferred_at: str | None


ModelList = ItemList[ModelItem]
