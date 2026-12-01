"""Isolated cycle reconstruction, ledger membership and backup regression tests."""

from __future__ import annotations

import hashlib
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

from test_migrations import downgrade_to_schema_six
from test_native_sync import LOCAL, WSL, usage
from test_storage_helpers import claim, detail, metadata, source_data

from aha import backup, migrations, quota_cycles
from aha.domain import BEIJING, AppError, record_key
from aha.storage import Store

WEEK = quota_cycles.WEEK
SECOND = quota_cycles.SECOND


def epoch(value: str) -> int:
    return int(datetime.fromisoformat(value + "+08:00").timestamp())


MONDAY = epoch("2026-11-23T09:15:00")
THURSDAY = epoch("2026-11-26T23:00:00")
NEXT_MONDAY = epoch("2026-11-30T09:15:00")


class QuotaCycleTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(temporary)
        self.store = Store(self.root / "ledger")
        self.addCleanup(self.store.close)
        self.enterContext(patch(
            "aha.time_ranges.current_time",
            return_value=datetime(2026, 12, 1, 10, tzinfo=BEIJING),
        ))

    def _add_samples(self, points, *, since=0, platform="windows", affected_at_us=None) -> None:
        with self.store._transaction():
            db = self.store._db
            db.execute("""INSERT INTO codex_quota_sources(source_id,since_at,confirmed_at,enabled)
                VALUES(?,?,?,1)
                ON CONFLICT(source_id) DO UPDATE SET since_at=excluded.since_at""", (
                platform, since, self.store._now(),
            ))
            db.executemany("""INSERT OR IGNORE INTO codex_quota_observations
                VALUES(?,?,?,?,'prolite')""", points)
            db.executemany(
                "INSERT OR IGNORE INTO codex_quota_observation_sources VALUES(?,?)",
                [(point[0], platform) for point in points],
            )
            quota_cycles.publish_cycles(db, affected_at_us)
            db.execute(
                "UPDATE settings SET value=CAST(value AS INTEGER)+1 WHERE key='quota_revision'"
            )

    def _add_records(self, specs, *, source=LOCAL) -> dict[str, str]:
        keys = {}
        events = []
        for name, timestamp, changes in specs:
            event = usage(name, created_at=timestamp // SECOND, **changes)
            event.evidence["timestamp"] = datetime.fromtimestamp(
                timestamp // SECOND, UTC,
            ).replace(microsecond=timestamp % SECOND).isoformat(timespec="microseconds")
            events.append(event)
            keys[name] = record_key(event.row)

        def scan(selected, _load_cursor, on_event, _on_cursor, *, cancel):
            self.assertEqual(selected, source)
            self.assertFalse(cancel.is_set())
            for event in events:
                on_event(event)
            return {
                "files": 1, "bytes_read": 100, "events": len(events), "coverage": "complete",
                "issues": {}, "first_at": None, "last_at": None,
            }

        with patch("aha.native_sync.scan_source", side_effect=scan):
            self.store.sync_codex(source, source.kind)
        return keys

    def _samples_for_flow(self) -> None:
        self._add_samples([
            ("next-card", NEXT_MONDAY * SECOND, NEXT_MONDAY + WEEK, 0),
            ("direct-confirm", (THURSDAY + 2) * SECOND, THURSDAY + WEEK, 50),
            ("previous", (MONDAY - 1) * SECOND, MONDAY, 4800),
            ("natural-first", MONDAY * SECOND, MONDAY + WEEK, 0),
            ("natural-confirm", (MONDAY + 1) * SECOND, MONDAY + WEEK, 100),
            ("natural-jitter", (MONDAY + 7) * SECOND, MONDAY + WEEK + 35, 200),
            ("before-thursday", (THURSDAY - 5) * SECOND, MONDAY + WEEK, 6000),
            ("direct-first", THURSDAY * SECOND, THURSDAY + WEEK, 0),
            ("late-old", (THURSDAY + 1) * SECOND, MONDAY + WEEK, 6000),
            ("before-card", (NEXT_MONDAY - 8) * SECOND, THURSDAY + WEEK, 3500),
            ("card-confirm", (NEXT_MONDAY + 90) * SECOND, NEXT_MONDAY + WEEK, 90),
        ])

    def test_three_starts_in_a_single_history_with_certainty_and_manual_reasons(self) -> None:
        self.assertEqual(quota_cycles.list_cycles(self.store)["cycles"], [])
        self._samples_for_flow()
        result = quota_cycles.list_cycles(self.store)
        card, direct, natural, previous = result["cycles"]
        self.assertEqual(
            [(c["kind"], c["status"]) for c in (card, direct, natural, previous)],
            [("unknown", "active"), ("unknown", "early"), ("natural", "early"),
             ("unknown", "ended")],
        )
        self.assertEqual(natural["kind_basis"], "inferred")
        self.assertEqual(natural["start"], {
            "earliest": "2026-11-23T09:15:00+08:00", "latest": "2026-11-23T09:15:00+08:00",
        })
        self.assertEqual(previous["end"], natural["start"])
        self.assertEqual(natural["quota"]["used_percent"], 60)
        self.assertEqual(natural["scheduled_at"], "2026-11-30T09:15:00+08:00")
        self.assertEqual(natural["end"], direct["start"])
        self.assertEqual(direct["end"], card["start"])

        revision = result["quota_revision"]
        updated = quota_cycles.set_reason(
            self.store, direct["id"], "direct", expected_revision=revision,
        )
        with self.assertRaises(AppError) as stale:
            quota_cycles.set_reason(self.store, card["id"], "card", expected_revision=revision)
        self.assertEqual(stale.exception.code, "stale_quota_revision")
        updated = quota_cycles.set_reason(
            self.store, card["id"], "card", expected_revision=updated["quota_revision"],
        )
        filtered = quota_cycles.list_cycles(self.store, kind="direct")["cycles"]
        self.assertEqual([(c["id"], c["kind_basis"]) for c in filtered], [(direct["id"], "user")])
        explanation = quota_cycles.read_evidence(self.store, card["id"])
        self.assertIn("人工确认", {event["label"] for event in explanation["events"]})
        self.assertEqual(
            quota_cycles.set_reason(
                self.store, card["id"], "card", expected_revision=updated["quota_revision"]
            ), updated,
        )

        # Replaying actual source events and narrowing then widening coverage
        # leave the manual confirmation attached to its original logical window.
        self._add_samples([("card-confirm", (NEXT_MONDAY + 90) * SECOND, NEXT_MONDAY + WEEK, 90)],
                          platform="wsl", affected_at_us=(NEXT_MONDAY + 90) * SECOND)
        self._add_samples([], since=NEXT_MONDAY + 91)
        self.assertEqual(len(quota_cycles.list_cycles(self.store)["cycles"]), 1)
        self._add_samples([])
        restored = quota_cycles.list_cycles(self.store, kind="direct")["cycles"]
        self.assertEqual([(c["id"], c["kind"], c["quota"]) for c in restored],
                         [(direct["id"], "direct", direct["quota"])])

    def test_membership_deduplicates_sources_and_reconciles_exact_totals(self) -> None:
        self._samples_for_flow()
        card, direct, natural, previous = quota_cycles.list_cycles(self.store)["cycles"]
        project = self.store.save_project(None, "测试项目", "", [])["project"]
        keys = self._add_records([
            ("natural-after", MONDAY * SECOND, {}),
            ("matched-a", (MONDAY + 1) * SECOND, {}),
            ("claimed", (THURSDAY - 6) * SECOND, {"model": "model-b"}),
            ("same-second-old", (THURSDAY - 5) * SECOND, {"model": "model-precise"}),
            ("uncertain", (THURSDAY - 2) * SECOND, {}),
            ("exact-new-observed", THURSDAY * SECOND, {}),
            ("outside-bucket", (THURSDAY + 1) * SECOND, {"model": "model-other"}),
            ("native-other-workspace", (THURSDAY + 1) * SECOND + 10, {"model": "model-conflict"}),
            ("pending-ledger", (MONDAY + 3) * SECOND, {}),
            ("new-card", (NEXT_MONDAY + 1) * SECOND, {}),
        ])
        self._add_samples([], platform="wsl")
        self._add_records([("matched-a", (MONDAY + 1) * SECOND, {})], source=WSL)
        self.store.assign_keys([keys["matched-a"]], project["id"])

        with self.store._transaction():
            db = self.store._db
            db.execute("UPDATE usage_records SET availability_state='claimed' WHERE record_key=?",
                       (keys["claimed"],))
            db.execute("UPDATE usage_records SET availability_state='pending' WHERE record_key=?",
                       (keys["pending-ledger"],))
            db.executemany("INSERT INTO codex_quota_record_links VALUES(?,?,?)", [
                ("natural-confirm", keys["matched-a"], "windows"),
                ("direct-confirm", keys["native-other-workspace"], "windows"),
            ])
            db.executemany("INSERT INTO codex_quota_record_exclusions VALUES(?,?)", [
                (keys["outside-bucket"], "windows"),
                (keys["native-other-workspace"], "windows"),
            ])
        prior = quota_cycles.read_cycle(self.store, previous["id"])
        self.assertEqual(prior["summary"]["record_count"], 0)
        metrics = quota_cycles.read_cycle(self.store, natural["id"])
        self.assertEqual(metrics["summary"], {
            "record_count": 4, "request_count": "4", "total_tokens": "520", "pending_count": 1,
        })
        self.assertEqual(metrics["trend"]["local"][-1]["total_tokens"], "520")
        selected = quota_cycles.read_cycle(self.store, natural["id"], project_id=project["id"])
        self.assertEqual(selected["summary"]["total_tokens"], "130")
        self.assertListEqual(metrics["trend"]["quota"], selected["trend"]["quota"])
        self.assertEqual(
            [item["id"] for item in selected["projects"]], ["unassigned", project["id"]],
        )
        pages = quota_cycles.read_details(
            self.store, natural["id"], size=1, as_of=metrics["as_of"], revision=metrics["revision"],
        )
        self.assertEqual(pages["rows"][0]["record_key"], keys["same-second-old"])
        self.assertIsNone(pages["prev_cursor"])
        second = quota_cycles.read_details(
            self.store, natural["id"], cursor=pages["next_cursor"], size=1,
        )
        self.assertEqual(second["rows"][0]["record_key"], keys["claimed"])
        third = quota_cycles.read_details(
            self.store, natural["id"], cursor=second["next_cursor"], size=1,
        )
        self.assertEqual(third["rows"][0]["sources"], ["windows", "wsl"])
        self.assertEqual(third["rows"][0]["basis"], "snapshot")
        before = quota_cycles.read_details(
            self.store, natural["id"], cursor=second["prev_cursor"], size=1,
        )
        self.assertEqual(before["rows"], pages["rows"])
        with self.assertRaises(AppError) as stale:
            quota_cycles.read_details(
                self.store, natural["id"], cursor=pages["next_cursor"], view="pending",
            )
        self.assertEqual(stale.exception.code, "stale_quota_query")
        pending = quota_cycles.read_details(self.store, direct["id"], view="pending")["rows"]
        self.assertEqual({row["record_key"] for row in pending}, {
            keys["uncertain"], keys["native-other-workspace"],
        })
        uncertain = next(row for row in pending if row["record_key"] == keys["uncertain"])
        self.assertEqual(set(uncertain["candidate_cycle_ids"]), {direct["id"], natural["id"]})
        self.assertEqual(quota_cycles.read_cycle(self.store, card["id"])["summary"]["record_count"],
                         1)

    def test_light_catalog_and_lazy_comparison_keep_exact_totals_at_the_same_cutoff(self) -> None:
        self._samples_for_flow()
        self._add_records([
            ("known-usage", (MONDAY + 1) * SECOND, {}),
            ("uncertain-boundary", (THURSDAY - 2) * SECOND, {}),
        ])
        baseline = quota_cycles.list_cycles(self.store)
        full_by_id = {cycle["id"]: cycle for cycle in baseline["cycles"]}
        with patch("aha.quota_cycles._members", side_effect=AssertionError("catalog read usage")):
            first = quota_cycles.list_cycles(self.store, size=1, include_summary=False)
            with patch("aha.time_ranges.current_time", return_value=datetime(
                2026, 12, 2, 10, tzinfo=BEIJING,
            )):
                second = quota_cycles.list_cycles(
                    self.store, cursor=first["next_cursor"], size=2, include_summary=False,
                )
        self.assertEqual(first["revision"], second["revision"])
        self.assertEqual(first["as_of"], second["as_of"])
        summary_fields = {"record_count", "total_tokens", "pending_count", "coverage"}
        for item in first["cycles"] + second["cycles"]:
            self.assertEqual(item, {
                key: value for key, value in full_by_id[item["id"]].items()
                if key not in summary_fields
            })
        natural_id = second["cycles"][1]["id"]
        cycle_ids = [natural_id, first["cycles"][0]["id"]]
        comparison = {
            "kind": "all", "cycle_ids": cycle_ids, "as_of": second["as_of"],
            "revision": second["revision"],
        }
        with patch("aha.quota_cycles._totals", wraps=quota_cycles._totals) as calculate_totals:
            result = quota_cycles.compare_cycles(self.store, **comparison)
        self.assertEqual(calculate_totals.call_count, len(cycle_ids))
        self.assertEqual(result["cycles"], [full_by_id[cycle_id] for cycle_id in cycle_ids])
        self.assertEqual(result["cycles"][0]["record_count"], 1)
        self.assertEqual(result["cycles"][0]["total_tokens"], "130")
        self.assertEqual(result["cycles"][0]["pending_count"], 1)

        self._add_records([("later-import", (MONDAY + 2) * SECOND, {})])
        with self.assertRaises(AppError) as stale:
            quota_cycles.compare_cycles(self.store, **comparison)
        self.assertEqual(stale.exception.code, "stale_quota_query")

    def test_gap_never_fills_missing_windows_and_latest_can_be_awaiting(self) -> None:
        start = epoch("2026-11-02T09:15:00")
        after = start + 3 * WEEK
        self._add_samples([
            ("first", start * SECOND, start + WEEK, 0),
            ("distant-first", after * SECOND, after + WEEK, 100),
            ("distant-confirm", (after + 30) * SECOND, after + WEEK, 140),
        ])
        latest, old = quota_cycles.list_cycles(self.store)["cycles"]
        self.assertEqual(latest["status"], "awaiting")
        self.assertEqual(latest["kind"], "unknown")
        self.assertIsNone(latest["start"]["earliest"])
        self.assertIsNotNone(old["end"]["earliest"])
        self.assertIsNone(old["end"]["latest"])
        self.assertEqual(old["coverage"], "partial")
        first_page = quota_cycles.list_cycles(self.store, size=1)
        older_page = quota_cycles.list_cycles(self.store, cursor=first_page["next_cursor"], size=1)
        self.assertEqual(older_page["cycles"][0], old)

    def test_confirmed_native_alias_can_prove_a_legacy_version_without_rewriting_it(self) -> None:
        self._samples_for_flow()
        natural, = quota_cycles.list_cycles(self.store, kind="natural")["cycles"]
        old = detail("legacy-identity", created_at=MONDAY + 1)
        self.store.sync_data(source_data([old]), metadata(), trust="live")
        found = self._add_records([
            ("native-identity", (MONDAY + 1) * SECOND, {"total_cost_usd": "8.5"}),
        ])
        case, = self.store.list_reconciliations()
        self.assertEqual(case["type"], "identity")
        self.store.resolve_reconciliation(case["id"], "same", "测试已核对同一消费")
        with self.store._transaction():
            self.store._db.execute("INSERT INTO codex_quota_record_links VALUES(?,?,?)", (
                "natural-confirm", found["native-identity"], "windows",
            ))
        rows = quota_cycles.read_details(self.store, natural["id"])["rows"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["record_key"], record_key(old))
        self.assertEqual(rows[0]["basis"], "snapshot")
        self.assertEqual(rows[0]["sources"], ["windows"])
        self.assertEqual(
            self.store.analyze("2026-11-23", "2026-11-23")["summary"]["total_cost_usd"],
            "0.1234567",
        )

    def test_disabling_a_source_bounds_both_ordinary_facts_and_observation_provenance(self) -> None:
        self._samples_for_flow()
        stop = MONDAY + 200
        self._add_samples(
            [("wsl-continues", (stop + 100) * SECOND, MONDAY + WEEK, 5000)],
            platform="wsl",
        )
        windows = self._add_records([
            ("before-disabled", (stop - 1) * SECOND, {}),
            ("at-disabled", stop * SECOND, {}),
        ])
        wsl = self._add_records([("wsl-still-covered", stop * SECOND, {})], source=WSL)
        with self.store._transaction():
            db = self.store._db
            db.execute(
                "UPDATE codex_quota_sources SET enabled=0,until_at=? WHERE source_id='windows'",
                (stop,),
            )
            quota_cycles.publish_cycles(db)
        natural, = quota_cycles.list_cycles(self.store, kind="natural")["cycles"]
        self.assertEqual(natural["quota"]["used_percent"], 50)
        rows = quota_cycles.read_details(self.store, natural["id"])["rows"]
        self.assertEqual({row["record_key"] for row in rows},
                         {windows["before-disabled"], wsl["wsl-still-covered"]})
        self.assertEqual(len(quota_cycles.list_cycles(self.store)["cycles"]), 2)

    def test_cross_boundary_pair_conflict_is_visible_from_both_candidate_cycles(self) -> None:
        self._samples_for_flow()
        _, _, natural, previous = quota_cycles.list_cycles(self.store)["cycles"]
        event = self._add_records([("straddling-response", MONDAY * SECOND - 100, {})])
        key = event["straddling-response"]
        with self.store._transaction():
            self.store._db.execute("INSERT INTO codex_quota_record_links VALUES(?,?,?)", (
                "natural-confirm", key, "windows",
            ))
        candidates = sorted([natural["id"], previous["id"]])
        for cycle in (natural, previous):
            self.assertEqual(quota_cycles.read_details(self.store, cycle["id"])["rows"], [])
            page = quota_cycles.read_details(self.store, cycle["id"], view="pending")
            rows = page["rows"]
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["record_key"], key)
            self.assertEqual(rows[0]["candidate_cycle_ids"], candidates)
            self.assertEqual(
                [identified["id"] for identified in page["candidate_cycles"]],
                [previous["id"], natural["id"]],
            )

    def test_backup_keeps_quota_facts_and_discards_physical_cursor(self) -> None:
        self._samples_for_flow()
        cycles = quota_cycles.list_cycles(self.store)
        identity = cycles["cycles"][0]["id"]
        quota_cycles.set_reason(self.store, identity, "card",
                                expected_revision=cycles["quota_revision"])
        with self.store._transaction():
            self.store._db.execute(
                "INSERT INTO codex_quota_file_progress VALUES('windows','local-path','{}')"
            )
        destination = self.root / "current.aha-backup"
        self.store.create_backup(destination)
        restored = self.root / "restored"
        backup.restore_backup(destination, restored)
        copy = Store(restored)
        try:
            copied = quota_cycles.list_cycles(copy, kind="card")["cycles"][0]
            self.assertEqual(copied["id"], identity)
            with copy.read_connection() as db:
                self.assertIsNone(db.execute("SELECT 1 FROM codex_quota_file_progress").fetchone())
                count = db.execute("SELECT COUNT(*) FROM codex_quota_observations").fetchone()[0]
                self.assertEqual(count, 11)
                self.assertEqual(db.execute(
                    "SELECT kind FROM codex_quota_reason_events WHERE cycle_id=?", (identity,)
                ).fetchone()[0], "card")
        finally:
            copy.close()

    def test_real_v6_ddl_upgrades_and_restores_frozen_bundle(self) -> None:
        self._add_records([("before-schema", MONDAY * SECOND, {})])
        batch = self.store.create_batch(
            self.store.analyze("2026-11-23", "2026-11-23"), claim(), "before-schema-seven",
        )
        package, _ = self.store.download(batch["id"], batch["version"])
        digest = hashlib.sha256(package.read_bytes()).hexdigest()
        data_directory = self.store.data_dir
        self.store.close()
        with closing(sqlite3.connect(data_directory / "aha.sqlite3")) as db, db:
            downgrade_to_schema_six(db)
            migrations.validate_structure(db, 6)
            self.assertIsNotNone(db.execute(
                "SELECT 1 FROM sqlite_master WHERE name='usage_claim_archived_day'"
            ).fetchone())
        archive = self.root / "legacy.aha-backup"
        self.assertEqual(backup.create_backup(data_directory, archive)["store_schema_version"], 6)
        restored = self.root / "restored-legacy"
        result = backup.restore_backup(archive, restored)
        self.assertEqual(result["store_schema_version"], migrations.SCHEMA_VERSION)
        for path in (data_directory, restored):
            upgraded = Store(path)
            try:
                bundle, _ = upgraded.download(batch["id"], batch["version"])
                self.assertEqual(hashlib.sha256(bundle.read_bytes()).hexdigest(), digest)
                self.assertEqual(quota_cycles.list_cycles(upgraded)["cycles"], [])
            finally:
                upgraded.close()
