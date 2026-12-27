"""批次匯入的 Schema。"""

from pydantic import BaseModel


class IngestResult(BaseModel):
    batch_id: str
    content_sha256: str
    message_count: int
    new_count: int
    run_id: str
