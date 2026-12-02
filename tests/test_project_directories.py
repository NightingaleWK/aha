"""Directory display preferences are independent of ledger and attribution facts."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from legacy_billing_fixtures import archive_usage
from test_storage_helpers import detail, metadata, source_data

from aha.domain import AppError
from aha.storage import Store


class ProjectDirectoryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = Store(self.root / "data")
        self.addCleanup(self.store.close)

    def sync_paths(self, *paths: str) -> None:
        rows = [detail(f"visibility-{index}", session_id=f"s{index}")
                for index, _path in enumerate(paths)]
        sessions = {f"s{index}": metadata(path)["sessions"]["s1"]
                    for index, path in enumerate(paths)}
        self.store.sync_data(source_data(rows), {"sessions": sessions}, trust="live")

    def change(self, action: str, paths: list[str], revision: int) -> dict[str, int]:
        return self.store.update_project_directory_visibility({
            "action": action, "paths": paths, "expected_revision": revision,
        })

    def test_hide_equivalent_paths_while_preserving_ledger_and_frozen_package(self) -> None:
        owner = self.store.save_project(None, "已绑定项目", "", ["/owned"])["project"]["id"]
        paths = ("/unused", "/unused/child", "/owned/child", r"C:\Demo\Spare", "c:/demo/spare/.")
        self.sync_paths(*paths)
        with self.store.read_connection() as connection:
            key = connection.execute(
                "SELECT record_key FROM usage_records WHERE project_id=?", (owner,)
            ).fetchone()[0]
        _, (package,) = archive_usage(self.store, [key])
        frozen = package.read_bytes()
        revisions = self.store.revisions()
        analysis = self.store.analyze("2026-10-01", "2026-10-31")
        association = self.store.association_status()
        initial = self.store.project_directories()
        self.assertEqual(initial["visibility_revision"], 0)
        self.assertEqual(initial["hidden_directories"], [])
        recognized = {entry["key"]: entry for entry in initial["directories"]}
        self.assertEqual(recognized["c:/demo/spare"]["session_count"], 2)
        self.assertEqual(recognized["/owned/child"]["project_id"], owner)

        self.assertEqual(
            self.change("hide", ["/unused", "C:/DEMO/SPARE", r"C:\Demo\Spare"], 0),
            {"visibility_revision": 1, "changed_count": 2},
        )
        view = self.store.project_directories()
        self.assertEqual(
            {row["key"] for row in view["directories"]}, {"/owned/child", "/unused/child"},
        )
        self.assertEqual(
            {row["key"]: row["session_count"] for row in view["hidden_directories"]},
            {"/unused": 1, "c:/demo/spare": 2},
        )
        self.assertEqual(self.store.revisions(), revisions)
        self.store.validate_analysis(analysis)
        after = self.store.analyze("2026-10-01", "2026-10-31")
        self.assertEqual(after["summary"], analysis["summary"])
        self.assertEqual(self.store.association_status(), association)
        self.assertEqual(package.read_bytes(), frozen)

        self.sync_paths(*paths, "c:/demo/spare")
        hidden = self.store.project_directories()["hidden_directories"]
        spare = next(row for row in hidden if row["key"] == "c:/demo/spare")
        self.assertEqual(spare["session_count"], 3)
        self.assertEqual(self.change("restore", [r"c:\DEMO\spare"], 1)["changed_count"], 1)
        self.assertEqual(
            [entry["key"] for entry in self.store.project_directories()["hidden_directories"]],
            ["/unused"],
        )

    def test_persist_through_restart_and_backup_when_directory_is_no_longer_reported(self) -> None:
        self.sync_paths("/gone")
        self.change("hide", ["/gone"], 0)
        with self.store._transaction():
            self.store._db.execute("UPDATE sessions SET cwd=NULL,status='missing'")
        self.store.close()
        reopened = Store(self.store.data_dir)
        self.addCleanup(reopened.close)
        view = reopened.project_directories()
        self.assertEqual(view["directories"], [])
        self.assertEqual(view["hidden_directories"], [
            {"path": "/gone", "key": "/gone", "project_id": None, "session_count": 0},
        ])

        archive = self.root / "visibility.aha-backup"
        restored_path = self.root / "restored"
        reopened.create_backup(archive)
        Store.restore_backup(archive, restored_path)
        restored = Store(restored_path)
        self.addCleanup(restored.close)
        self.assertEqual(restored.project_directories(), view)
        result = restored.update_project_directory_visibility({
            "action": "restore", "paths": ["/gone"], "expected_revision": 1,
        })
        self.assertEqual(result, {"changed_count": 1, "visibility_revision": 2})
        self.assertEqual(restored.project_directories()["hidden_directories"], [])
        self.assertEqual(reopened.project_directories(), view)

    def test_stale_and_newly_bound_paths_abort_the_whole_batch(self) -> None:
        self.sync_paths("/free", "/future/path", "/spare")
        self.change("hide", ["/spare"], 0)
        self.assertEqual(self.change("hide", ["/spare"], 0), {
            "visibility_revision": 1, "changed_count": 0,
        })
        with self.assertRaisesRegex(AppError, "显示设置已更新") as stale:
            self.change("restore", ["/spare"], 0)
        self.assertEqual(stale.exception.status, 409)
        other = Store(self.store.data_dir)
        self.addCleanup(other.close)
        owner = other.save_project(None, "另一页绑定", "", ["/future", "/spare"])["project"]["id"]
        before = self.store.project_directories()
        self.assertEqual(before["hidden_directories"][0]["project_id"], owner)
        self.assertEqual({row["key"] for row in before["directories"]},
                         {"/free", "/future/path", "/spare"})
        with self.assertRaises(AppError) as rebound:
            self.change("hide", ["/spare"], 0)
        self.assertEqual(rebound.exception.code, "directory_not_hideable")
        for invalid in ("/future/path", "/not-recognized"):
            with self.assertRaisesRegex(AppError, "重新选择") as conflict:
                self.change("hide", ["/free", invalid], 1)
            self.assertEqual(conflict.exception.code, "directory_not_hideable")
            self.assertEqual(self.store.project_directories(), before)
        self.assertEqual(self.change("restore", ["/spare"], 1)["changed_count"], 1)

    def test_visible_limit_applies_after_filtering_hidden_paths(self) -> None:
        with self.store._transaction():
            self.store._db.executemany(
                "INSERT INTO sessions(id,cwd,status,content_hash) VALUES(?,?,'matched','test')",
                ((str(i), f"/visibility/{i:04d}") for i in range(1001)),
            )
        initial = self.store.project_directories()
        self.assertTrue(initial["directories_truncated"])
        self.assertEqual(len(initial["directories"]), 1000)
        self.change("hide", ["/visibility/0000"], 0)
        visible = self.store.project_directories()
        self.assertFalse(visible["directories_truncated"])
        self.assertEqual(visible["directories"][-1]["key"], "/visibility/1000")
        self.assertEqual(visible["hidden_directories"][0]["key"], "/visibility/0000")
