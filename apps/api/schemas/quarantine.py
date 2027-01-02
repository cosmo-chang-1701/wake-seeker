"""隔離資料的回應 Schema。"""

from pydantic import BaseModel

from api.schemas.common import ItemList, SourceName


class QuarantineReason(BaseModel):
    reason: str
    # 沒有單一欄位可指時為空字串
    field: str


class QuarantineItem(BaseModel):
    raw_id: str
    batch_id: str
    source: SourceName
    received_at: str
    quarantined_at: str
    reasons: list[QuarantineReason]
    raw_payload: str


QuarantineList = ItemList[QuarantineItem]
