"""Dense reconciliation state refresh uses indexed record and coverage lookups."""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from test_storage_helpers import detail, source_data

from aha import ledger
from aha.domain import record_key
from aha.storage import Store


class DenseAvailabilityTests(unittest.TestCase):
    def measured_refresh(self, connection: sqlite3.Connection, scopes: set[str]) -> int:
        instructions = 0

        def progress():
            nonlocal instructions
            instructions += 100
            return 0

        connection.set_progress_handler(progress, 100)
        try:
            ledger.refresh_availability(connection, scopes)
        finally:
            connection.set_progress_handler(None, 0)
        return instructions

    def test_dense_reconciliation_refresh_is_linear_and_marks_only_candidates(self) -> None:
        for backlog in (False, True):
            with self.subTest(backlog=backlog):
                work = []
                for count in (200, 400):
                    with tempfile.TemporaryDirectory() as directory:
                        store = Store(Path(directory))
                        try:
                            start = detail()["created_at"]
                            main = [detail(str(i), created_at=start + i) for i in range(count)]
                            history = [
                                detail(f"past-{i}", created_at=start - 86400 - i)
                                for i in range(count // 5)
                            ] if backlog else []
                            store.sync_data(source_data([*main, *history]), trust="live")
                            pending = {record_key(row) for row in main[::4]}
                            unrelated = {record_key(row) for row in history}
                            with store._transaction():
                                db = store._db
                                for key in pending | unrelated:
                                    ledger.create_case(
                                        db, "native_uncertain", "合成待核对用量。", {}, key=key,
                                    )
                                scope = db.execute(
                                    "SELECT scope_key FROM usage_records WHERE record_key=?",
                                    (record_key(main[0]),),
                                ).fetchone()[0]
                                db.execute("ANALYZE")
                                work.append(self.measured_refresh(db, {scope}))
                                actual = {
                                    row["record_key"]: (
                                        row["availability_state"], row["usage_reason"],
                                    )
                                    for row in db.execute(
                                        "SELECT * FROM usage_records WHERE scope_key=?", (scope,)
                                    )
                                }
                            self.assertEqual(actual, {
                                record_key(row): (("pending", "reconciliation") if index % 4 == 0
                                                  else ("available", ""))
                                for index, row in enumerate(main)
                            })
                            summary = store.analyze("2026-10-26", "2026-10-26")
                            self.assertEqual(summary["pending_count"], len(pending))
                            self.assertEqual(
                                summary["summary"]["record_count"], count - len(pending),
                            )
                        finally:
                            store.close()
                self.assertLess(work[1], work[0] * 2.5, f"dense refresh work was {work}")
