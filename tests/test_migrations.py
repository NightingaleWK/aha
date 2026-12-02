"""Versioned schema guards, runtime gating and retirement of legacy facts."""

from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

from legacy_billing_fixtures import archive_usage
from test_storage_helpers import detail, rollup, source_data

from aha import backup, ledger, migrations
from aha.decimal_sql import register
from aha.domain import AppError, record_key, row_fingerprint
from aha.migrations import SCHEMA_VERSION, initialize_query_indexes, sqlite_wal_safe
from aha.storage import Store


def downgrade_to_schema_six(connection: sqlite3.Connection) -> None:
    connection.execute("DROP TABLE codex_quota_reason_events")
    connection.execute("DROP TABLE codex_quota_cycle_samples")
    connection.execute("DROP TABLE codex_quota_cycles")
    connection.execute("DROP TABLE codex_quota_record_exclusions")
    connection.execute("DROP TABLE codex_quota_record_links")
    connection.execute("DROP TABLE codex_quota_observation_sources")
    connection.execute("DROP TABLE codex_quota_observations")
    connection.execute("DROP TABLE codex_quota_file_progress")
    connection.execute("DROP TABLE codex_quota_sources")
    connection.execute("DROP INDEX quota_alias_target")
    connection.execute("DELETE FROM settings WHERE key='quota_revision'")
    connection.execute("PRAGMA user_version=6")


def _downgrade_to_schema_five(connection: sqlite3.Connection) -> None:
    downgrade_to_schema_six(connection)
    connection.execute("DROP TRIGGER usage_records_detail_insert")
    connection.execute("DROP TRIGGER usage_records_detail_update")
    connection.execute("DROP INDEX usage_claim_archived_day")
    connection.execute(migrations.LEGACY_ROLLUP_INDEX)
    migrations.initialize_source_observations(connection)
    connection.execute("PRAGMA user_version=5")


