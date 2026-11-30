from __future__ import annotations

import json
import os
import threading
import unittest
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from unittest.mock import patch

import zstandard

from aha.codex_sessions import CodexSource, NativeUsage, ScanPlan, probe_source, scan_source
from aha.domain import AppError, fresh_input, normalize_row

THREAD = "019aa0bf-0730-7000-8000-000000000001"
FORK = "019aa0bf-0730-7000-8000-000000000002"
STAMP = "2026-11-24T03:10:00.001Z"
FOLLOWUP = "2026-11-24T03:10:10.005Z"
AFTER = "2026-11-24T03:10:20.010Z"


def _line(kind: str, payload: dict[str, Any], stamp: str = STAMP) -> bytes:
    return (
        json.dumps(
            {"timestamp": stamp, "ordinal": 1, "type": kind, "payload": payload},
            ensure_ascii=False,
        )
        .encode("utf-8") + b"\n"
    )


def _header(thread: str = THREAD, **extra: Any) -> bytes:
    return _line("session_meta", {
        "id": thread, "cwd": "C:/fixture/资料", "timestamp": STAMP, **extra,
    })


def _context(turn: str = "turn-1", model: str = "gpt-6.2-sol", stamp: str = STAMP) -> bytes:
    return _line("turn_context", {"turn_id": turn, "model": model}, stamp)


def _tokens(
    count: int = 1, *, cache_write: int = 0, full_output: bool = True
) -> dict[str, int]:
    return {
        "input_tokens": 20 * count, "cached_input_tokens": 5 * count,
        "cache_write_input_tokens": cache_write * count,
        "output_tokens": (10 if full_output else 7) * count,
        "reasoning_output_tokens": 3 * count, "total_tokens": 30 * count,
    }


def _snapshot(
    total: int, stamp: str = STAMP, *, usage: dict[str, int] | None = None
) -> bytes:
    return _line("event_msg", {
        "type": "token_count",
        "info": {"total_token_usage": _tokens(total), "last_token_usage": usage or _tokens()},
        "rate_limits": {"opaque": "secret-should-not-leave-source"},
    }, stamp)


def _response(
    response: str, total: int, stamp: str = STAMP, *,
    thread: str = THREAD, usage: dict[str, int] | None = None, **extra: Any
) -> bytes:
    return _line("token_usage_record", {
        "thread_id": thread, "turn_id": "turn-1", "response_id": response,
        "usage": usage or _tokens(), "thread_token_usage": _tokens(total), **extra,
    }, stamp)


def _compacted(size: int, stamp: str = FOLLOWUP) -> bytes:
    return _line("compacted", {
        "replacement_history": [{"role": "assistant", "text": "private-history" * size}],
    }, stamp)


class CodexSessionTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.directory = self.root / "sessions"
        self.directory.mkdir()
        self.cursors: dict[str, dict[str, Any]] = {}

    def scan(
        self, *, cancel: threading.Event | None = None, plan: ScanPlan | None = None,
    ) -> tuple[
        list[NativeUsage], dict[str, Any]
    ]:
        events: list[NativeUsage] = []
        receipt = scan_source(
            CodexSource("windows", str(self.root)), self.cursors.get, events.append,
            self.cursors.__setitem__, cancel=cancel, plan=plan,
        )
        return events, receipt

    def test_plan_excludes_later_bytes_and_files_then_resumes_without_replay(self) -> None:
        original = (
            _header() + _context() + _response("resp_one", 1)
            + _response("resp_two", 2, FOLLOWUP) + _response("resp_three", 3, AFTER)
        )
        path = self.directory / "rollout-new.jsonl"
        path.write_bytes(original)
        reported: list[tuple[int, int]] = []
        plan = ScanPlan(on_read=lambda read, total: reported.append((read, total)))
        with patch("aha.codex_sessions.MAX_FILE_EVENTS", 2):
            first, receipt = self.scan(plan=plan)
            self.assertTrue(plan.has_more)
            self.assertEqual(receipt["issues"], {"scan_limit": 1})
            self.assertEqual(len(first), 2)
            self.assertLess(plan.read_bytes, len(original))
            with path.open("ab") as stream:
                stream.write(_response("resp_four", 4, AFTER))
            (self.directory / "rollout-later.jsonl").write_bytes(
                _header(FORK) + _context() + _response("resp_fork", 1, thread=FORK)
            )
            second, receipt = self.scan(plan=plan)
        self.assertFalse(plan.has_more)
        self.assertEqual(receipt["coverage"], "complete")
        self.assertEqual(receipt["files"], 1)
        self.assertEqual(len(second), 1)
        self.assertEqual(plan.read_bytes, len(original))
        self.assertEqual(reported[0], (0, len(original)))
        self.assertEqual(reported[-1], (len(original), len(original)))
        self.assertEqual(reported, sorted(reported))
        self.assertEqual(self.cursors["sessions/rollout-new.jsonl"]["offset"], len(original))
        later, receipt = self.scan(plan=ScanPlan(on_read=lambda *_: None))
        self.assertEqual(len(later), 2)
        self.assertEqual(len({event.event_id for event in first + second + later}), 5)
        self.assertEqual(receipt["coverage"], "complete")

    def test_plan_carries_durable_issues_once_across_batches(self) -> None:
        (self.directory / "z-first.jsonl").write_bytes(
            _header() + _context() + b"broken\n" + _response("resp_one", 1)
            + _response("resp_two", 2, FOLLOWUP)
        )
        (self.directory / "a-last.jsonl").write_bytes(
            _header(FORK) + _context() + _response("resp_fork", 1, thread=FORK)
        )
        plan = ScanPlan(on_read=lambda *_: None)
        with patch("aha.codex_sessions.MAX_FILE_EVENTS", 1):
            for _ in range(3):
                _, receipt = self.scan(plan=plan)
                self.assertTrue(plan.has_more)
                self.assertEqual(receipt["issues"], {"invalid_line": 1, "scan_limit": 1})
            _, receipt = self.scan(plan=plan)
        self.assertFalse(plan.has_more)
        self.assertEqual(receipt["coverage"], "partial")
        self.assertEqual(receipt["files"], 2)
        self.assertEqual(receipt["issues"], {"invalid_line": 1})

    def test_plan_moves_through_the_byte_limit_and_clears_it_after_finishing(self) -> None:
        body = _line("response_item", {"body": "padding" * 200})
        data = _header() + _context() + _response("resp_one", 1) + body * 10
        data += _response("resp_two", 2, FOLLOWUP)
        (self.directory / "rollout.jsonl").write_bytes(data)
        plan = ScanPlan(on_read=lambda *_: None)
        positions = [0]
        events = []
        with (
            patch("aha.codex_sessions.MAX_SOURCE_BYTES", 8192),
            patch("aha.codex_sessions.ANCHOR_BYTES", 128),
        ):
            for _ in range(4):
                batch, receipt = self.scan(plan=plan)
                events.extend(batch)
                positions.append(plan.read_bytes)
                if not plan.has_more:
                    break
                self.assertEqual(receipt["issues"], {"scan_limit": 1})
        self.assertEqual(receipt["coverage"], "complete")
        self.assertEqual(len(events), 2)
        self.assertGreater(len(positions), 2)
        self.assertEqual(positions[-1], len(data))
        self.assertEqual(positions, sorted(set(positions)))
        unchanged = ScanPlan(on_read=lambda *_: None)
        _, receipt = self.scan(plan=unchanged)
        self.assertEqual(unchanged.total_bytes, 0)
        self.assertEqual(receipt["bytes_read"], 0)

    def test_plan_stops_after_budget_without_a_resumable_line(self) -> None:
        data = _header() + _context() + _response("resp_one", 1)
        (self.directory / "rollout.jsonl").write_bytes(data)
        plan = ScanPlan(on_read=lambda *_: None)
        with patch("aha.codex_sessions.MAX_SOURCE_BYTES", 32):
            rows, receipt = self.scan(plan=plan)
        self.assertEqual(rows, [])
        self.assertFalse(plan.has_more)
        self.assertEqual(plan.total_bytes, len(data))
        self.assertEqual(plan.read_bytes, 0)
        self.assertEqual(receipt["coverage"], "partial")
        self.assertEqual(receipt["issues"], {"scan_limit": 1, "scan_stalled": 1})
        rows, receipt = self.scan(plan=ScanPlan(on_read=lambda *_: None))
        self.assertEqual(len(rows), 1)
        self.assertEqual(receipt["coverage"], "complete")

    def test_plan_keeps_archive_byte_progress_until_archive_is_verified(self) -> None:
        raw = (
            _header() + _context() + _response("resp_one", 1)
            + _response("resp_two", 2, FOLLOWUP) + _response("resp_three", 3, AFTER)
        )
        archive = zstandard.ZstdCompressor().compress(raw)
        (self.directory / "rollout.jsonl.zst").write_bytes(archive)
        plan = ScanPlan(on_read=lambda *_: None)
        with patch("aha.codex_sessions.MAX_FILE_EVENTS", 2):
            first, _ = self.scan(plan=plan)
            self.assertTrue(plan.has_more)
            self.assertEqual(plan.read_bytes, 0)
            second, receipt = self.scan(plan=plan)
        self.assertEqual(len(first + second), 3)
        self.assertEqual(plan.read_bytes, len(archive))
        self.assertFalse(plan.has_more)
        self.assertEqual(receipt["coverage"], "complete")

    def test_explicit_receipt_and_cumulative_pair_are_one_request(self) -> None:
        path = self.directory / "rollout.jsonl"
        path.write_bytes(
            _header() + _context() + _response("resp_one", 1) + _snapshot(1, FOLLOWUP)
            + _snapshot(1, AFTER) + _snapshot(2, AFTER) + _response("resp_two", 2, AFTER)
            + _line("response_item", {"body": "secret-should-not-leave-source"}, AFTER)
        )
        events, receipt = self.scan()
        self.assertEqual(receipt["coverage"], "complete")
        self.assertEqual([row.evidence["kind"] for row in events], ["response", "response"])
        self.assertNotEqual(events[0].event_id, events[1].event_id)
        row = normalize_row(events[0].row, "detail")
        self.assertEqual(fresh_input(row), 15)
        self.assertEqual(row["output_tokens"], 10)
        self.assertEqual(row["total_cost_usd"], "0.0001305")
        self.assertEqual(
            events[0].evidence["snapshot_timestamp"], "2026-11-24T03:10:10.005000+00:00"
        )
        self.assertEqual(events[0].session["cwd"], "C:/fixture/资料")
        self.assertIn("2026-11-24", events[0].pricing_basis or "")
        projected = json.dumps([self.cursors, [asdict(event) for event in events]])
        self.assertNotIn("secret-should-not-leave-source", projected)

    def test_append_with_unchanged_mtime_and_incomplete_tail(self) -> None:
        path = self.directory / "rollout.jsonl"
        suffix = _snapshot(2, FOLLOWUP)
        path.write_bytes(_header() + _context() + _snapshot(1) + suffix[:-5])
        original = path.stat()
        first, receipt = self.scan()
        self.assertEqual(len(first), 1)
        self.assertEqual(receipt["issues"], {"incomplete_tail": 1})
        _, unchanged = self.scan()
        self.assertEqual(unchanged["bytes_read"], 0)

        with path.open("ab") as stream:
            stream.write(suffix[-5:])
        os.utime(path, ns=(original.st_atime_ns, original.st_mtime_ns))
        second, receipt = self.scan()
        self.assertEqual(receipt["coverage"], "complete")
        self.assertEqual(len(second), 1)
        self.assertNotEqual(first[0].event_id, second[0].event_id)
        self.assertEqual(receipt["first_at"], first[0].row["created_at"])
        self.assertEqual(receipt["last_at"], second[0].row["created_at"])
        _, same = self.scan()
        self.assertEqual(same["bytes_read"], 0)

    def test_cumulative_unconfirmed_reset_and_later_verified_delta(self) -> None:
        (self.directory / "rollout.jsonl").write_bytes(
            _header() + _context() + _snapshot(3) + _snapshot(4, FOLLOWUP) + _snapshot(1, AFTER)
            + _line("compacted", {}, AFTER) + _snapshot(2, AFTER)
        )
        events, receipt = self.scan()
        self.assertEqual(receipt["coverage"], "partial")
        self.assertEqual(receipt["issues"]["cumulative_baseline_unconfirmed"], 2)
        self.assertEqual(
            [entry.evidence.get("pending_reason") for entry in events],
            ["cumulative_baseline_unconfirmed", None, "cumulative_baseline_unconfirmed", None],
        )
        self.assertEqual(receipt["first_at"], events[1].row["created_at"])

    def test_fork_inherited_parent_prefix_does_not_create_new_usage(self) -> None:
        self.directory.joinpath(f"rollout-2026-11-24-{THREAD}.jsonl").write_bytes(
            _header() + _context() + _snapshot(1)
        )
        self.directory.joinpath(f"rollout-2026-11-24-{FORK}.jsonl").write_bytes(
            _header() + _context() + _snapshot(1)
            + _header(FORK, forked_from_id=THREAD, timestamp=FOLLOWUP)
            + _context("fork-turn", stamp=FOLLOWUP)
            + _response("resp_parent", 1, FOLLOWUP)
            + _snapshot(1, AFTER)
        )
        events, receipt = self.scan()
        self.assertEqual(receipt["coverage"], "complete")
        self.assertEqual(
            sorted(event.row["session_id"] for event in events), sorted([THREAD, FORK])
        )
        fork = next(event for event in events if event.row["session_id"] == FORK)
        self.assertEqual(fork.session["parent_id"], THREAD)

    def test_compression_and_rewrite_preserve_logical_identity(self) -> None:
        data = _header() + _context() + _snapshot(1)
        live = self.directory / "live.jsonl"
        live.write_bytes(data)
        initial, _ = self.scan()
        archive = self.root / "archived_sessions"
        archive.mkdir()
        compressed = zstandard.ZstdCompressor()
        archive.joinpath("renamed.jsonl.zst").write_bytes(
            compressed.compress(data[:37]) + compressed.compress(data[37:])
        )
        broken = archive / "truncated.jsonl.zst"
        broken.write_bytes(compressed.compress(data)[:-1])
        replacement = self.directory / "replacement.tmp"
        replacement.write_bytes(data + _snapshot(2, FOLLOWUP))
        os.replace(replacement, live)

        observed, receipt = self.scan()
        identities = [item.event_id for item in observed]
        self.assertEqual(identities.count(initial[0].event_id), 2)
        self.assertEqual(len(set(identities)), 2)
        self.assertEqual(receipt["issues"], {"invalid_archive": 1})
        self.assertFalse(
            any(item.relative_path.endswith("truncated.jsonl.zst") for item in observed)
        )

    def test_large_archive_segments_resume_from_validated_decoded_cursor(self) -> None:
        self.directory.joinpath("session.jsonl.zst").write_bytes(
            zstandard.ZstdCompressor().compress(
                _header() + _context() + _snapshot(1) + _snapshot(2, FOLLOWUP)
                + _snapshot(3, AFTER)
            )
        )
        with patch("aha.codex_sessions.MAX_FILE_EVENTS", 2):
            first, partial = self.scan()
            rest, complete = self.scan()
        self.assertEqual(len(first), 2)
        self.assertEqual(partial["coverage"], "partial")
        self.assertEqual(len(rest), 1)
        self.assertEqual(complete["coverage"], "complete")
        self.assertEqual(len({event.event_id for event in first + rest}), 3)
        _, stable = self.scan()
        self.assertEqual(stable["bytes_read"], 0)

    def test_ordinary_file_advances_past_long_content_across_budgets(self) -> None:
        unrelated = _line("response_item", {"text": "large-raw-content" * 1600}, FOLLOWUP)
        self.directory.joinpath("rollout.jsonl").write_bytes(
            _header() + _context() + _snapshot(1) + unrelated + _snapshot(2, AFTER)
        )
        confirmed = []
        with (
            patch("aha.codex_sessions.MAX_LINE_BYTES", 1024),
            patch("aha.codex_sessions.MAX_SOURCE_BYTES", 8192),
        ):
            for _ in range(10):
                events, receipt = self.scan()
                confirmed.extend(events)
                if receipt["coverage"] == "complete":
                    break
        self.assertEqual(receipt["coverage"], "complete")
        self.assertEqual(len(confirmed), 2)
        self.assertEqual(len({event.event_id for event in confirmed}), 2)

    def test_oversized_compaction_preserves_paired_usage_in_plain_and_archived_files(self) -> None:
        beginning = _header() + _context() + _response("resp_before", 1) + _snapshot(1)
        ending = (
            _snapshot(1, FOLLOWUP, usage={"total_tokens": 42})
            + _response("resp_after", 2, AFTER) + _snapshot(2, AFTER)
        )
        path = self.directory / "rollout.jsonl"
        path.write_bytes(beginning + _compacted(1) + ending)
        expected, complete = self.scan()
        self.assertEqual(complete["coverage"], "complete")
        self.assertEqual(len(expected), 2)
        archive = self.root / "archived_sessions"
        archive.mkdir()
        compacted = _compacted(128_000)
        data = beginning + compacted + ending
        compressor = zstandard.ZstdCompressor()
        mid_compaction = len(beginning) + len(compacted) // 2
        for compressed in (False, True):
            with self.subTest(compressed=compressed):
                path.unlink()
                if compressed:
                    path = archive / "rollout.jsonl.zst"
                    path.write_bytes(
                        compressor.compress(data[:mid_compaction])
                        + compressor.compress(data[mid_compaction:])
                    )
                else:
                    path = self.directory / "rollout.jsonl"
                    path.write_bytes(data)
                self.cursors.clear()
                observed, receipt = self.scan()
                self.assertEqual(receipt["issues"], {})
                self.assertEqual(
                    [(event.event_id, event.row, event.evidence) for event in observed],
                    [(event.event_id, event.row, event.evidence) for event in expected],
                )
                self.assertNotIn("private-history", json.dumps(self.cursors))

    def test_oversized_compaction_updates_reset_after_a_split_line_finishes(self) -> None:
        prefix = (
            _header() + _context() + _snapshot(1) + _snapshot(2)
            + _line("response_item", {"text": "pad" * 2200})
        )
        compacted = _compacted(300)
        self.directory.joinpath("rollout.jsonl").write_bytes(
            prefix + compacted
            + _snapshot(2, FOLLOWUP, usage={"total_tokens": 42}) + _snapshot(1, AFTER)
        )
        with (
            patch("aha.codex_sessions.MAX_LINE_BYTES", 1024),
            patch("aha.codex_sessions.MAX_SOURCE_BYTES", len(prefix) + len(compacted) - 200),
        ):
            confirmed, partial = self.scan()
            self.assertEqual(partial["issues"], {"scan_limit": 1})
            cursor = self.cursors["sessions/rollout.jsonl"]
            self.assertIsNone(cursor["discarding"])
            self.assertEqual(cursor["offset"], len(prefix))
            self.assertFalse(cursor["state"]["reset_allowed"])
            for _ in range(10):
                events, receipt = self.scan()
                confirmed.extend(events)
                if receipt["coverage"] == "complete":
                    break
        self.assertEqual(receipt["issues"], {})
        self.assertEqual(len(confirmed), 3)
        self.assertEqual(len({event.event_id for event in confirmed}), 3)

    def test_old_positions_replay_only_files_with_unclassified_long_lines(self) -> None:
        data = _header() + _context() + _response("resp_one", 1) + _snapshot(1)
        affected = self.directory / "affected.jsonl"
        affected.write_bytes(data + _compacted(300)
                             + _snapshot(1, FOLLOWUP, usage={"total_tokens": 42}))
        healthy = self.directory / "healthy.jsonl"
        healthy.write_bytes(_header() + _context() + _response("resp_healthy", 1))
        with patch("aha.codex_sessions.MAX_LINE_BYTES", 1024):
            with (
                patch("aha.codex_sessions.CURSOR_VERSION", 1),
                patch("aha.codex_sessions._oversized_kind", return_value="unknown"),
            ):
                first, partial = self.scan()
            self.assertEqual(partial["issues"], {"line_limit": 1, "invalid_cumulative_usage": 1})
            affected_event = next(
                event for event in first if event.relative_path == "sessions/affected.jsonl"
            )
            replayed, repaired = self.scan()
            self.assertEqual(repaired["issues"], {})
            self.assertEqual([event.event_id for event in replayed], [affected_event.event_id])
            self.assertEqual(self.cursors["sessions/healthy.jsonl"]["version"], 1)
            observed, current = self.scan()
            self.assertEqual(observed, [])
            self.assertEqual(current["bytes_read"], 0)

    def test_legacy_incomplete_compaction_is_reclassified_on_append(self) -> None:
        path = self.directory / "rollout.jsonl"
        compacted = _compacted(300)
        path.write_bytes(_header() + _context() + _snapshot(1) + compacted[:-1])
        with patch("aha.codex_sessions.MAX_LINE_BYTES", 1024):
            with (
                patch("aha.codex_sessions.CURSOR_VERSION", 1),
                patch("aha.codex_sessions._oversized_kind", return_value="unknown"),
            ):
                first, partial = self.scan()
            self.assertEqual(partial["issues"], {"incomplete_tail": 1})
            self.assertEqual(self.cursors["sessions/rollout.jsonl"]["discarding"], "unknown")
            with path.open("ab") as stream:
                stream.write(
                    compacted[-1:] + _snapshot(1, FOLLOWUP, usage={"total_tokens": 42})
                    + _snapshot(1, AFTER)
                )
            replayed, repaired = self.scan()
        self.assertEqual(repaired["issues"], {})
        self.assertEqual([event.event_id for event in replayed], [first[0].event_id])

    def test_early_compaction_cursor_replays_the_unvalidated_line(self) -> None:
        path = self.directory / "rollout.jsonl"
        compacted = _compacted(300)
        path.write_bytes(_header() + _context() + _snapshot(1) + compacted[:-1])
        with patch("aha.codex_sessions.MAX_LINE_BYTES", 1024):
            with patch("aha.codex_sessions._Lines.unfinished_discard", return_value="compacted"):
                first, partial = self.scan()
            self.assertEqual(partial["issues"], {"incomplete_tail": 1})
            self.assertEqual(self.cursors["sessions/rollout.jsonl"]["discarding"], "compacted")
            with path.open("ab") as stream:
                stream.write(
                    compacted[-1:] + _snapshot(1, FOLLOWUP, usage={"total_tokens": 42})
                    + _snapshot(1, AFTER)
                )
            replayed, repaired = self.scan()
        self.assertEqual(repaired["issues"], {})
        self.assertEqual([event.event_id for event in replayed], [first[0].event_id])

    def test_bad_oversized_compaction_cannot_authorize_a_new_snapshot(self) -> None:
        compacted = _compacted(300)
        candidates = (
            ("truncated", compacted[:-3] + b"\n", 8192),
            ("different effective type", compacted[:-2] + b', "type": "unknown"}\n', 8192),
            ("over compaction cap", compacted, 2048),
        )
        for reason, row, limit in candidates:
            with (
                self.subTest(reason=reason),
                patch("aha.codex_sessions.MAX_LINE_BYTES", 1024),
                patch("aha.codex_sessions.MAX_COMPACTED_LINE_BYTES", limit),
            ):
                self.cursors.clear()
                self.directory.joinpath("rollout.jsonl").write_bytes(
                    _header() + _context() + _snapshot(1) + _snapshot(2)
                    + _compacted(1) + row + _snapshot(1, AFTER)
                )
                events, receipt = self.scan()
                self.assertEqual(receipt["coverage"], "partial")
                self.assertEqual(
                    receipt["issues"], {"line_limit": 1, "cumulative_baseline_unconfirmed": 1}
                )
                self.assertEqual(
                    [event.evidence.get("pending_reason") for event in events],
                    [None, None, "cumulative_baseline_unconfirmed"],
                )

    def test_oversized_compaction_does_not_hide_invalid_usage(self) -> None:
        invalid = _snapshot(2, FOLLOWUP, usage={"total_tokens": 42})
        oversized_usage = _response("resp_oversized", 2, AFTER, body="x" * 3000)
        self.directory.joinpath("rollout.jsonl").write_bytes(
            _header() + _context() + _response("resp_before", 1) + _snapshot(1)
            + _compacted(300) + invalid + oversized_usage
        )
        with patch("aha.codex_sessions.MAX_LINE_BYTES", 1024):
            events, receipt = self.scan()
        self.assertEqual([event.evidence["response_id"] for event in events], ["resp_before"])
        self.assertEqual(receipt["coverage"], "partial")
        self.assertEqual(receipt["issues"], {"line_limit": 1, "invalid_cumulative_usage": 1})

    def test_projected_tokens_distinguish_reasoning_and_unpriced_cache_write(self) -> None:
        (self.directory / "rollout.jsonl").write_bytes(
            _header() + _context(model="unknown-model")
            + _response("resp_old_tokens", 1, usage=_tokens(full_output=False))
            + _response(
                "resp_cache_write", 2, FOLLOWUP, usage=_tokens(cache_write=4), model="gpt-6.2-sol"
            )
        )
        events, _ = self.scan()
        self.assertEqual([event.row["output_tokens"] for event in events], [10, 10])
        self.assertEqual([event.evidence["reasoning_output_tokens"] for event in events], [3, 3])
        self.assertEqual([event.pricing_basis for event in events], [None, None])
        self.assertEqual(fresh_input(events[1].row), 11)
        self.assertEqual(events[1].evidence["model_basis"], "record")

    def test_bounded_parser_reports_long_lines_without_retaining_content(self) -> None:
        payload = _line("response_item", {"text": "secret-" * 900}, FOLLOWUP)
        unknown = _line("unknown_type", {"text": "secret-" * 900}, FOLLOWUP)
        (self.directory / "rollout.jsonl").write_bytes(
            _header() + _context() + _response("resp_first", 1) + payload
            + _response("resp_second", 2) + unknown + _response("resp_after", 3, AFTER)
        )
        with patch("aha.codex_sessions.MAX_LINE_BYTES", 2048):
            events, receipt = self.scan()
        self.assertEqual(len(events), 3)
        self.assertEqual(receipt["issues"], {"line_limit": 1})
        self.assertNotIn("secret-", json.dumps(self.cursors))

    def test_resumed_receipt_with_thread_total_reset_matches_next_snapshot(self) -> None:
        path = self.directory / "rollout.jsonl"
        path.write_bytes(_header() + _context() + _snapshot(1))
        first, _ = self.scan()
        self.assertEqual([event.evidence["kind"] for event in first], ["snapshot"])
        with path.open("ab") as stream:
            stream.write(_response("resp_resumed", 1, FOLLOWUP) + _snapshot(2, AFTER))
        next_events, receipt = self.scan()
        self.assertEqual(receipt["coverage"], "complete")
        self.assertEqual([event.evidence["kind"] for event in next_events], ["response"])

    def test_project_directory_uses_turn_context_or_marks_missing(self) -> None:
        (self.directory / "rollout.jsonl").write_bytes(
            _header(cwd=None) + _context() + _response("resp_no_dir", 1)
            + _line("turn_context", {
                "turn_id": "turn-1", "model": "gpt-6.2-sol", "cwd": "/mnt/d/fixture",
            }, AFTER)
            + _response("resp_current_dir", 2, AFTER)
        )
        events, receipt = self.scan()
        self.assertEqual(receipt["coverage"], "complete")
        self.assertEqual([event.session["status"] for event in events], ["missing", "matched"])
        self.assertEqual(events[-1].session["cwd"], "/mnt/d/fixture")

    def test_long_context_rates_use_independent_model_price_ids(self) -> None:
        long = {
            "input_tokens": 300_000, "cached_input_tokens": 100_000, "output_tokens": 50,
            "reasoning_output_tokens": 0, "total_tokens": 300_050,
        }
        (self.directory / "rollout.jsonl").write_bytes(
            _header() + _context() + _response("resp_short", 1)
            + _response("resp_long", 2, FOLLOWUP, usage=long)
        )
        events, _ = self.scan()
        self.assertEqual(
            [event.row["pricing_model"] for event in events],
            ["gpt-6.2-sol", "gpt-6.2-sol:long-context"],
        )
        self.assertEqual(events[1].row["total_cost_usd"], "0.82075")
        self.assertIn("长上下文", events[1].pricing_basis or "")

    def test_invalid_source_and_cancellation_do_not_offer_cursors(self) -> None:
        with self.assertRaises(AppError) as invalid:
            probe_source(CodexSource("windows", str(self.root / "absent")))
        self.assertEqual(invalid.exception.code, "source_unavailable")
        with self.assertRaises(AppError) as invalid:
            probe_source(CodexSource("wsl", "", "--exec"))
        self.assertEqual(invalid.exception.code, "invalid_source")
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(AppError) as stopped:
            self.scan(cancel=cancel)
        self.assertEqual(stopped.exception.code, "sync_cancelled")
        self.assertEqual(self.cursors, {})

    def test_descendant_symlinks_do_not_expose_files_outside_rollout_roots(self) -> None:
        outside = self.root / "outside"
        outside.mkdir()
        log = outside / "private.jsonl"
        log.write_bytes(_header() + _context() + _snapshot(1))
        try:
            (self.directory / "escape.jsonl").symlink_to(log)
            (self.directory / "escape-dir").symlink_to(outside, target_is_directory=True)
        except (NotImplementedError, OSError):
            self.skipTest("symlinks unavailable")
        events, receipt = self.scan()
        self.assertEqual(events, [])
        self.assertEqual(receipt["bytes_read"], 0)
        self.assertEqual(receipt["coverage"], "partial")


if __name__ == "__main__":
    unittest.main()
