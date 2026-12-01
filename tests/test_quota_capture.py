"""Quota-only native scanning, identity evidence, and atomic cursor publication."""

from __future__ import annotations

import sqlite3
import tempfile
import threading
import unittest
from datetime import datetime
from pathlib import Path
from typing import Any
from unittest.mock import patch

import zstandard
from test_codex_sessions import (
    AFTER,
    FOLLOWUP,
    FORK,
    STAMP,
    THREAD,
    _context,
    _header,
    _line,
    _response,
    _tokens,
)

from aha.codex_sessions import (
    CodexSource,
    NativeQuota,
    NativeQuotaExclusion,
    NativeQuotaLink,
    NativeQuotaObservation,
    ScanPlan,
    scan_source,
)
from aha.domain import AppError, content_hash, record_key
from aha.quota_capture import _publish, capture_quota
from aha.storage import Store

SINCE_AT = int(datetime.fromisoformat(STAMP).timestamp())
RESET_AT = SINCE_AT + 7 * 24 * 3600
WINDOW_MINUTES = 10080


def _limits(used: Any = 40, *, plan: str | None = "prolite", slot: str = "primary") -> dict:
    return {
        "limit_id": "codex", "plan_type": plan,
        slot: {"window_minutes": WINDOW_MINUTES, "used_percent": used, "resets_at": RESET_AT},
        "credits": {"balance": "fixture-credit-private"}, "opaque": "fixture-unknown-private",
    }


def _quota_line(stamp: str, limits: dict, total: int | None = None) -> bytes:
    payload: dict[str, Any] = {"type": "token_count", "rate_limits": limits}
    if total is not None:
        payload["info"] = {"total_token_usage": _tokens(total), "last_token_usage": _tokens()}
    return _line("event_msg", payload, stamp)


def _native_key(response_id: str) -> str:
    event_id = content_hash(["codex-response-v1", THREAD, response_id])
    return record_key({"app_type": "codex", "data_source": "codex_native", "request_id": event_id})


class QuotaScanTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.sessions = self.root / "sessions"
        self.sessions.mkdir()
        self.cursors: dict[str, dict[str, Any]] = {}
        self.source = CodexSource("windows", str(self.root))

    def scan(self, plan: ScanPlan | None = None) -> tuple[list[NativeQuota], dict[str, Any]]:
        result: list[NativeQuota] = []
        coverage = scan_source(
            self.source, self.cursors.get, None, self.cursors.__setitem__,
            plan=plan, on_quota=result.append, quota_since_at=SINCE_AT,
        )
        return result, coverage

    def test_week_windows_with_no_token_debit_keep_exact_time_and_allowlisted_fields(self) -> None:
        duplicate = _limits()
        duplicate["secondary"] = duplicate["primary"]
        valid_secondary = _limits(42.255, slot="secondary", plan=None)
        valid_secondary["primary"] = {"window_minutes": 300, "used_percent": 1}
        alternate_bucket = {**_limits(), "limit_id": "codex-other"}
        invalid = _limits()
        invalid["primary"]["resets_at"] = str(RESET_AT)
        (self.sessions / "profile.jsonl").write_bytes(
            _header() + _context()
            + _quota_line("2026-11-24T03:09:59.999999Z", _limits(1))
            + _quota_line(STAMP, _limits(0))
            + _quota_line("2026-11-24T11:10:00.999999+08:00", valid_secondary)
            + _quota_line(FOLLOWUP, _limits(float("nan")))
            + _quota_line(FOLLOWUP, invalid)
            + _quota_line(FOLLOWUP, duplicate)
            + _quota_line(FOLLOWUP, _limits(plan="pro"))
            + _quota_line(AFTER, alternate_bucket)
        )
        events, result = self.scan()
        samples = [event for event in events if isinstance(event, NativeQuotaObservation)]
        self.assertEqual(events, samples)
        self.assertEqual(
            [(row.observed_at_us, row.used_bp, row.plan_type) for row in samples],
            [(SINCE_AT * 1_000_000 + 1_000, 0, "prolite"),
             (SINCE_AT * 1_000_000 + 999_999, 4226, None)],
        )
        self.assertEqual(result["first_at"], SINCE_AT)
        self.assertEqual(result["last_at"], SINCE_AT)
        self.assertEqual(result["coverage"], "partial")
        self.assertEqual(result["issues"], {
            "quota_invalid_snapshot": 2, "quota_ambiguous_week": 1, "quota_unsupported_plan": 1,
        })
        self.assertNotIn("private", str(events) + str(self.cursors))
        self.assertNotIn("C:/fixture/", str(self.cursors))

    def test_response_before_snapshot_links_across_runs_and_excludes_other_tiers(self) -> None:
        path = self.sessions / "continued.jsonl"
        path.write_bytes(_header() + _context() + _response("first", 1, STAMP))
        events, _ = self.scan()
        self.assertEqual(events, [])
        with path.open("ab") as stream:
            stream.write(
                _quota_line(FOLLOWUP, _limits(23), 1) + _response("other", 2, AFTER)
                + _quota_line(AFTER, _limits(10, plan="pro"), 2)
            )
        events, result = self.scan()
        self.assertIsInstance(events[0], NativeQuotaObservation)
        self.assertEqual(events[1], NativeQuotaLink(events[0].id, _native_key("first")))
        self.assertEqual(events[2:], [NativeQuotaExclusion(_native_key("other"))])
        self.assertEqual(result["issues"], {"quota_unsupported_plan": 1})
        self.assertEqual(self.scan()[0], [])

    def test_snapshot_before_response_links_across_validated_compressed_batches(self) -> None:
        path = self.sessions / "archive.jsonl.zst"
        path.write_bytes(zstandard.ZstdCompressor().compress(
            _header() + _context() + _quota_line(STAMP, _limits(), 1)
            + _response("receipt", 1, FOLLOWUP)
        ))
        plan = ScanPlan(on_read=lambda _done, _total: None)
        with patch("aha.codex_sessions.MAX_FILE_EVENTS", 2):
            first, _ = self.scan(plan)
            self.assertTrue(plan.has_more)
            second, _ = self.scan(plan)
            self.assertFalse(plan.has_more)
        self.assertEqual(len(first), 2)
        self.assertIsInstance(first[0], NativeQuotaObservation)
        self.assertIsInstance(first[1], NativeQuotaLink)
        self.assertEqual(second, [NativeQuotaLink(first[0].id, _native_key("receipt"))])

    def test_invalid_archive_discards_already_parsed_prefix_observations(self) -> None:
        path = self.sessions / "broken.jsonl.zst"
        compressor = zstandard.ZstdCompressor()
        path.write_bytes(
            compressor.compress(_header() + _context() + _quota_line(STAMP, _limits(0)))
            + compressor.compress(_quota_line(FOLLOWUP, _limits(39)))[:-1]
        )
        with patch("aha.codex_sessions.MAX_FILE_EVENTS", 1):
            evidence, result = self.scan()
        self.assertEqual(evidence, [])
        self.assertEqual(result["issues"], {"invalid_archive": 1})
        self.assertNotIn("offset", self.cursors["sessions/broken.jsonl.zst"])

    def test_fork_only_observes_the_new_threads_own_snapshots(self) -> None:
        path = self.sessions / f"rollout-2026-11-24-{FORK}.jsonl"
        path.write_bytes(
            _header() + _context() + _quota_line(STAMP, _limits(2))
            + _header(FORK, forked_from_id=THREAD, timestamp=FOLLOWUP)
            + _quota_line(STAMP, _limits(3))
            + _context("fork-turn", stamp=FOLLOWUP) + _quota_line(AFTER, _limits(9))
        )
        evidence, result = self.scan()
        self.assertEqual(len(evidence), 1)
        self.assertIsInstance(evidence[0], NativeQuotaObservation)
        self.assertEqual(evidence[0].used_bp, 900)
        self.assertEqual(result["coverage"], "complete")


class QuotaPublicationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.source_root = self.root / "source"
        sessions = self.source_root / "sessions"
        sessions.mkdir(parents=True)
        self.path = sessions / "rollout.jsonl"
        self.path.write_bytes(
            _header() + _context() + _response("primary", 1, STAMP)
            + _quota_line(FOLLOWUP, _limits(39), 1)
        )
        self.source = CodexSource("windows", str(self.source_root))
        self.store = Store(self.root / "ledger")
        self.addCleanup(self.store.close)
        self._confirm("windows")

    def _confirm(self, source_id: str) -> None:
        with self.store._transaction():
            self.store._db.execute(
                "INSERT INTO codex_quota_sources(source_id,since_at,confirmed_at,enabled) "
                "VALUES(?,?,?,1)", (source_id, SINCE_AT, STAMP)
            )

    def _table(self, name: str) -> list[tuple[Any, ...]]:
        with self.store.read_connection() as database:
            return [tuple(row) for row in database.execute(f"SELECT * FROM {name}")]

    def test_backfill_preserves_usage_and_deduplicates_archives_and_sources(self) -> None:
        archive = self.source_root / "archived_sessions"
        archive.mkdir()
        (archive / "duplicate.jsonl.zst").write_bytes(
            zstandard.ZstdCompressor().compress(self.path.read_bytes())
        )
        self.store.sync_codex(self.source, "windows")
        existing_usage = self._table("usage_records")
        existing_progress = self._table("codex_file_progress")
        existing_revisions = self.store.revisions()
        self.assertEqual(len(existing_usage), 1)
        self.assertEqual(len(existing_progress), 2)
        result = capture_quota(self.store, self.source, "windows", SINCE_AT)
        self.assertEqual((result["events"], result["observations"], result["links"]), (2, 1, 1))
        self.assertEqual(len(self._table("codex_quota_observations")), 1)
        self.assertEqual(len(self._table("codex_quota_file_progress")), 2)
        self.assertEqual(self._table("codex_quota_record_links")[0][1], existing_usage[0][0])

        again = capture_quota(self.store, self.source, "windows", SINCE_AT)
        self.assertEqual((again["events"], again["observations"], again["links"]), (0, 0, 0))
        self.assertEqual(again["quota_revision"], result["quota_revision"])
        self._confirm("wsl")
        other = capture_quota(self.store, self.source, "wsl", SINCE_AT)
        self.assertEqual((other["events"], other["observations"], other["links"]), (2, 1, 1))
        self.assertEqual(len(self._table("codex_quota_observations")), 1)
        self.assertEqual(len(self._table("codex_quota_observation_sources")), 2)
        self.assertEqual(len(self._table("codex_quota_record_links")), 2)
        self.assertEqual(self._table("usage_records"), existing_usage)
        self.assertEqual(self._table("codex_file_progress"), existing_progress)
        self.assertEqual(self.store.revisions(), existing_revisions)

    def test_unconfirmed_source_is_rejected_before_opening_logs(self) -> None:
        with patch("aha.quota_capture.scan_source") as scanner:
            with self.assertRaises(AppError) as caught:
                capture_quota(self.store, self.source, "unknown", SINCE_AT)
            scanner.assert_not_called()
        self.assertEqual(caught.exception.code, "stale_quota_source")

    def test_cancellation_rolls_back_observations_links_and_cursors(self) -> None:
        cancel = threading.Event()

        def abort_after_publishing(*args: Any) -> dict[str, int]:
            result = _publish(*args)
            cancel.set()
            return result

        with patch("aha.quota_capture._publish", side_effect=abort_after_publishing):
            with self.assertRaises(AppError) as caught:
                capture_quota(self.store, self.source, "windows", SINCE_AT, cancel=cancel)
        self.assertEqual(caught.exception.code, "sync_cancelled")
        for table in (
            "codex_quota_observations", "codex_quota_observation_sources",
            "codex_quota_record_links", "codex_quota_file_progress", "codex_quota_cycles",
        ):
            self.assertEqual(self._table(table), [])
        retry = capture_quota(self.store, self.source, "windows", SINCE_AT)
        self.assertEqual((retry["observations"], retry["quota_revision"]), (1, 1))

    def test_cancellation_interrupts_an_in_progress_cycle_projection(self) -> None:
        cancel = threading.Event()
        interrupted = False

        def cancel_projection(connection: sqlite3.Connection, *, affected_at_us: int) -> None:
            nonlocal interrupted
            connection.execute("CREATE TEMP TABLE quota_review_projection(id INTEGER)")
            cancel.set()
            try:
                connection.execute("""WITH RECURSIVE ids(n) AS (
                    VALUES(1) UNION ALL SELECT n+1 FROM ids WHERE n<50000
                ) INSERT INTO quota_review_projection SELECT n FROM ids""")
            except sqlite3.OperationalError as exc:
                interrupted = exc.sqlite_errorcode == sqlite3.SQLITE_INTERRUPT
                raise

        with patch("aha.quota_cycles.publish_cycles", side_effect=cancel_projection):
            with self.assertRaises(AppError) as caught:
                capture_quota(self.store, self.source, "windows", SINCE_AT, cancel=cancel)
        self.assertTrue(interrupted)
        self.assertEqual(caught.exception.code, "sync_cancelled")
        self.assertEqual(self._table("codex_quota_observations"), [])
        self.assertEqual(self._table("codex_quota_file_progress"), [])
        with self.store._transaction():
            self.assertIsNone(self.store._db.execute(
                "SELECT name FROM sqlite_temp_master WHERE name='quota_review_projection'"
            ).fetchone())
        retry = capture_quota(self.store, self.source, "windows", SINCE_AT)
        self.assertEqual((retry["observations"], retry["quota_revision"]), (1, 1))

    def test_publication_rechecks_source_confirmation_and_cursor_generation(self) -> None:
        def edit_scope_after_scan(*args: Any, **kwargs: Any) -> dict[str, Any]:
            result = scan_source(*args, **kwargs)
            with self.store._transaction():
                self.store._db.execute(
                    "UPDATE codex_quota_sources SET confirmed_at=? WHERE source_id=?",
                    (FOLLOWUP, "windows"),
                )
            return result

        with patch("aha.quota_capture.scan_source", side_effect=edit_scope_after_scan):
            with self.assertRaises(AppError) as caught:
                capture_quota(self.store, self.source, "windows", SINCE_AT)
        self.assertEqual(caught.exception.code, "stale_quota_source")
        self.assertEqual(self._table("codex_quota_observations"), [])
        self.assertEqual(self._table("codex_quota_file_progress"), [])

        def advance_cursor_after_scan(*args: Any, **kwargs: Any) -> dict[str, Any]:
            result = scan_source(*args, **kwargs)
            with self.store._transaction():
                cursor_key = content_hash([
                    "codex-quota-cursor-v1", SINCE_AT, "sessions/rollout.jsonl",
                ])
                self.store._db.execute(
                    "INSERT INTO codex_quota_file_progress VALUES(?,?,?)",
                    ("windows", cursor_key, '{"version":2}'),
                )
            return result

        with patch("aha.quota_capture.scan_source", side_effect=advance_cursor_after_scan):
            with self.assertRaises(AppError) as caught:
                capture_quota(self.store, self.source, "windows", SINCE_AT)
        self.assertEqual(caught.exception.code, "stale_quota_progress")
        self.assertEqual(self._table("codex_quota_observations"), [])
        self.assertEqual(self._table("codex_quota_file_progress")[0][2], '{"version":2}')


if __name__ == "__main__":
    unittest.main()