class FreshSchemaTests(unittest.TestCase):
    def test_new_empty_database_uses_current_schema_and_reopens(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = Store(root)
            self.assertEqual(store._db.execute("PRAGMA user_version").fetchone()[0], SCHEMA_VERSION)
            names = {
                row[0]
                for row in store._db.execute("SELECT name FROM sqlite_master WHERE type='table'")
            }
            self.assertNotIn("captures", names)
            self.assertNotIn("legacy_holds", names)
            self.assertIn("usage_versions", names)
            indexes = {row[0] for row in store._db.execute(
                "SELECT name FROM sqlite_master WHERE type='index'"
            )}
            query_indexes = {"stats_excluded_day_model_state",
                             "stats_excluded_project_day_model_state"}
            self.assertTrue(query_indexes.issubset(indexes))
            for name in query_indexes:
                store._db.execute(f"DROP INDEX {name}")
            initialize_query_indexes(store._db)
            initialize_query_indexes(store._db)
            rebuilt = {row[0] for row in store._db.execute(
                "SELECT name FROM sqlite_master WHERE type='index'"
            )}
            self.assertTrue(query_indexes.issubset(rebuilt))
            store.close()
            Store(root).close()

    def test_trial_and_unknown_databases_refused_without_data_changes(self) -> None:
        for version in (1, 2, 9, 0):
            with self.subTest(version=version), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                path = root / "aha.sqlite3"
                connection = sqlite3.connect(path)
                connection.execute("CREATE TABLE trial(value TEXT)")
                connection.execute("INSERT INTO trial VALUES('preserve')")
                connection.execute(f"PRAGMA user_version={version}")
                connection.commit()
                connection.close()
                before = hashlib.sha256(path.read_bytes()).hexdigest()
                with self.assertRaises(AppError) as error:
                    Store(root)
                self.assertEqual(error.exception.code, "unsupported_store")
                self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), before)

    def test_wal_fix_branches_are_explicit_not_just_python_version(self) -> None:
        for version in ((3, 46, 1), (3, 51, 2), (3, 50, 6), (3, 44, 5), (3, 45, 9)):
            self.assertFalse(sqlite_wal_safe(version))
        for version in ((3, 51, 3), (3, 53, 1), (3, 50, 7), (3, 44, 6)):
            self.assertTrue(sqlite_wal_safe(version))

    def test_retires_legacy_facts_atomically_and_restores_detail_coverage(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            root = base / "old"
            original = detail()
            store = Store(root)
            self.addCleanup(store.close)
            store.sync_data(source_data([original]))
            store.close()
            with closing(sqlite3.connect(root / "aha.sqlite3")) as db, db:
                db.row_factory = sqlite3.Row
                register(db)
                db.execute("PRAGMA foreign_keys=ON")
                _downgrade_to_schema_five(db)
                current = dict(db.execute("SELECT * FROM usage_records").fetchone())
                legacy = rollup(date=current["day"])
                retired = record_key(legacy, "rollup")
                source, run, now = db.execute(
                    "SELECT source_id,id,completed_at FROM sync_runs"
                ).fetchone()
                fingerprint = row_fingerprint(legacy, "rollup")
                version = db.execute(
                    "INSERT INTO usage_versions(record_key,content_hash,payload_json,"
                    "created_at,source_id) VALUES(?,?,?,?,?) RETURNING id",
                    (retired, fingerprint, json.dumps(legacy), now, source),
                ).fetchone()[0]
                fact = {
                    **current, "record_key": retired, "kind": "rollup", "version_id": version,
                    "session_id": None, "content_hash": fingerprint, "total_cost_usd": "19.123",
                    "request_count": "14",
                }
                db.execute(
                    "INSERT INTO usage_records(" + ",".join(fact) + ") VALUES("
                    + ",".join("?" for _ in fact) + ")", tuple(fact.values())
                )
                db.execute("INSERT INTO record_evidence VALUES(?,?,?)", (version, source, run))
                db.execute(
                    """INSERT INTO record_project_links(record_key,basis,basis_json,
                    created_at,updated_at) VALUES(?,'unassigned','{}',?,?)""",
                    (retired, now, now),
                )
                db.execute("UPDATE coverage_groups SET basis='rollup'")
                db.execute("UPDATE usage_records SET suppressed=1 WHERE kind='detail'")
                case_id = ledger.create_case(
                    db, "coverage", "旧汇总覆盖核对。", {}, coverage_key=current["coverage_key"],
                )
                db.execute(
                    "UPDATE reconciliation_cases SET state='resolved' WHERE id=?", (case_id,)
                )
                db.execute(
                    "INSERT INTO reconciliation_idempotency VALUES(?,?,?)",
                    ("retired-test-replay", "signature", json.dumps({"id": case_id})),
                )
                ledger.refresh_daily(db)
                migrations.validate_structure(db, 5)

            retire = migrations._retire_rollups

            def interrupted(connection: sqlite3.Connection) -> None:
                retire(connection)
                raise AppError("synthetic_failure", "测试迁移中断。")

            with (
                patch.object(migrations, "_retire_rollups", interrupted),
                self.assertRaises(AppError),
            ):
                Store(root)
            with closing(sqlite3.connect(root / "aha.sqlite3")) as db:
                self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 5)
                self.assertEqual(db.execute(
                    "SELECT kind,suppressed FROM usage_records ORDER BY kind"
                ).fetchall(), [("detail", 1), ("rollup", 0)])
                migrations.validate_structure(db, 5)
            archive, = (root / "backups").glob("*.aha-backup")
            restored = base / "restored"
            self.assertEqual(
                backup.restore_backup(archive, restored)["store_schema_version"], SCHEMA_VERSION
            )

            for target in (root, restored):
                with self.subTest(target=target.name):
                    upgraded = Store(target)
                    try:
                        with upgraded.read_connection() as db:
                            migrations.validate_structure(db, SCHEMA_VERSION)
                            self.assertEqual(
                                [tuple(row) for row in db.execute(
                                    "SELECT kind,suppressed,total_cost_usd FROM usage_records"
                                )], [("detail", 0, current["total_cost_usd"])]
                            )
                            for table in ("usage_versions", "record_project_links"):
                                self.assertIsNone(db.execute(
                                    f"SELECT 1 FROM {table} WHERE record_key=?", (retired,)
                                ).fetchone())
                            self.assertIsNone(db.execute(
                                "SELECT 1 FROM reconciliation_idempotency WHERE key=?",
                                ("retired-test-replay",),
                            ).fetchone())
                            for table in ("daily_usage_stats", "monthly_usage_stats"):
                                self.assertEqual(tuple(db.execute(
                                    f"SELECT kind, row_count, total_cost_usd FROM {table}"
                                ).fetchone()), ("detail", 1, current["total_cost_usd"]))
                            self.assertIsNone(db.execute("PRAGMA foreign_key_check").fetchone())
                    finally:
                        upgraded.close()

    def test_rechecks_retired_rollup_overlap_against_retained_detail(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            snapshot = datetime(2026, 10, 27, 15, 59, 59, tzinfo=UTC)
            history = detail(created_at=int(snapshot.timestamp()))
            store = Store(root)
            try:
                store.sync_data(source_data([history]))
                with store._transaction():
                    db = store._db
                    source_id, run_id, now = db.execute(
                        "SELECT source_id,id,completed_at FROM sync_runs"
                    ).fetchone()
                    paired = {
                        **history, "request_id": "with-retained-history",
                        "data_source": "codex_native", "created_at": history["created_at"] + 1,
                    }
                    standalone = {**paired, "request_id": "rollup-overlap-only", "session_id": "s2"}
                    cases = {}
                    for candidate in (paired, standalone):
                        key = record_key(candidate)
                        fingerprint = row_fingerprint(candidate)
                        version = db.execute(
                            "INSERT INTO usage_versions(record_key,content_hash,payload_json,"
                            "created_at,source_id) VALUES(?,?,?,?,?) RETURNING id",
                            (key, fingerprint, json.dumps(candidate), now, source_id),
                        ).fetchone()[0]
                        ledger.set_current(db, version)
                        cases[key] = ledger.create_case(
                            db, "native_overlap", "旧汇总覆盖核对。",
                            {"pending_reason": "historical_rollup"}, key=key, source_id=source_id,
                        )
                        if candidate is paired:
                            evidence = {
                                "kind": "response", "snapshot_timestamp": snapshot.isoformat(),
                            }
                            db.execute("INSERT INTO codex_event_evidence VALUES(?,?,?,?,?,?,?)", (
                                version, source_id, "verified-receipt", "event", run_id, None,
                                json.dumps(evidence),
                            ))
                    ledger.refresh_availability(db)
                    _downgrade_to_schema_five(db)
            finally:
                store.close()

            upgraded = Store(root)
            try:
                with upgraded.read_connection() as db:
                    self.assertEqual(
                        [tuple(row) for row in db.execute("""
                            SELECT id,json_extract(info_json,'$.pending_reason')
                            FROM reconciliation_cases WHERE state='open'
                        """)],
                        [(cases[record_key(paired)], "historical_usage_unverified")],
                    )
                    self.assertEqual(
                        dict(db.execute("SELECT record_key,availability_state FROM usage_records")),
                        {
                            record_key(history): "available",
                            record_key(paired): "pending",
                            record_key(standalone): "available",
                        },
                    )
            finally:
                upgraded.close()

    def test_report_retirement_keeps_distinct_requests_reobserved_from_one_source(self) -> None:
        first, second = detail("first"), detail("second")
        keys = [record_key(row) for row in (first, second)]
        for version in (5, 7):
            with self.subTest(version=version), tempfile.TemporaryDirectory() as directory:
                data = Path(directory)
                with closing(Store(data)) as store:
                    store.sync_data(source_data([first]), source_id="same-history")
                    store.sync_data(source_data([first, second]), source_id="same-history")
                    self.assertEqual(store.list_reconciliations(), [])
                    before = store.analyze("2026-10-26", "2026-10-26")["summary"]
                    self.assertEqual(before["record_count"], 2)
                    _, (package,) = archive_usage(store, keys[:1])
                    original = package.read_bytes()
                    with store._transaction():
                        db = store._db
                        if version == 5:
                            _downgrade_to_schema_five(db)
                            db.execute("""UPDATE usage_claims SET kind='rollup',
                                record_key='rollup:archived',scope_key='different-scope',
                                semantic_key=NULL,member_json=json_set(member_json,'$.kind','rollup')
                            """)
                        else:
                            db.execute("""UPDATE usage_records SET availability_state='claimed',
                                usage_reason='identity' WHERE record_key=?""", (keys[0],))
                            db.execute("""UPDATE usage_records SET availability_state='pending',
                                usage_reason='overlap' WHERE record_key=?""", (keys[1],))
                            db.execute("PRAGMA user_version=7")
                        ledger.refresh_daily(db)
                        migrations.validate_structure(db, version)

                with closing(Store(data)) as upgraded:
                    analysis = upgraded.analyze("2026-10-26", "2026-10-26")
                    self.assertEqual(analysis["summary"], before)
                    self.assertEqual(analysis["pending_count"], 0)
                    self.assertEqual(upgraded.list_reconciliations(), [])
                    self.assertEqual(package.read_bytes(), original)

    def test_v7_upgrade_and_restore_leave_historical_packages_unchanged(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            data = base / "legacy"
            paired_at = datetime(2026, 10, 27, 15, 59, 59, tzinfo=UTC)
            history = detail("history", created_at=int(paired_at.timestamp()), total_cost_usd="0.1")
            past_key = record_key(history)
            with closing(Store(data)) as store:
                project = store.save_project(None, "旧项目", "", [])["project"]["id"]
                store.sync_data(source_data([history]), trust="live")
                store.assign_keys([past_key], project)
                _, historical = archive_usage(
                    store, [past_key], revision_count=2, status="reimbursed",
                )
                voided, voided_packages = archive_usage(store, [past_key], lifecycle="voided")
                packages = {
                    path.name: path.read_bytes() for path in (*historical, *voided_packages)
                }
                with store._transaction():
                    db = store._db
                    source, run, now = db.execute(
                        "SELECT source_id,id,completed_at FROM sync_runs"
                    ).fetchone()
                    receipt = {
                        **history, "request_id": "paired", "data_source": "codex_native",
                        "created_at": history["created_at"] + 1, "total_cost_usd": "10",
                    }
                    archived_only = {
                        **receipt, "request_id": "archived-only", "session_id": "s2",
                        "total_cost_usd": "0.2",
                    }
                    open_review = {**receipt, "request_id": "unverified", "session_id": "s3"}
                    suppressed = {**receipt, "request_id": "suppressed", "session_id": "s4"}
                    reviewed = None
                    for candidate in (receipt, archived_only, open_review, suppressed):
                        key = record_key(candidate)
                        version = db.execute("""
                            INSERT INTO usage_versions(
                                record_key,content_hash,payload_json,created_at,source_id)
                            VALUES(?,?,?,?,?) RETURNING id
                        """, (key, row_fingerprint(candidate), json.dumps(candidate), now, source)
                        ).fetchone()[0]
                        ledger.set_current(db, version)
                        if candidate is receipt:
                            db.execute("INSERT INTO codex_event_evidence VALUES(?,?,?,?,?,?,?)", (
                                version, source, "paired-proof", "paired-event", run, None,
                                json.dumps({
                                    "kind": "response", "snapshot_timestamp": paired_at.isoformat(),
                                }),
                            ))
                        if candidate is open_review:
                            reviewed = ledger.create_case(
                                db, "native_uncertain", "旧资料缺少来源依据。", {},
                                key=key, source_id=source,
                            )
                            db.execute(
                                "UPDATE usage_records SET availability_state='pending',"
                                "usage_reason='reconciliation' WHERE record_key=?", (key,),
                            )
                        if candidate in (receipt, archived_only):
                            db.execute(
                                "UPDATE usage_records SET availability_state='pending',"
                                "usage_reason='overlap' WHERE record_key=?", (key,),
                            )
                        if candidate is suppressed:
                            db.execute(
                                "INSERT INTO record_aliases VALUES(?,?,'已核实相同')",
                                (key, past_key),
                            )
                            db.execute(
                                "UPDATE usage_records SET suppressed=1 WHERE record_key=?", (key,),
                            )
                    db.execute(
                        "UPDATE usage_records SET availability_state='claimed',"
                        "usage_reason='identity' WHERE record_key=?", (past_key,),
                    )
                    ledger.refresh_daily(db)
                    db.execute("PRAGMA user_version=7")
                    migrations.validate_structure(db, 7)
                    before = [tuple(row) for row in db.execute(
                        "SELECT * FROM revision_members ORDER BY batch_id,version,record_key"
                    )]
            archive = base / "old.aha-backup"
            self.assertEqual(backup.create_backup(data, archive)["store_schema_version"], 7)
            old_archive_bytes = archive.read_bytes()
            restored = base / "restored"
            result = backup.restore_backup(archive, restored)
            self.assertEqual(result["store_schema_version"], SCHEMA_VERSION)
            self.assertEqual(archive.read_bytes(), old_archive_bytes)
            for target in (data, restored):
                with self.subTest(target=target.name), closing(Store(target)) as upgraded:
                    with upgraded.read_connection() as db:
                        migrations.validate_structure(db, SCHEMA_VERSION)
                        self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])
                        self.assertEqual([tuple(row) for row in db.execute(
                            "SELECT * FROM revision_members ORDER BY batch_id,version,record_key"
                        )], before)
                        self.assertEqual(db.execute(
                            "SELECT lifecycle FROM batches WHERE id=?", (voided,)
                        ).fetchone()[0], "voided")
                        self.assertEqual(db.execute(
                            "SELECT canonical_key FROM record_aliases WHERE alias_key=?",
                            (record_key(suppressed),),
                        ).fetchone()[0], past_key)
                    self.assertEqual({
                        path.name: path.read_bytes() for path in (target / "packages").iterdir()
                    }, packages)
                    result = upgraded.analyze("2026-10-27", "2026-10-28")
                    self.assertEqual(result["summary"]["total_cost_usd"], "0.3")
                    self.assertEqual(result["summary"]["record_count"], 2)
                    self.assertEqual(result["summary"]["total_tokens"], 260)
                    self.assertEqual(result["pending_count"], 2)
                    self.assertFalse(result["summary_complete"])
                    self.assertEqual(upgraded.analyze("2026-10-01", "2026-10-31")["summary"],
                                     result["summary"])
                    self.assertEqual(upgraded.analyze("2026-10-27", "2026-10-28", project)[
                        "summary"]["total_cost_usd"], "0.1")
                    trend = upgraded.analysis_trend(result)["points"]
                    self.assertEqual(
                        [(point["record_count"], point["total_cost_usd"]) for point in trend],
                        [(1, "0.1"), (1, "0.2")],
                    )
                    self.assertEqual(
                        {row["record_key"]: row["usage_state"]
                         for row in upgraded.iter_analysis_rows(result)},
                        {past_key: "available", record_key(archived_only): "available",
                         record_key(receipt): "pending", record_key(open_review): "pending"},
                    )
                    with upgraded.read_connection() as db:
                        cases = dict(db.execute(
                            "SELECT record_key,id FROM reconciliation_cases WHERE state='open'"
                        ))
                    self.assertEqual(set(cases), {record_key(receipt), record_key(open_review)})
                    self.assertEqual(cases[record_key(open_review)], reviewed)
                    receipt_case = upgraded.reconciliation_detail(cases[record_key(receipt)])
                    self.assertEqual(receipt_case["type"], "identity")
                    self.assertEqual(
                        receipt_case["current_summary"]["created_at"], history["created_at"],
                    )
                    upgraded.resolve_reconciliation(
                        receipt_case["id"], "same", "已核对为同一用量", receipt_case["generation"],
                    )
                    confirmed = upgraded.analyze("2026-10-27", "2026-10-28")
                    self.assertEqual(confirmed["summary"], result["summary"])
                    self.assertEqual(confirmed["pending_count"], 1)
                    self.assertEqual({
                        path.name: path.read_bytes() for path in (target / "packages").iterdir()
                    }, packages)

    def test_failed_v7_reimbursement_upgrade_leaves_the_old_database_and_rollback(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            data = Path(directory)
            with closing(Store(data)) as store:
                store.sync_data(source_data(), trust="live")
                _, (original,) = archive_usage(store)
                original_bytes = original.read_bytes()
                with store._transaction():
                    store._db.execute(
                        "UPDATE usage_records SET availability_state='claimed',"
                        "usage_reason='identity'"
                    )
                    ledger.refresh_daily(store._db)
                    store._db.execute("PRAGMA user_version=7")
            retire = migrations._retire_reimbursement_states

            def interrupted(connection: sqlite3.Connection, *, retiring_rollups: bool) -> None:
                retire(connection, retiring_rollups=retiring_rollups)
                raise AppError("synthetic_failure", "测试在重算后中断。")

            with (
                patch.object(migrations, "_retire_reimbursement_states", interrupted),
                self.assertRaises(AppError) as failed,
            ):
                Store(data)
            self.assertEqual(failed.exception.code, "synthetic_failure")
            with closing(sqlite3.connect(data / "aha.sqlite3")) as connection:
                self.assertEqual(connection.execute("PRAGMA user_version").fetchone()[0], 7)
                self.assertEqual(connection.execute(
                    "SELECT availability_state FROM usage_records"
                ).fetchone()[0], "claimed")
                for table in ("daily_usage_stats", "monthly_usage_stats"):
                    self.assertEqual(connection.execute(f"SELECT state FROM {table}").fetchone()[0],
                                     "claimed")
                migrations.validate_structure(connection, 7)
            self.assertEqual(original.read_bytes(), original_bytes)
            rollback, = (data / "backups").glob("before-schema8-*.aha-backup")
            restored = data.parent / f"{data.name}-recovered"
            self.addCleanup(shutil.rmtree, restored, ignore_errors=True)
            backup.restore_backup(rollback, restored)
            with closing(Store(restored)) as recovered:
                analysis = recovered.analyze("2026-10-26", "2026-10-26")
                self.assertEqual(analysis["summary"]["record_count"], 1)
                restored_package = restored / "packages" / original.name
                self.assertEqual(restored_package.read_bytes(), original_bytes)
