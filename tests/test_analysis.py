"""Real indexed local queries, exact aggregates and stable paging contracts."""

from __future__ import annotations

import base64
import tempfile
import unittest
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from test_storage_helpers import detail, metadata, rollup, source_data

from aha import ledger
from aha.decimal_sql import DecimalSum, IntegerSum
from aha.domain import AppError, canonical_bytes, record_key
from aha.queries import _cursor_encode
from aha.storage import Store


class LocalAnalysisTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.temporary.name))

    def tearDown(self) -> None:
        self.store.close()
        self.temporary.cleanup()

    def test_exact_decimal_and_tokens_beyond_int64_in_sql_and_statistics(self) -> None:
        rows = [
            detail("a", total_cost_usd="1e100", input_tokens=2**63 - 1, input_token_semantics=2),
            detail("b", total_cost_usd="1e-100", input_tokens=2**63 - 1, input_token_semantics=2),
        ]
        self.store.sync_data(source_data(rows), trust="live")
        result = self.store.analyze("2026-10-26", "2026-10-26")
        accumulator = DecimalSum()
        accumulator.step("1e100")
        accumulator.step("1e-100")
        self.assertEqual(result["summary"]["total_cost_usd"], accumulator.finalize())
        self.assertEqual(result["summary"]["fresh_input_tokens"], 2 * (2**63 - 1))
        integer = IntegerSum()
        integer.step(str(2**63 - 1))
        integer.step(str(2**63 - 1))
        self.assertEqual(integer.finalize(), str(2 * (2**63 - 1)))

    def test_token_semantics_are_counted_once(self) -> None:
        self.store.sync_data(
            source_data([detail(str(n), input_token_semantics=n) for n in (0, 1, 2)])
        )
        result = self.store.analyze("2026-10-26", "2026-10-26")
        self.assertEqual(result["summary"]["fresh_input_tokens"], 20 + 15 + 120)
        self.assertEqual(result["summary"]["total_tokens"], 20 + 15 + 120 + 3 * (10 + 100 + 5))

    def test_keyset_pages_are_newest_first_and_reversible_with_same_second_ties(self) -> None:
        start = detail()["created_at"]
        rows = [detail(str(n), created_at=start + (n // 60) * 86400) for n in range(121)]
        self.store.sync_data(source_data(rows))
        analysis = self.store.analyze("2026-10-26", "2026-10-28")
        first = self.store.analysis_details(analysis)
        second = self.store.analysis_details(analysis, cursor=first["next_cursor"])
        third = self.store.analysis_details(analysis, cursor=second["next_cursor"])
        self.assertEqual([len(p["rows"]) for p in (first, second, third)], [50, 50, 21])
        keys = [
            (row["created_at"], row["record_key"])
            for page in (first, second, third) for row in page["rows"]
        ]
        self.assertEqual(
            keys, sorted(((row["created_at"], record_key(row)) for row in rows), reverse=True)
        )
        back = self.store.analysis_details(analysis, cursor=third["previous_cursor"])
        self.assertEqual(
            [r["record_key"] for r in back["rows"]], [r["record_key"] for r in second["rows"]]
        )
        self.assertNotIn("details", analysis)
        self.assertNotIn("members", analysis)
        self.assertNotIn("daily", analysis)

    def test_cursor_and_preview_bind_filter_and_revisions(self) -> None:
        self.store.sync_data(source_data([detail(str(n)) for n in range(51)]))
        analysis = self.store.analyze("2026-10-26", "2026-10-26")
        cursor = self.store.analysis_details(analysis)["next_cursor"]
        other = self.store.analyze("2026-10-25", "2026-10-26")
        with self.assertRaises(AppError):
            self.store.analysis_details(other, cursor=cursor)
        row = detail("0")
        for kind, boundary in (
            ("detail", [row["created_at"], record_key(row)]),
            ("daily", ["2026-10-26", "", row["model"]]),
        ):
            legacy = base64.urlsafe_b64encode(canonical_bytes({
                "selection": analysis["selection_hash"], "kind": kind, "values": boundary,
                "direction": "next",
            })).decode()
            with self.subTest(kind=kind), self.assertRaises(AppError) as failure:
                self.store.analysis_details(analysis, cursor=legacy, kind=kind)
            self.assertEqual(failure.exception.code, "invalid_cursor")
        self.store.save_project(None, "project", "", [])
        with self.assertRaises(AppError) as error:
            self.store.analysis_details(analysis, cursor=cursor)
        self.assertEqual(error.exception.code, "analysis_expired")
        with self.assertRaises(AppError) as error:
            self.store.analysis_trend(analysis)
        self.assertEqual(error.exception.code, "analysis_expired")

    def test_cursor_seeks_near_position_in_both_directions_and_keeps_date_bounds(self) -> None:
        midnight = detail()["created_at"] - 3600
        rows = [detail(str(n), created_at=midnight + n // 2) for n in range(5000)]
        rows += [detail("before", created_at=midnight - 1),
                 detail("after", created_at=midnight + 86400)]
        self.store.sync_data(source_data(rows), trust="live")
        self.store._db.execute("ANALYZE")
        analysis = self.store.analyze("2026-10-26", "2026-10-26")
        first = self.store.analysis_details(analysis)
        second = self.store.analysis_details(analysis, cursor=first["next_cursor"])
        with self.store.read_connection() as connection:
            boundary = connection.execute(
                "SELECT event_time,record_key FROM usage_records WHERE event_time=? "
                "ORDER BY record_key DESC LIMIT 1", (midnight + 250,),
            ).fetchone()
        cursor = _cursor_encode(analysis, "detail", list(boundary), "next")
        original_reader = self.store.read_connection
        instructions = 0

        @contextmanager
        def measured_reader():
            nonlocal instructions
            with original_reader() as connection:
                def progress():
                    nonlocal instructions
                    instructions += 100
                    return 0
                connection.set_progress_handler(progress, 100)
                yield connection

        with patch.object(self.store, "read_connection", measured_reader):
            deep = self.store.analysis_details(analysis, cursor=cursor)
            deep_work = instructions
            instructions = 0
            back = self.store.analysis_details(analysis, cursor=second["previous_cursor"])
            back_work = instructions
        self.assertEqual(len(deep["rows"]), 50)
        self.assertTrue(
            all(midnight <= row["created_at"] <= midnight + 250 for row in deep["rows"])
        )
        self.assertEqual([r["record_key"] for r in back["rows"]],
                         [r["record_key"] for r in first["rows"]])
        self.assertNotIn("after", [row["request_id"] for row in back["rows"]])
        self.assertLess(deep_work, 10000, "deep cursor scanned newer history")
        self.assertLess(back_work, 10000, "reverse cursor scanned older history")

    def test_decimal_aggregate_fixed_and_exponent_inputs_remain_exact(self) -> None:
        values = ["-0.00000000000000000001", "+12.3400", "1e100", "1e-100", "-9.5", None]
        accumulator = DecimalSum()
        for value in values:
            accumulator.step(value)
        # Decimal's normal addition depends on its precision context; compare an
        # explicit coefficient at the smallest input scale instead.
        numerator = 10**200 + 284 * 10**98 - 10**80 + 1
        expected = str(numerator)
        expected = expected[:-100] + "." + expected[-100:]
        self.assertEqual(accumulator.finalize(), expected)

    def test_beijing_inclusive_date_boundaries(self) -> None:
        row = detail()
        self.store.sync_data(
            source_data([row, detail("next", created_at=row["created_at"] + 86400)])
        )
        day = self.store.analyze("2026-10-26", "2026-10-26")
        self.assertEqual(day["summary"]["record_count"], 1)
        self.assertEqual(len(self.store.analysis_details(day)["rows"]), 1)

    def test_legacy_projection_uses_only_its_detail_rows(self) -> None:
        self.store.sync_data(
            source_data(
                [detail(str(n)) for n in range(60)], [rollup(date="2026-10-26", request_count=100)]
            )
        )
        analysis = self.store.analyze("2026-10-26", "2026-10-26")
        self.assertEqual(analysis["pending_count"], 0)
        self.assertEqual(analysis["summary"]["record_count"], 60)
        self.assertEqual(analysis["summary"]["detail_count"], 60)
        self.assertNotIn("rollup_count", analysis["summary"])
        self.assertFalse(self.store.list_reconciliations())
        with self.assertRaises(AppError):
            self.store.analysis_details(analysis, kind="rollup")

    def test_aggregate_tabs_are_paged_local_results(self) -> None:
        older = detail("a")
        newer = detail("b", model="model-b", created_at=older["created_at"] + 86400)
        self.store.sync_data(source_data([older, newer]), metadata())
        analysis = self.store.analyze("2026-10-26", "2026-10-27")
        for kind, expected in (
            ("daily", ["model-b", "model-a"]),
            ("models", ["model-a", "model-b"]),
        ):
            first = self.store.analysis_details(analysis, kind=kind, size=1)
            second = self.store.analysis_details(
                analysis, kind=kind, size=1, cursor=first["next_cursor"]
            )
            self.assertEqual(len(first["rows"]), 1)
            self.assertEqual(len(second["rows"]), 1)
            self.assertIsNone(second["next_cursor"])
            self.assertEqual([first["rows"][0]["model"], second["rows"][0]["model"]], expected)
            back = self.store.analysis_details(
                analysis, kind=kind, size=1, cursor=second["previous_cursor"]
            )
            self.assertEqual(back["rows"], first["rows"])
        self.assertEqual(
            [r["date"] for r in self.store.iter_analysis_daily(analysis)],
            ["2026-10-26", "2026-10-27"],
        )

    def test_no_current_price_recalculation_and_invalid_dates(self) -> None:
        self.store.sync_data(source_data())
        result = self.store.analyze("2026-10-26", "2026-10-26")
        self.assertEqual(result["summary"]["total_cost_usd"], "0.1234567")
        for start, end in (("2026-02-30", "2026-03-01"), ("2026-10-27", "2026-10-26")):
            with self.assertRaises(AppError):
                self.store.analyze(start, end)

    def test_price_basis_changes_do_not_reprice_saved_cost(self) -> None:
        data = source_data([detail(total_cost_usd="0")])
        self.store.sync_data(data, trust="live")
        before = self.store.analyze("2026-10-26", "2026-10-26")
        self.assertEqual(before["summary"]["unpriced_count"], 0)
        for key in tuple(data["pricing"][0]):
            if key.endswith("per_million"):
                data["pricing"][0][key] = "0"
        self.store.sync_data(data, trust="live")
        result = self.store.analyze("2026-10-26", "2026-10-26")
        self.assertEqual(result["summary"]["total_cost_usd"], "0")
        self.assertEqual(result["summary"]["unpriced_count"], 1)

    def test_monthly_and_day_edges_match_rows_across_leap_day_and_business_changes(self) -> None:
        projects = [self.store.save_project(None, label, "", [f"/work/{label}"])["project"]
                    for label in ("a", "b")]
        days = ["2023-12-31", "2024-01-01", "2024-01-15", "2024-01-31", "2024-02-01",
                "2024-02-28", "2024-02-29", "2024-03-01", "2024-03-15", "2024-03-31",
                "2024-04-01"]
        rows = [detail(str(n), created_at=int(datetime.fromisoformat(day + "T00:00:00+08:00")
                                            .timestamp()),
                       session_id=f"s{n % 2}", total_cost_usd=f"{n}.000000001",
                       input_tokens=2**63 - 1, input_token_semantics=2)
                for n, day in enumerate(days)]
        self.store.sync_data(source_data(rows), {"sessions": {
            "s0": {"cwd": "/work/a", "status": "matched"},
            "s1": {"cwd": "/work/b", "status": "matched"},
        }}, trust="live")
        for start, end in (("2024-01-01", "2024-03-31"), ("2024-01-15", "2024-03-15"),
                           ("2024-02-01", "2024-02-29"), ("2024-02-28", "2024-03-01"),
                           ("2024-02-01", "2024-02-28"), ("2023-12-31", "2024-04-01")):
            for project in ("all", projects[0]["id"]):
                expected = [row for n, row in enumerate(rows) if start <= days[n] <= end
                            and (project == "all" or n % 2 == 0)]
                amount = DecimalSum()
                for row in expected:
                    amount.step(row["total_cost_usd"])
                result = self.store.analyze(start, end, project)
                self.assertEqual(result["summary"]["record_count"], len(expected))
                self.assertEqual(result["summary"]["total_cost_usd"], amount.finalize())
                self.assertEqual(result["summary"]["fresh_input_tokens"],
                                 len(expected) * (2**63 - 1))
        january = self.store.analyze("2024-01-01", "2024-01-31")
        key = self.store.analysis_details(january)["rows"][0]["record_key"]
        self.store.assign_keys([key], projects[0]["id"])
        rows[1]["total_cost_usd"] = "0.000000000000001"
        self.store.sync_data(source_data(rows), trust="live")
        current = self.store.analyze("2024-01-01", "2024-01-31")
        total = DecimalSum()
        for row in rows[1:4]:
            total.step(row["total_cost_usd"])
        self.assertEqual(current["summary"]["total_cost_usd"], total.finalize())
        for start, end in (("0001-01-01", "0001-01-15"), ("9999-12-01", "9999-12-31")):
            self.assertEqual(self.store.analyze(start, end)["summary"]["record_count"], 0)

    def test_monthly_pending_coverage_is_updated_after_explicit_basis_choice(self) -> None:
        self.store.sync_data(source_data(), trust="live")
        edited = source_data([detail(total_cost_usd="99")])
        edited["source"]["name"] = "other.sql"
        self.store.sync_data(edited)
        pending = self.store.analyze("2026-10-01", "2026-10-31")
        self.assertEqual(pending["pending_count"], 1)
        self.assertEqual(pending["summary"]["record_count"], 0)
        case = self.store.list_reconciliations()[0]
        self.store.resolve_reconciliation(case["id"], "current", "采用已存明细")
        monthly = self.store.analyze("2026-10-01", "2026-10-31")
        daily = self.store.analyze("2026-10-26", "2026-10-26")
        self.assertEqual(monthly["summary"], daily["summary"])
        self.assertEqual(monthly["pending_count"], 0)

    def test_status_uses_bounded_monthly_projection_work(self) -> None:
        # This fixture isolates projection-query work. Other tests cover deriving
        # these rows from facts and reconciliation transactions.
        projected = []
        expected_counts = {"detail": 0, "pending": 0, "represented": 0}
        start = date(2020, 1, 1)
        end = date(2024, 12, 31)
        for offset in range((end - start).days + 1):
            day = (start + timedelta(days=offset)).isoformat()
            for project in ("", "p1", "p2"):
                for model in ("m0", "m1"):
                    for state in ("available", "pending"):
                        represented = 1
                        if (day, project, model, state) == ("2020-01-02", "p2", "m0", "available"):
                            represented = 2**63 + 3
                        projected.append((
                            day, project, model, "detail", state, 1, str(represented),
                            "10", "2", "3", "0", "15", "0.01", "0",
                        ))
                        expected_counts["detail"] += 1
                        if state == "pending":
                            expected_counts["pending"] += 1
                        else:
                            expected_counts["represented"] += represented
        with self.store._transaction():
            self.store._db.executemany(
                "INSERT INTO daily_usage_stats VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)", projected
            )
            ledger.refresh_monthly(self.store._db)
        self.store._db.execute("ANALYZE")
        original_reader = self.store.read_connection
        instructions = 0

        @contextmanager
        def measured_reader():
            nonlocal instructions
            with original_reader() as connection:
                def progress():
                    nonlocal instructions
                    instructions += 100
                    return 0
                connection.set_progress_handler(progress, 100)
                yield connection

        with patch.object(self.store, "read_connection", measured_reader):
            status = self.store.ledger_status()
        self.assertEqual(status["counts"], {
            "detail_count": expected_counts["detail"],
            "record_count": expected_counts["represented"],
            "pending_count": expected_counts["pending"],
        })
        self.assertEqual(status["coverage"], {"start_date": start.isoformat(),
                                              "end_date": end.isoformat()})
        self.assertLess(instructions, len(projected) * 4, "status scanned full daily projections")
