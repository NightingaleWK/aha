"""Project totals and unassigned usage share an exact selection."""

from __future__ import annotations

import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from test_storage_helpers import detail, rollup, source_data

from aha.decimal_sql import DecimalSum
from aha.domain import record_key
from aha.migrations import SCHEMA_VERSION
from aha.storage import Store


class AssignmentCoverageTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.temporary.name))
        self.first = self.store.save_project(None, "项目一", "", [])["project"]["id"]
        self.second = self.store.save_project(None, "项目二", "", [])["project"]["id"]

    def tearDown(self) -> None:
        self.store.close()
        self.temporary.cleanup()

    def seed(self) -> None:
        self.known = detail("known", session_id="known-session", total_cost_usd="1e100",
                            input_tokens=2**63 - 1, input_token_semantics=2)
        self.other = detail("other", session_id="other-session", total_cost_usd="0.00000003")
        self.unknown = detail("unknown", session_id="unknown-session", total_cost_usd="1e-100",
                              input_tokens=2**63 - 1, input_token_semantics=2)
        self.store.sync_data(source_data([self.known, self.other, self.unknown]), trust="live")
        self.store.assign_keys([record_key(self.known)], self.first)
        self.store.assign_keys([record_key(self.other)], self.second)

    def test_project_totals_and_unassigned_conserve_money_and_tokens(self) -> None:
        self.seed()
        results = [self.store.analyze("2026-10-24", "2026-10-26", project)
                   for project in (self.first, self.second, "unassigned")]
        total = self.store.analyze("2026-10-24", "2026-10-26")
        coverage = total["assignment_coverage"]
        self.assertEqual(total["ledger_schema_version"], SCHEMA_VERSION)
        self.assertEqual(coverage["scope"], "period")
        self.assertEqual(coverage["status"], "incomplete")
        self.assertEqual(coverage["unassigned_detail_count"], 1)
        self.assertNotIn("unassigned_rollup_count", coverage)
        self.assertEqual(coverage["unassigned_record_count"], 1)
        amount = DecimalSum()
        amount.step("1e-100")
        self.assertEqual(coverage["unassigned_cost_usd"], amount.finalize())
        self.assertTrue(total["summary_complete"], "assignment is not time/reconciliation coverage")
        self.assertTrue(all(row["assignment_coverage"] == coverage for row in results))
        for key in ("record_count", "detail_count", "fresh_input_tokens",
                    "output_tokens", "cache_read_tokens", "cache_creation_tokens", "total_tokens"):
            self.assertEqual(sum(row["summary"][key] for row in results), total["summary"][key])
        accumulator = DecimalSum()
        for row in results:
            accumulator.step(row["summary"]["total_cost_usd"])
        self.assertEqual(accumulator.finalize(), total["summary"]["total_cost_usd"])
        self.assertEqual(total["unassigned_count"], coverage["unassigned_record_count"])

    def test_partial_minute_counts_only_unassigned_details_in_that_minute(self) -> None:
        def at(value: str) -> int:
            return int(datetime.fromisoformat(value + "+08:00").timestamp())

        known = detail("known", created_at=at("2026-10-26T10:00:00"), session_id="known")
        unknown = detail("unknown", created_at=at("2026-10-26T10:00:30"),
                         model="unknown-model", session_id="unknown", total_cost_usd="0.00000001")
        outside = detail("outside", created_at=at("2026-10-26T11:00:00"), total_cost_usd="99")
        self.store.sync_data(source_data([known, unknown, outside]), trust="live")
        self.store.assign_keys([record_key(known)], self.first)
        selected = self.store.analyze_time_range({
            "kind": "custom", "start": "2026-10-26T10:00", "end": "2026-10-26T10:00",
            "follow_now": False,
        })
        coverage = selected["assignment_coverage"]
        self.assertEqual(coverage["unassigned_detail_count"], 1)
        self.assertEqual(coverage["unassigned_record_count"], 1)
        self.assertEqual(coverage["unassigned_cost_usd"], "0.00000001")
        self.assertTrue(selected["summary_complete"])
        self.assertNotIn("time_coverage", selected)
        self.assertEqual(selected["summary"]["record_count"], 2)

    def test_retired_history_does_not_inflate_assignment_counts(self) -> None:
        self.store.sync_data(source_data([], [rollup()]),
                             trust="live")
        coverage = self.store.analyze("2026-10-24", "2026-10-24")["assignment_coverage"]
        self.assertEqual(coverage["status"], "complete")
        self.assertNotIn("unassigned_rollup_count", coverage)
        self.assertEqual(coverage["unassigned_record_count"], 0)


if __name__ == "__main__":
    unittest.main()
