"""Landing：原文照寫、只增不改，重複收件也逐筆保留。"""

import hashlib

from api.db import Database
from api.pipeline.messages import RawBatch, StageCounts
from api.pipeline.queries import count_rows
from api.pipeline.timeutil import now_text

_COUNT_RAW = "SELECT COUNT(*) AS total FROM raw_messages WHERE batch_id = ?"


def land_batch(database: Database, batch: RawBatch) -> StageCounts:
    landed_at = now_text()
    with database.transaction():
        before = count_rows(database, _COUNT_RAW, batch.batch_id)
        database.execute(
            "INSERT INTO ingest_batches"
            " (batch_id, content_sha256, source_name, message_count, landed_at)"
            " VALUES (?, ?, ?, ?, ?) ON CONFLICT DO NOTHING",
            (
                batch.batch_id,
                batch.content_sha256,
                batch.source_name,
                len(batch.messages),
                landed_at,
            ),
        )
        database.execute_many(
            "INSERT INTO raw_messages"
            " (raw_id, batch_id, seq, source, received_at, content_hash, payload, landed_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING",
            [
                (
                    f"{batch.batch_id}:{seq:06d}",
                    batch.batch_id,
                    seq,
                    message.source,
                    message.received_at,
                    hashlib.sha256(message.payload.encode("utf-8")).hexdigest(),
                    message.payload,
                    landed_at,
                )
                for seq, message in enumerate(batch.messages, 1)
            ],
        )
        after = count_rows(database, _COUNT_RAW, batch.batch_id)
    return StageCounts(input_count=len(batch.messages), output_count=after, new_count=after - before)
