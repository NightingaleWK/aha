"""Native source publication, replay, and migration against isolated ledger files."""

from __future__ import annotations

import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from legacy_billing_fixtures import archive_usage
from test_codex_sessions import FOLLOWUP, _compacted, _context, _header, _response, _snapshot
from test_storage_helpers import detail, metadata, source_data

from aha import backup
from aha.codex_sessions import CodexSource
from aha.domain import AppError, record_key
from aha.native_sync import NativeBatch
from aha.storage import Store

LOCAL = CodexSource("windows", "/fixture/windows")
WSL = CodexSource("wsl", "/fixture/wsl", "FixtureDistro")
PATH = "sessions/fixture.jsonl"


def usage(event_id: str, file_path: str = PATH, *, priced: bool = True, **changes):
    row = detail(event_id, data_source="codex_native", **changes)
    if not priced:
        for field in ("input", "output", "cache_read", "cache_creation", "total"):
            row[f"{field}_cost_usd"] = "0"
    return SimpleNamespace(
        event_id=event_id, row=row, relative_path=file_path,
        session={"session_id": "s1", "cwd": "/work/a", "status": "matched", "parent_id": None},
        pricing_basis="fixture-rates-v1" if priced else None,
        price=source_data()["pricing"][0] if priced else None,
        evidence={"kind": "response", "response_id": event_id, "thread_id": "s1",
                  "timestamp": "2026-10-25T17:00:00Z", "unrelated": "never stored"},
    )


class NativeSyncTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(temporary)
        self.store = Store(self.root / "data")
        self.addCleanup(self.store.close)

    def sync(
        self, events=(), *, source=LOCAL, expected_cursor=None, offset=100, coverage="complete",
        since=None, source_id=None,
    ):
        def scan(selected, load_cursor, on_event, on_cursor, *, cancel):
            self.assertEqual(selected, source)
            self.assertFalse(cancel.is_set())
            self.assertEqual(load_cursor(PATH), expected_cursor)
            for event in events:
                on_event(event)
            timestamps = [event.row["created_at"] for event in events]
            on_cursor(PATH, {"offset": offset})
            return {
                "files": 1, "bytes_read": offset, "events": len(events), "coverage": coverage,
                "issues": {"tail": 1} if coverage == "partial" else {},
                "first_at": min(timestamps, default=None), "last_at": max(timestamps, default=None),
            }

        with patch("aha.native_sync.scan_source", side_effect=scan):
            return self.store.sync_codex(source, source_id or source.kind, since=since)

    def query(self) -> dict:
        return self.store.analyze("2026-10-24", "2026-10-26")

    def test_copies_and_resume_preserve_distinct_same_second_events(self) -> None:
        first = usage("event-1")
        capture = self.sync([first, usage("event-1", "archived_sessions/same.jsonl.zst")])
        self.assertEqual(capture["new_count"], 1)
        _, (package,) = archive_usage(self.store)
        original = package.read_bytes()
        result = self.sync([first, usage("event-2", priced=False)], source=WSL, offset=200)
        self.assertEqual((result["new_count"], result["unchanged_count"]), (1, 1))
        self.assertEqual(result["pending_count"], 0)
        self.assertEqual(self.query()["summary"]["record_count"], 2)
        self.assertEqual(self.query()["summary"]["unpriced_count"], 1)
        repeated = self.sync(expected_cursor={"offset": 100}, offset=100)
        self.assertEqual(repeated["new_count"], 0)
        self.assertEqual(repeated["state"], "completed")
        self.assertEqual(repeated["first_at"], first.row["created_at"])
        with self.store.read_connection() as database:
            evidence = database.execute(
                "SELECT source_id,pricing_basis,evidence_json FROM codex_event_evidence"
            ).fetchall()
            self.assertEqual(len(evidence), 4)
            self.assertNotIn("never stored", "".join(row["evidence_json"] for row in evidence))
            self.assertEqual(
                database.execute("SELECT COUNT(*) FROM usage_versions").fetchone()[0], 2
            )
            self.assertEqual(database.execute("SELECT COUNT(*) FROM usage_claims").fetchone()[0], 1)
        self.assertEqual(package.read_bytes(), original)

    def test_failed_second_source_does_not_commit_its_event_or_cursor(self) -> None:
        self.sync([usage("first")])
        original = NativeBatch.publish

        def fail(batch, stager, scopes, counts):
            original(batch, stager, scopes, counts)
            raise AppError("fixture_failure", "fixture only")

        with patch.object(NativeBatch, "publish", fail), self.assertRaises(AppError):
            self.sync([usage("second")], source=WSL)
        self.assertEqual(self.query()["summary"]["record_count"], 1)
        self.assertEqual(self.store.sync_status()["state"], "failed")
        with self.store.read_connection() as database:
            for table in ("codex_file_progress", "codex_event_evidence"):
                self.assertEqual(database.execute(f"SELECT source_id FROM {table}").fetchone()[0],
                                 "windows")
        retry = self.sync([usage("second")], source=WSL, coverage="partial")
        self.assertEqual(retry["state"], "needs_review")
        self.assertEqual(self.query()["summary"]["record_count"], 2)
        continued = self.sync(source=WSL, expected_cursor={"offset": 100})
        self.assertEqual(continued["state"], "completed")

    def test_native_history_candidates_do_not_reprice_or_suppress_saved_history(self) -> None:
        self.store.sync_data(source_data(), metadata(), trust="live")
        self.sync([usage("legacy-same", total_cost_usd="7.12")])
        self.assertEqual(self.query()["summary"]["total_cost_usd"], "0.1234567")
        case = self.store.list_reconciliations()[0]
        self.assertEqual(case["type"], "identity")
        self.store.resolve_reconciliation(case["id"], "same", "已核对历史")
        self.assertEqual(self.store.list_reconciliations(), [])
        self.sync([usage("legacy-same", total_cost_usd="9.13")], source=WSL)
        self.assertEqual(self.store.list_reconciliations(), [])
        self.assertEqual(self.query()["summary"]["total_cost_usd"], "0.1234567")

    def test_archived_rollup_does_not_exclude_new_detail(self) -> None:
        self.sync([usage("existing")])
        batch, _ = archive_usage(self.store)
        # The retired aggregate claim survives in the archive tables.
        archived = {
            "date": "2026-10-24", "model": "historical-model-alias", "pricing_model": "model-a",
        }
        with self.store._transaction():
            self.store._db.execute(
                "INSERT INTO usage_claims VALUES(?,?,?,'rollup',?,NULL,?)",
                ("rollup:archived", batch, 1, "archived-scope",
                 self.store._encode(archived)),
            )
        on_archived_day = int(datetime.fromisoformat("2026-10-24T12:00:00+08:00").timestamp())
        overlap = usage("archived-candidate", created_at=on_archived_day)
        unrelated = usage(
            "other-candidate", created_at=on_archived_day, model="model-b", pricing_model="model-b",
        )
        result = self.sync([overlap, unrelated], expected_cursor={"offset": 100})
        self.assertEqual(result["state"], "completed")
        self.assertEqual(self.store.list_reconciliations(), [])
        with self.store.read_connection() as database:
            states = dict(database.execute(
                "SELECT record_key,availability_state FROM usage_records WHERE day=?",
                ("2026-10-24",),
            ))
        self.assertEqual(states, {
            record_key(overlap.row): "available", record_key(unrelated.row): "available",
        })
        self.assertEqual(self.query()["summary"]["record_count"], 3)

    def test_late_paired_snapshot_does_not_reinstate_archived_claim(self) -> None:
        self.sync([usage("existing")])
        batch, _ = archive_usage(self.store)
        with self.store._transaction():
            self.store._db.execute(
                "INSERT INTO usage_claims VALUES(?,?,?,'rollup',?,NULL,?)",
                ("rollup:archived", batch, 1, "archived-scope",
                 self.store._encode({"date": "2026-10-26", "model": "model-a"})),
            )
        stamp = datetime.fromisoformat("2026-10-25T23:59:59+08:00")
        event = usage("across-midnight", created_at=int(stamp.timestamp()))
        event.evidence["timestamp"] = stamp.isoformat()
        self.sync([event], expected_cursor={"offset": 100})
        self.assertEqual(self.query()["summary"]["record_count"], 2)
        event.evidence["snapshot_id"] = "paired-request"
        event.evidence["snapshot_timestamp"] = "2026-10-25T16:00:00.001Z"
        after = self.sync([event], source=WSL)
        self.assertEqual((after["state"], after["unchanged_count"]), ("completed", 1))
        self.assertEqual(self.query()["summary"]["record_count"], 2)
        self.assertEqual(self.query()["pending_count"], 0)
        self.assertEqual(self.store.list_reconciliations(), [])

    def test_late_pair_across_midnight_opens_identity_review_for_actual_history(self) -> None:
        snapshot = "2026-10-25T15:59:59.999999Z"
        stamp = int(datetime.fromisoformat(snapshot).timestamp())
        history = detail("prior-beijing-day", created_at=stamp)
        self.store.sync_data(source_data([history]), metadata(), trust="live")
        native = usage("next-beijing-day", created_at=stamp + 1)
        native.evidence["timestamp"] = "2026-10-25T16:00:00.001Z"
        self.sync([native])
        self.assertEqual(self.store.list_reconciliations(), [])
        self.assertEqual(self.query()["summary"]["record_count"], 2)

        native.evidence.update(snapshot_id="late-midnight-pair", snapshot_timestamp=snapshot)
        self.sync([native], source=WSL)
        case, = self.store.list_reconciliations()
        self.assertEqual(case["type"], "identity")
        self.assertEqual(case["current_summary"]["created_at"], stamp)
        self.assertEqual(self.query()["summary"]["record_count"], 1)
        self.assertEqual(self.query()["pending_count"], 1)

        self.store.resolve_reconciliation(
            case["id"], "independent", "确认是独立用量", case["generation"],
        )
        self.sync([native], expected_cursor={"offset": 100})
        self.assertEqual(self.store.list_reconciliations(), [])
        self.assertEqual(self.query()["summary"]["record_count"], 2)
        self.assertEqual(self.query()["pending_count"], 0)

    def test_repairing_old_file_progress_keeps_native_facts_and_costs(self) -> None:
        local_root = self.root / "codex"
        directory = local_root / "sessions"
        directory.mkdir(parents=True)
        directory.joinpath("rollout.jsonl").write_bytes(
            _header() + _context() + _response("resp_before", 1) + _snapshot(1)
            + _compacted(300) + _snapshot(1, FOLLOWUP, usage={"total_tokens": 42})
            + _response("resp_after", 2, FOLLOWUP) + _snapshot(2, FOLLOWUP)
        )
        source = CodexSource("windows", str(local_root))
        with patch("aha.codex_sessions.MAX_LINE_BYTES", 1024):
            with (
                patch("aha.codex_sessions.CURSOR_VERSION", 1),
                patch("aha.codex_sessions._oversized_kind", return_value="unknown"),
            ):
                previous = self.store.sync_codex(source, "windows")
            before = self.store.analyze("2026-11-24", "2026-11-24")["summary"]
            fixed = self.store.sync_codex(source, "windows")
            steady = self.store.sync_codex(source, "windows")
        after = self.store.analyze("2026-11-24", "2026-11-24")["summary"]
        self.assertEqual((previous["state"], previous["new_count"]), ("needs_review", 2))
        self.assertEqual(previous["issues"], {"line_limit": 1, "invalid_cumulative_usage": 1})
        self.assertEqual((fixed["state"], fixed["new_count"], fixed["unchanged_count"]),
                         ("completed", 0, 2))
        self.assertEqual(fixed["issues"], {})
        self.assertEqual(steady["bytes_read"], 0)
        self.assertEqual(after, before)
        with self.store.read_connection() as database:
            self.assertEqual(database.execute("SELECT COUNT(*) FROM usage_versions")
                             .fetchone()[0], 2)

    def test_native_lower_level_evidence_survives_restore_and_positions_restart(self) -> None:
        event = usage("one")
        accepted = self.sync([event])
        archive = self.root / "example.aha-backup"
        backup.create_backup(self.store.data_dir, archive)
        recovered = self.root / "recovered"
        backup.restore_backup(archive, recovered)
        self.store.close()
        self.store = Store(recovered)
        self.addCleanup(self.store.close)
        replayed = self.sync([event])
        self.assertEqual(replayed["unchanged_count"], 1)
        self.assertEqual(replayed["data_revision"], accepted["data_revision"])
        with self.store.read_connection() as database:
            resolved = database.execute("SELECT record_key FROM usage_records").fetchone()[0]
            self.assertEqual(resolved, record_key(event.row))
            self.assertEqual(
                database.execute("SELECT COUNT(*) FROM codex_event_evidence").fetchone()[0], 1
            )

    def test_uncertain_counts_remain_outside_aggregate_until_verified(self) -> None:
        provisional = usage("uncertain")
        provisional.evidence["pending_reason"] = "cumulative_baseline_unconfirmed"
        first = self.sync([provisional], coverage="partial")
        self.assertEqual(first["state"], "needs_review")
        self.assertEqual(self.query()["summary"]["record_count"], 0)
        case = self.store.list_reconciliations()[0]
        self.assertEqual(case["choices"], ["current"])
        self.assertEqual(case["pending_reason"], "cumulative_baseline_unconfirmed")
        confirmed = usage("uncertain", output_tokens=15)
        second = self.sync([confirmed], source=WSL)
        self.assertEqual(second["state"], "completed")
        self.assertEqual(self.store.list_reconciliations(), [])
        self.assertEqual(self.query()["summary"]["record_count"], 1)
        self.assertEqual(self.query()["summary"]["output_tokens"], 15)

    def test_matching_snapshot_formats_need_confirmation_without_combining_amounts(self) -> None:
        response = usage("response")
        response.evidence["snapshot_id"] = "same-snapshot"
        self.sync([response])
        snapshot = usage("snapshot", total_cost_usd="9")
        snapshot.evidence.update(kind="snapshot", snapshot_id="same-snapshot")
        self.sync([snapshot], source=WSL)
        self.assertEqual(self.query()["summary"]["total_cost_usd"], "0.1234567")
        case = self.store.list_reconciliations()[0]
        self.assertTrue(case["native_snapshot_pair"])
        self.store.resolve_reconciliation(case["id"], "same", "已核对同一调用")
        self.assertEqual(self.store.list_reconciliations(), [])
        self.assertEqual(self.query()["summary"]["total_cost_usd"], "0.1234567")

    def test_expanding_cutover_replays_outside_the_original_beijing_day(self) -> None:
        boundary = int(detail()["created_at"]) - 3600
        earlier = usage("before-midnight", created_at=boundary - 1)
        current = usage("at-midnight", created_at=boundary)
        first = self.sync([earlier, current], since="2026-10-26")
        self.assertEqual((first["first_at"], first["last_at"]), (boundary, boundary))
        self.assertEqual((first["events"], first["new_count"]), (1, 1))
        repeated = self.sync(since="2026-10-26", expected_cursor={"offset": 100})
        self.assertEqual(repeated["first_at"], boundary)
        expanded = self.sync([earlier, current], since="2026-10-25", source_id="expanded")
        self.assertEqual((expanded["first_at"], expanded["last_at"]), (boundary - 1, boundary))
        self.assertEqual((expanded["new_count"], expanded["unchanged_count"]), (1, 1))
        self.assertEqual(self.query()["summary"]["record_count"], 2)

    def test_legacy_price_table_does_not_assign_a_basis_to_unpriced_native_events(self) -> None:
        self.store.sync_data(source_data(), metadata(), trust="live")
        self.sync([usage("latest", created_at=int(detail()["created_at"]) + 10, priced=False)])
        analysis = self.query()
        self.assertEqual(analysis["summary"]["record_count"], 2)
        self.assertEqual(analysis["summary"]["unpriced_count"], 1)
        self.assertEqual(analysis["summary"]["total_cost_usd"], "0.1234567")

    def test_confirmed_receipt_checks_history_using_exact_paired_snapshot_second(self) -> None:
        historic = detail()
        self.store.sync_data(source_data([historic]), metadata(), trust="live")
        receipt = usage("same-model-call", created_at=int(historic["created_at"]) + 1)
        receipt.evidence.update(
            timestamp="2026-10-25T17:00:01Z", snapshot_id="same-model-call-paired",
            snapshot_timestamp="2026-10-25T17:00:00Z",
        )
        self.sync([receipt])
        case = self.store.list_reconciliations()[0]
        self.assertEqual(case["type"], "identity")
        self.assertEqual(case["current_summary"]["created_at"], historic["created_at"])
        self.assertTrue(self.store.reconciliation_page({})["cases"][0]["batch_eligible"])
        self.assertEqual(self.query()["summary"]["total_cost_usd"], "0.1234567")

    def test_history_lookup_preserves_the_last_microsecond_of_a_paired_second(self) -> None:
        history_second = 23_064_858_843  # 2700-11-24T09:14:03Z.
        self.store.sync_data(source_data([detail(created_at=history_second)]), metadata())
        receipt = usage("fractional-pair", created_at=history_second - 1)
        receipt.evidence.update(
            timestamp="2700-11-24T09:14:02.073Z", snapshot_id="future-fixture-pair",
            snapshot_timestamp="2700-11-24T09:14:03.999999Z",
        )
        self.sync([receipt])

        page = self.store.reconciliation_page({})
        self.assertEqual((page["total"], page["eligible_count"]), (1, 1))
        case = self.store.reconciliation_detail(page["cases"][0]["id"])
        self.assertEqual(case["type"], "identity")
        self.assertEqual(case["current_summary"]["created_at"], history_second)
