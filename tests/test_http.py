"""Authenticated loopback flows use the local ledger and finite explicit sync jobs."""

from __future__ import annotations

import hashlib
import http.client
import http.cookiejar
import io
import json
import sqlite3
import tempfile
import threading
import time
import unittest
import zipfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any
from unittest.mock import patch
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPCookieProcessor, build_opener

from native_usage_fixtures import write_rollout
from quota_usage_fixtures import (
    CARD_DUE,
    DIRECT_DUE,
    EDGE_RESPONSE,
    NATURAL_DUE,
    write_quota_rollout,
)
from test_reconciliation_batch import legacy_native_row
from test_sources import detail, price, rollup
from test_storage_helpers import source_data

from aha import __version__
from aha.codex_source_io import CodexSource, source_files
from aha.domain import AppError, build_source_data
from aha.server import JSON_LIMIT, create_server
from aha.sync import _Stager


class HTTPTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.enterContext(patch(
            "aha.source_bindings.installation_id", return_value="synthetic-http-installation"
        ))
        self.source_root = self.root / "synthetic-codex"
        self.server = create_server(self.root / "data")
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.cookie = ""
        self.csrf = ""
        self.authenticate()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)
        self.server.app.close()
        self.temporary.cleanup()

    def request(
        self,
        method: str,
        path: str,
        body: Any = None,
        headers: dict[str, str] | None = None,
        *,
        authenticated: bool = True,
    ) -> tuple[int, dict[str, str], bytes]:
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=10)
        request_headers = {"Cookie": self.cookie} if authenticated else {}
        payload = None
        if body is not None:
            payload = body if isinstance(body, bytes) else json.dumps(body).encode()
            request_headers.update(
                {
                    "Content-Type": "application/json",
                    "Origin": self.server.origin,
                    "X-AHA-CSRF": self.csrf,
                }
            )
        request_headers.update(headers or {})
        try:
            connection.request(method, path, body=payload, headers=request_headers)
            response = connection.getresponse()
            return response.status, dict(response.getheaders()), response.read()
        finally:
            connection.close()

    def json(self, method: str, path: str, body: Any = None) -> dict[str, Any]:
        status, _, payload = self.request(method, path, body)
        result = json.loads(payload)
        self.assertEqual(status, 200, result)
        self.assertIsInstance(result, dict)
        return result

    def authenticate(self) -> None:
        query = urlsplit(self.server.bootstrap_url).query
        status, headers, _ = self.request("GET", "/?" + query, authenticated=False)
        self.assertEqual(status, 303)
        self.assertEqual(headers["Location"], "/")
        self.assertIn("HttpOnly", headers["Set-Cookie"])
        self.assertIn("SameSite=Strict", headers["Set-Cookie"])
        self.cookie = headers["Set-Cookie"].split(";", 1)[0]
        self.csrf = self.json("GET", "/api/status")["csrf_token"]

    def wait_sync(self, job: dict[str, Any]) -> dict[str, Any]:
        deadline = time.monotonic() + 10
        while job["status"] == "running":
            if time.monotonic() >= deadline:
                self.fail("finite sync did not finish")
            time.sleep(0.01)
            job = self.json("GET", "/api/sync/" + job["id"])
        return job

    def configure_windows(self) -> dict[str, Any]:
        return self.json("POST", "/api/codex-sources", {
            "kind": "windows", "root": str(self.source_root),
        })

    def load_usage(self, count: int = 55) -> dict[str, Any]:
        write_rollout(self.source_root, count)
        self.configure_windows()
        completed = self.wait_sync(self.json("POST", "/api/sync", {}))
        self.assertEqual(completed["status"], "completed", completed)
        return completed

    def analyze(self, project_id: str = "all", *, mode: str = "available") -> dict[str, Any]:
        return self.json(
            "POST",
            "/api/analysis",
            {
                "start_date": "2026-09-01",
                "end_date": "2026-10-26",
                "project_id": project_id,
                "availability_mode": mode,
            },
        )

    def test_association_worklist_preview_and_atomic_apply_use_auth_and_full_filter(self) -> None:
        self.load_usage(80)
        project = self.json("POST", "/api/projects", {
            "name": "批量归属项目", "description": "", "directories": [],
        })["project"]["id"]
        self.assertEqual(
            self.request("GET", "/api/project-associations", authenticated=False)[0], 401
        )
        status = self.json("GET", "/api/project-associations")
        self.assertEqual(status["summary"]["unassigned_detail_count"], 80)
        first = self.json("GET", "/api/project-associations/records?size=50")
        self.assertEqual(len(first["rows"]), 50)
        self.assertTrue(first["has_more"])
        self.assertEqual(self.request(
            "POST", "/api/project-associations/preview", {"action": "assign"},
            {"X-AHA-CSRF": "invalid"},
        )[0], 403)
        preview = self.json("POST", "/api/project-associations/preview", {
            "action": "assign", "project_id": project, "filters": {"project_id": "unassigned"},
        })
        self.assertEqual(preview["summary"]["selected_detail_count"], 80)
        request = {"preview_id": preview["preview_id"], "reason": "核实本期消费归属",
                   "idempotency_key": "http-association-apply-test"}
        result = self.json("POST", "/api/project-associations/apply", request)
        self.assertEqual(result["changed_count"], 80)
        self.assertEqual(self.json("POST", "/api/project-associations/apply", request), result)
        self.assertEqual(self.analyze(project)["summary"]["detail_count"], 80)
        self.assertEqual(self.json("GET", "/api/project-associations")["summary"]
                         ["unassigned_detail_count"], 0)

    def test_association_preview_expires_after_project_rules_change(self) -> None:
        self.load_usage(1)
        project = self.json("POST", "/api/projects", {
            "name": "项目", "description": "", "directories": [],
        })["project"]["id"]
        preview = self.json("POST", "/api/project-associations/preview", {
            "action": "assign", "project_id": project,
        })
        changed = self.json("POST", "/api/projects/preview", {
            "project_id": project, "name": "项目", "description": "规则改变",
            "directories": ["/new/repo"],
        })
        self.json("POST", "/api/projects/apply", {
            "preview_id": changed["preview_id"], "idempotency_key": "http-project-rule-update",
        })
        code, _, payload = self.request("POST", "/api/project-associations/apply", {
            "preview_id": preview["preview_id"], "reason": "迟到的确认",
            "idempotency_key": "http-association-expired-test",
        })
        self.assertEqual(code, 409)
        self.assertEqual(json.loads(payload)["code"], "association_preview_expired")
        self.assertEqual(self.json("GET", "/api/project-associations")["summary"]
                         ["unassigned_detail_count"], 1)

    def test_directory_project_preview_and_confirm_are_atomic_authenticated_and_replayable(
        self,
    ) -> None:
        from test_storage_helpers import metadata, source_data

        self.server.app.store.sync_data(source_data(), metadata(), trust="live")
        draft = {"name": "目录整体项目", "directories": ["/work/a"]}
        self.assertEqual(self.request("POST", "/api/projects/preview", draft,
                                      {"X-AHA-CSRF": "wrong"})[0], 403)
        self.assertEqual(self.request("POST", "/api/projects", draft)[0], 409)
        preview = self.json("POST", "/api/projects/preview", draft)
        self.assertEqual(preview["summary"]["detail_count"], 1)
        self.assertEqual(self.json("GET", "/api/projects")["projects"], [])
        request = {"preview_id": preview["preview_id"],
                   "idempotency_key": "http-project-directory-confirm"}
        result = self.json("POST", "/api/projects/apply", request)
        self.assertTrue(result["project"]["directory_managed"])
        self.assertEqual(self.analyze(result["project"]["id"])["summary"]["detail_count"], 1)
        self.assertEqual(self.json("POST", "/api/projects/apply", request), result)
        wrong_endpoint, _, payload = self.request("POST", "/api/project-associations/apply", {
            "preview_id": preview["preview_id"], "reason": "不能混用预览",
            "idempotency_key": "http-project-wrong-preview-kind",
        })
        self.assertEqual(wrong_endpoint, 409)
        self.assertEqual(json.loads(payload)["code"], "association_preview_required")

    def test_directory_visibility_is_authenticated_and_leaves_analysis_usable(self) -> None:
        from test_storage_helpers import metadata

        self.server.app.store.sync_data(source_data(), metadata(), trust="live")
        preview = self.analyze()
        directories = "/api/projects/directories"
        change = directories + "/visibility"
        request = {"action": "hide", "paths": ["/work/a"], "expected_revision": 0}
        self.assertEqual(self.request("GET", directories, authenticated=False)[0], 401)
        self.assertEqual(self.request("POST", change, request, {"X-AHA-CSRF": "wrong"})[0], 403)
        for invalid in ({"expected_revision": True}, {"paths": ["/work/a", "relative"]}):
            self.assertEqual(self.request("POST", change, {**request, **invalid})[0], 400)
        self.assertEqual(len(self.json("GET", directories)["directories"]), 1)
        self.assertEqual(self.json("POST", change, request)["changed_count"], 1)
        view = self.json("GET", directories)
        self.assertEqual(view["directories"], [])
        self.assertEqual(view["hidden_directories"][0]["path"], "/work/a")
        details = self.json("GET", f"/api/analysis/{preview['analysis_id']}/details")
        self.assertEqual(len(details["rows"]), 1)
        history = self.json("GET", "/api/project-associations/records?directory=%2Fwork%2Fa")
        self.assertEqual(len(history["rows"]), 1)
        self.assertEqual(self.json("POST", change, {
            **request, "action": "restore", "expected_revision": 1,
        })["changed_count"], 1)
        self.assertEqual(self.json("GET", directories)["directories"][0]["path"], "/work/a")

    @staticmethod
    def claim(purpose: str = "项目开发") -> dict[str, Any]:
        return {"purpose": purpose, "amount": "", "currency": "CNY", "amount_note": ""}

    def test_reconciliation_endpoints_filter_and_apply_a_fixed_cross_page_selection(self) -> None:
        self.server.app.store.sync_data(source_data([
            legacy_native_row(i, total_cost_usd="0.95") for i in range(3)
        ]))
        write_rollout(self.source_root, 3)
        self.configure_windows()
        self.wait_sync(self.json("POST", "/api/sync", {}))

        root = "/api/reconciliations"
        self.assertEqual(self.json("GET", root + "/summary"), {"total": 3})
        query = root + "/page?size=1&eligibility=batch&source_id="
        empty_page = self.json("GET", query + "missing")
        self.assertEqual((empty_page["total"], empty_page["cases"]), (0, []))
        page = self.json("GET", root + "/page?size=1&eligibility=batch")
        self.assertEqual((len(page["cases"]), page["eligible_count"]), (1, 3))
        following = self.json("GET", root + "/page?size=1&eligibility=batch&cursor="
                              + page["next_cursor"])
        first = page["cases"][0]["id"]
        second = following["cases"][0]["id"]
        evidence = self.json("GET", root + f"/{first}")
        self.assertEqual(evidence["case"]["choices"], ["same", "independent"])
        self.assertIn("candidate_summary", evidence["case"])

        selection = {"filters": {"eligibility": "batch"}, "ids": [first, second]}
        preview = self.json(
            "POST", root + "/batch-preview", {**selection, "version": page["version"]},
        )
        self.assertEqual(preview["count"], 2)
        self.assertEqual(preview["candidate_count"], 2)
        self.assertEqual(preview["current_cost_usd"], "1.9")
        self.assertEqual(preview["candidate_cost_usd"], "0.000261")
        request = {**selection, "preview_hash": preview["preview_hash"], "reason": "核对原生用量",
                   "idempotency_key": "fixture-http-reconciliation"}
        result = self.json("POST", root + "/batch", request)
        self.assertEqual((result["resolved_count"], result["open_count"]), (2, 1))
        self.assertEqual(self.json("POST", root + "/batch", request), result)
        self.assertEqual(self.json("GET", root + "/summary"), {"total": 1})
        status, _, body = self.request("GET", root + f"/{first}")
        self.assertEqual((status, json.loads(body)["code"]), (409, "stale_case"))
        status, _, body = self.request("GET", root + "/page?size=1&size=2")
        self.assertEqual((status, json.loads(body)["code"]), (400, "invalid_reconciliation_filter"))

    def save(self, analysis: dict[str, Any], key: str = "http-create-key-0001") -> dict[str, Any]:
        return self.json(
            "POST",
            "/api/batches",
            {
                "analysis_id": analysis["analysis_id"],
                "claim": self.claim(),
                "idempotency_key": key,
            },
        )

    def test_auth_origin_csrf_static_and_payload_boundaries(self) -> None:
        for path in ("/", "/api/status", "/app.js", "/licenses"):
            self.assertEqual(self.request("GET", path, authenticated=False)[0], 401)
        for headers in (
            {"Host": "attacker.invalid"},
            {"Origin": "https://attacker.invalid"},
            {"Sec-Fetch-Site": "cross-site"},
        ):
            self.assertEqual(self.request("GET", "/api/status", headers=headers)[0], 403)
        for headers in ({"Origin": "null"}, {"X-AHA-CSRF": "wrong"}):
            self.assertEqual(self.request("POST", "/api/projects", {}, headers)[0], 403)
        self.assertEqual(self.request("GET", "/%2e%2e/private")[0], 400)
        self.assertEqual(self.request("GET", "/api/captures")[0], 404)
        for raw in (b'{"name":"a","name":"b"}', b'{"name":NaN}', b"[]"):
            self.assertEqual(self.request("POST", "/api/projects", raw)[0], 400)
        self.assertEqual(
            self.request("POST", "/api/projects", {}, {"Content-Length": str(JSON_LIMIT + 1)})[0],
            413,
        )
        status, headers, payload = self.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])
        self.assertEqual(headers["Referrer-Policy"], "no-referrer")
        self.assertIn('<title>aha · 用量与费用</title>', payload.decode())
        self.assertNotIn(self.server.app.bootstrap_token, payload.decode())
        self.assertEqual(self.request("GET", "/app.js")[0], 200)
        self.assertEqual(self.request("GET", "/licenses")[0], 200)

    def test_quota_http_backfills_and_keeps_each_reset_window_independent(self) -> None:
        self.enterContext(patch(
            "aha.time_ranges.current_time",
            return_value=datetime.fromisoformat("2026-12-01T10:00:00+08:00"),
        ))
        write_quota_rollout(self.source_root, compressed=True)
        self.configure_windows()
        usage_job = self.wait_sync(self.json("POST", "/api/sync", {}))
        self.assertEqual(usage_job["status"], "completed", usage_job)
        self.assertEqual(usage_job["result"]["new_count"], 14)
        with self.server.app.store.read_connection() as connection:
            facts_before = [tuple(row) for row in connection.execute(
                "SELECT record_key,version_id FROM usage_records ORDER BY record_key"
            )]
            cursors_before = [tuple(row) for row in connection.execute(
                "SELECT * FROM codex_file_progress"
            )]

        endpoint = "/api/quota-cycles"
        self.assertEqual(self.request("GET", endpoint, authenticated=False)[0], 401)
        self.assertEqual(self.request("GET", "/quota-cycles.js")[0], 200)
        self.assertEqual(self.request("GET", endpoint + "?kind=card&kind=direct")[0], 400)
        self.assertEqual(self.request("GET", endpoint + "?size=0")[0], 400)
        initial = self.json("GET", endpoint)
        self.assertEqual(initial["cycles"], [])
        self.assertTrue(initial["scope"]["required"])
        source_id = initial["scope"]["sources"][0]["id"]
        configuration = {
            "source_ids": [source_id], "since": None,
            "expected_revision": initial["scope"]["revision"],
        }
        self.assertEqual(
            self.request("POST", "/api/quota-scope", configuration, {"X-AHA-CSRF": "bad"})[0],
            403,
        )
        configured = self.json("POST", "/api/quota-scope", configuration)
        self.assertFalse(configured["required"])
        self.assertEqual(self.json("POST", "/api/quota-scope", configuration), configured)
        collected = self.wait_sync(self.json("POST", "/api/sync", {}))
        self.assertEqual(collected["status"], "completed", collected)
        self.assertEqual(collected["result"]["new_count"], 0)
        quota = collected["sources"][0]["quota"]
        self.assertEqual(quota["status"], "completed", quota)
        self.assertEqual(quota["observations"], 13)
        self.assertNotIn("quota-private-sentinel", json.dumps(collected))
        with self.server.app.store.read_connection() as connection:
            self.assertEqual(facts_before, [tuple(row) for row in connection.execute(
                "SELECT record_key,version_id FROM usage_records ORDER BY record_key"
            )])
            self.assertEqual(cursors_before, [tuple(row) for row in connection.execute(
                "SELECT * FROM codex_file_progress"
            )])

        listing = self.json("GET", endpoint)
        cycles = {cycle["scheduled_at"]: cycle for cycle in listing["cycles"]}
        self.assertEqual(len(cycles), 4, listing)
        natural, direct, card = cycles[NATURAL_DUE], cycles[DIRECT_DUE], cycles[CARD_DUE]
        self.assertEqual(natural["quota"]["used_percent"], 60)
        self.assertEqual(natural["kind"], "natural")
        self.assertEqual(natural["status"], "early")
        self.assertEqual(direct["kind"], "unknown")
        self.assertEqual(card["kind"], "unknown")
        self.assertEqual(listing["scope"]["sources"][0]["quota"]["status"], "completed")

        self.assertEqual(self.request("GET", endpoint + "?summary=false")[0], 400)
        catalog = self.json("GET", endpoint + "?kind=natural&summary=0&size=1")
        self.assertEqual(catalog["cycles"][0]["id"], natural["id"])
        self.assertNotIn("total_tokens", catalog["cycles"][0])
        compare_path = endpoint + "/compare?"
        parameters = {
            "kind": "natural", "ids": natural["id"], "as_of": catalog["as_of"],
            "revision": catalog["revision"],
        }
        compare_url = compare_path + urlencode(parameters)
        self.assertEqual(self.request("GET", compare_url, authenticated=False)[0], 401)
        self.assertEqual(self.json("GET", compare_url)["cycles"], [natural])
        for invalid, status in (
            ({"ids": direct["id"]}, 409),
            ({"ids": natural["id"] + "," + natural["id"]}, 400),
            ({"ids": ",".join(f"cycle-{index}" for index in range(25))}, 400),
            ({"ids": "../not-an-id"}, 400),
            ({"revision": ""}, 400),
            ({"kind": "bad"}, 400),
        ):
            self.assertEqual(self.request("GET", compare_path + urlencode({
                **parameters, **invalid,
            }))[0], status, invalid)

        def details_url(
            cycle_id: str, overview: dict[str, Any], **query: Any
        ) -> str:
            filters = {"as_of": overview["as_of"], "revision": overview["revision"], **query}
            return endpoint + "/" + cycle_id + "/details?" + urlencode(filters)

        direct_path = endpoint + "/" + direct["id"]
        before = self.json("GET", direct_path)
        view_url = details_url(direct["id"], before, view="pending")
        pending = self.json("GET", view_url)["rows"]
        self.assertIn(EDGE_RESPONSE, {row["time"] for row in pending})
        large = self.json("GET", details_url(direct["id"], before))["rows"]
        self.assertNotIn(EDGE_RESPONSE, {row["time"] for row in large})
        self.assertEqual(sum(int(row["total_tokens"]) for row in large),
                         int(before["summary"]["total_tokens"]))
        first = self.json("GET", details_url(direct["id"], before, size=1))
        second = self.json("GET", details_url(direct["id"], before, size=1,
                                              cursor=first["next_cursor"]))
        self.assertNotEqual(first["rows"][0]["record_key"], second["rows"][0]["record_key"])
        self.assertEqual(self.json("GET", direct_path + "/evidence")["cycle"]["id"], direct["id"])

        confirmed = self.json("POST", direct_path + "/reason", {
            "kind": "direct", "expected_revision": listing["quota_revision"],
        })
        self.assertEqual(self.request("GET", view_url)[0], 409)
        self.assertEqual(self.request("GET", compare_url)[0], 409)
        self.assertEqual(
            [cycle["id"] for cycle in self.json("GET", endpoint + "?kind=direct")["cycles"]],
            [direct["id"]],
        )
        self.json("POST", endpoint + "/" + card["id"] + "/reason", {
            "kind": "card", "expected_revision": confirmed["quota_revision"],
        })
        self.assertEqual(self.json("GET", direct_path)["summary"], before["summary"])
        repeat_job = self.wait_sync(self.json("POST", "/api/sync", {}))
        self.assertEqual(repeat_job["sources"][0]["quota"]["observations"], 0)
        self.assertEqual(self.json("GET", endpoint + "?kind=card")["cycles"][0]["id"], card["id"])

    def test_rebinding_a_source_requires_new_quota_confirmation(self) -> None:
        write_quota_rollout(self.source_root)
        self.configure_windows()
        initial = self.json("GET", "/api/quota-cycles")["scope"]
        self.json("POST", "/api/quota-scope", {
            "source_ids": [initial["sources"][0]["id"]],
            "since": None, "expected_revision": initial["revision"],
        })
        new_root = self.root / "another-source"
        write_quota_rollout(new_root)
        self.json("POST", "/api/codex-sources", {"kind": "windows", "root": str(new_root)})
        updated = self.json("GET", "/api/quota-cycles")["scope"]
        self.assertTrue(updated["required"])
        self.assertFalse(updated["sources"][0]["selected"])
        self.assertNotEqual(updated["sources"][0]["id"], initial["sources"][0]["id"])
        job = self.wait_sync(self.json("POST", "/api/sync", {}))
        self.assertNotIn("quota", job["sources"][0])

    def test_quota_catalog_and_source_settings_share_one_read_snapshot(self) -> None:
        from aha.quota_cycles import list_cycles

        store = self.server.app.store

        def update_between_queries(*args: Any, **kwargs: Any) -> dict[str, Any]:
            listed = list_cycles(*args, **kwargs)
            with store._transaction():
                store._db.execute(
                    "UPDATE settings SET value='19' WHERE key='quota_revision'"
                )
            return listed

        with patch("aha.quota_cycles.list_cycles", side_effect=update_between_queries):
            response = self.json("GET", "/api/quota-cycles")
        self.assertEqual(response["quota_revision"], response["scope"]["revision"])
        self.assertEqual(self.json("GET", "/api/quota-cycles")["quota_revision"], 19)

    def test_disabled_quota_source_keeps_old_usage_and_excludes_later_usage(self) -> None:
        read_time = datetime.fromisoformat("2026-12-01T10:00:00+08:00")
        self.enterContext(patch("aha.time_ranges.current_time", return_value=read_time))
        write_quota_rollout(self.source_root)
        self.configure_windows()
        wsl = self.root / "synthetic-wsl"
        write_rollout(
            wsl, 1, session="019aa0bf-0730-7000-8000-000000000041",
            start=datetime.fromisoformat("2026-12-01T07:00:00+08:00"),
        )

        @contextmanager
        def synthetic_sources(source: CodexSource, check: Any):
            local = CodexSource("windows", str(wsl)) if source.kind == "wsl" else source
            with source_files(local, check) as files:
                yield files

        self.enterContext(patch("aha.codex_sessions.source_files", side_effect=synthetic_sources))
        self.json("POST", "/api/codex-sources", {
            "kind": "wsl", "root": "/tmp/synthetic", "distribution": "Fixture",
        })
        cycle_endpoint = "/api/quota-cycles"
        scope = self.json("GET", cycle_endpoint)["scope"]
        self.json("POST", "/api/quota-scope", {
            "source_ids": [source["id"] for source in scope["sources"]],
            "expected_revision": scope["revision"],
        })
        initial = self.wait_sync(self.json("POST", "/api/sync", {}))
        self.assertEqual(initial["status"], "completed", initial)
        self.assertIn("暂无可核实的主周额度快照", initial["sources"][1]["quota"]["message"])
        listing = self.json("GET", cycle_endpoint)
        card = next(item for item in listing["cycles"] if item["scheduled_at"] == CARD_DUE)
        self.assertEqual(card["record_count"], 3)
        self.assertEqual(card["total_tokens"], "180")
        windows_id = next(
            item["id"] for item in listing["scope"]["sources"] if item["kind"] == "windows"
        )
        cutoff = datetime.fromisoformat("2026-12-01T07:45:00+08:00")
        with patch("aha.time_ranges.current_time", return_value=cutoff):
            self.json("POST", "/api/quota-scope", {
                "source_ids": [windows_id], "expected_revision": listing["scope"]["revision"],
            })
        write_rollout(wsl, 2, session="019aa0bf-0730-7000-8000-000000000042", start=cutoff)
        next_sync = self.wait_sync(self.json("POST", "/api/sync", {}))
        self.assertEqual(next_sync["result"]["new_count"], 2, next_sync)
        self.assertNotIn("quota", next_sync["sources"][1])
        current = self.json("GET", cycle_endpoint + "/" + card["id"])
        self.assertEqual(current["summary"]["record_count"], 3)
        self.assertEqual(current["summary"]["total_tokens"], "180")

    def test_startup_is_once_per_launch_and_queries_are_not_locked_by_sync(self) -> None:
        write_rollout(self.source_root, 1)
        self.configure_windows()
        entered, release = threading.Event(), threading.Event()

        def sync(*args: Any, **kwargs: Any) -> dict[str, Any]:
            entered.set()
            release.wait(timeout=5)
            return {"state": "completed"}

        with patch.object(self.server.app.store, "sync_codex", side_effect=sync) as mocked:
            first = self.json("POST", "/api/sync", {"trigger": "startup"})
            self.assertTrue(entered.wait(timeout=2))
            try:
                second = self.json("POST", "/api/sync", {"trigger": "startup"})
                self.assertEqual(first["id"], second["id"])
                began = time.monotonic()
                self.json("GET", "/api/ledger")
                self.assertLess(time.monotonic() - began, 1)
                self.assertEqual(self.request("POST", "/api/sync", {})[0], 409)
            finally:
                release.set()
            self.assertEqual(self.wait_sync(first)["status"], "completed")
            self.assertEqual(
                self.json("POST", "/api/sync", {"trigger": "startup"})["id"], first["id"]
            )
            self.assertEqual(mocked.call_count, 1)

    def test_startup_reads_all_batches_of_the_initial_range_under_one_job(self) -> None:
        rollout = write_rollout(self.source_root, 7)
        planned_bytes = rollout.stat().st_size
        self.configure_windows()
        between_batches, resume = threading.Event(), threading.Event()
        sync_codex = self.server.app.store.sync_codex
        calls = 0

        def sync(*args: Any, **kwargs: Any) -> dict[str, Any]:
            nonlocal calls
            calls += 1
            if calls == 2:
                between_batches.set()
                self.assertTrue(resume.wait(5))
            return sync_codex(*args, **kwargs)

        with patch("aha.codex_sessions.MAX_FILE_EVENTS", 2), patch.object(
            self.server.app.store, "sync_codex", side_effect=sync
        ):
            job = self.json("POST", "/api/sync", {"trigger": "startup"})
            try:
                self.assertTrue(between_batches.wait(5))
                mid = self.json("GET", f"/api/sync/{job['id']}")
                self.assertEqual(mid["status"], "running", mid)
                source = mid["sources"][0]
                progress = source["progress"]
                self.assertEqual(progress["phase"], "reading")
                self.assertEqual(progress["batch"], 2)
                self.assertEqual(progress["total_bytes"], planned_bytes)
                self.assertLess(0, progress["committed_bytes"])
                self.assertLess(progress["committed_bytes"], planned_bytes)
                self.assertEqual(progress["read_bytes"], progress["committed_bytes"])
                self.assertEqual(progress["new_count"], 2)
                ledger = self.json("GET", "/api/ledger")
                self.assertEqual(source["result"]["data_revision"], ledger["data_revision"])
                self.assertEqual(ledger["counts"]["detail_count"], 2)
                self.assertIsNone(ledger["last_successful_sync_at"])
                self.assertEqual(self.json("GET", "/api/status")["sync"], mid)
                repeat = self.json("POST", "/api/sync", {"trigger": "startup"})
                self.assertEqual(repeat["id"], job["id"])
                self.assertEqual(self.request("POST", "/api/sync", {})[0], 409)
                write_rollout(self.source_root, 9, first_index=7)
            finally:
                resume.set()
            finished = self.wait_sync(job)

        self.assertGreater(calls, 1)
        self.assertEqual(finished["id"], job["id"])
        self.assertEqual(finished["status"], "completed", finished)
        self.assertEqual(finished["result"]["new_count"], 7)
        source = finished["sources"][0]
        self.assertEqual(source["progress"]["phase"], "complete")
        self.assertEqual(source["progress"]["committed_bytes"], planned_bytes)
        self.assertEqual(source["progress"]["new_count"], 7)
        self.assertEqual(source["result"]["files"], 1)
        self.assertEqual(source["result"]["issues"], {})
        with self.server.app.store.read_connection() as connection:
            runs = connection.execute(
                "SELECT COUNT(*),COUNT(startup_id) FROM sync_runs WHERE trigger='startup'"
            ).fetchone()
            self.assertEqual(tuple(runs), (calls, 1))
        follow_up = self.wait_sync(self.json("POST", "/api/sync", {}))
        self.assertEqual(follow_up["result"]["new_count"], 2)
        replay = self.wait_sync(self.json("POST", "/api/sync", {}))
        self.assertEqual(replay["sources"][0]["status"], "no_change")
        self.assertEqual(self.analyze()["summary"]["detail_count"], 9)

    def test_cancel_before_later_batch_commits_preserves_progress_and_resumes(self) -> None:
        self.load_usage(1)
        before = self.json("GET", "/api/ledger")
        write_rollout(self.source_root, 7, first_index=1)
        committing, release = threading.Event(), threading.Event()
        sync_codex = self.server.app.store.sync_codex
        calls = 0

        def sync(*args: Any, **kwargs: Any) -> dict[str, Any]:
            nonlocal calls
            calls += 1
            if calls == 2:
                on_commit = kwargs["on_commit"]

                def block_commit() -> None:
                    on_commit()
                    committing.set()
                    self.assertTrue(release.wait(5))

                kwargs["on_commit"] = block_commit
            return sync_codex(*args, **kwargs)

        with patch("aha.codex_sessions.MAX_FILE_EVENTS", 2), patch.object(
            self.server.app.store, "sync_codex", side_effect=sync
        ):
            job = self.json("POST", "/api/sync", {})
            try:
                self.assertTrue(committing.wait(5))
                current = self.json("GET", f"/api/sync/{job['id']}")
                progress = current["sources"][0]["progress"]
                checkpoint = progress["committed_bytes"]
                self.assertEqual(progress["phase"], "committing")
                self.assertGreater(progress["read_bytes"], checkpoint)
                self.assertEqual(progress["new_count"], 2)
                self.assertEqual(self.analyze()["summary"]["detail_count"], 3)
                self.json("POST", f"/api/sync/{job['id']}/cancel", {})
            finally:
                release.set()
            finished = self.wait_sync(job)

        self.assertEqual(finished["status"], "cancelled", finished)
        source = finished["sources"][0]
        self.assertEqual(source["progress"]["phase"], "paused")
        self.assertEqual(source["progress"]["read_bytes"], checkpoint)
        self.assertEqual(source["result"]["new_count"], 2)
        stopped = self.json("GET", "/api/ledger")
        self.assertEqual(stopped["counts"]["detail_count"], 3)
        self.assertEqual(stopped["last_attempt"]["error_code"], "sync_cancelled")
        self.assertEqual(stopped["last_successful_sync_at"], before["last_successful_sync_at"])
        resumed = self.wait_sync(self.json("POST", "/api/sync", {}))
        self.assertEqual(resumed["status"], "completed", resumed)
        self.assertEqual(resumed["result"]["new_count"], 4)
        self.assertEqual(self.analyze()["summary"]["detail_count"], 7)

    def test_failed_sync_keeps_local_data_and_previous_preview(self) -> None:
        self.load_usage()
        analysis = self.analyze()
        before = self.json("GET", "/api/ledger")
        self.source_root.rename(self.root / "disconnected")
        job = self.json("POST", "/api/sync", {})
        failed = self.wait_sync(job)
        self.assertEqual(failed["status"], "failed")
        after = self.json("GET", "/api/ledger")
        self.assertEqual(before["data_revision"], after["data_revision"])
        self.assertEqual(before["counts"], after["counts"])
        self.assertEqual(before["last_successful_sync_at"], after["last_successful_sync_at"])
        self.assertEqual(after["last_attempt"]["state"], "failed")
        self.assertEqual(after["last_attempt"]["error_message"], failed["message"])
        self.assertEqual(self.json("GET", "/api/status")["sync"], failed)
        with patch.object(
            self.server.app.store, "sync_codex", side_effect=AssertionError("query read source")
        ):
            page = self.json("GET", f"/api/analysis/{analysis['analysis_id']}/details?kind=detail")
            self.assertEqual(len(page["rows"]), 50)
            self.json("GET", "/api/ledger")
        recovered = self.load_usage()
        self.assertEqual(self.json("GET", "/api/status")["sync"], recovered)
        self.assertEqual(self.json("GET", "/api/ledger")["last_attempt"]["state"], "completed")

    def test_failed_first_sync_has_recoverable_status_and_no_success_time(self) -> None:
        code, _, raw = self.request("POST", "/api/sync", {})
        self.assertEqual(code, 409)
        self.assertEqual(json.loads(raw)["code"], "source_binding_required")
        write_rollout(self.source_root, 1)
        self.configure_windows()
        self.source_root.rename(self.root / "disconnected")
        failed = self.wait_sync(self.json("POST", "/api/sync", {}))
        self.assertEqual(failed["status"], "failed")
        status = self.json("GET", "/api/status")
        self.assertEqual(status["sync"], failed)
        self.assertIsNone(status["ledger"]["last_successful_sync_at"])
        self.assertEqual(status["ledger"]["last_attempt"]["state"], "failed")
        self.assertEqual(status["ledger"]["last_attempt"]["error_message"], failed["message"])

    def test_job_reports_failure_while_database_cleanup_waits_for_writer(self) -> None:
        self.load_usage(1)
        analysis = self.analyze()
        before = self.json("GET", "/api/ledger")
        write_rollout(self.source_root, 521, first_index=1)
        trigger, locked, release = threading.Event(), threading.Event(), threading.Event()
        original_flush = _Stager.flush
        flushes = 0

        def hold_writer() -> None:
            self.assertTrue(trigger.wait(5))
            with closing(sqlite3.connect(self.root / "data" / "aha.sqlite3")) as connection:
                connection.execute("BEGIN IMMEDIATE")
                locked.set()
                try:
                    self.assertTrue(release.wait(10))
                finally:
                    connection.rollback()

        def blocked_flush(stager):
            nonlocal flushes
            flushes += 1
            if flushes == 2:
                trigger.set()
                self.assertTrue(locked.wait(5))
            return original_flush(stager)

        with ThreadPoolExecutor(max_workers=1) as pool:
            writer = pool.submit(hold_writer)
            try:
                with patch.object(_Stager, "flush", blocked_flush):
                    failed = self.wait_sync(self.json("POST", "/api/sync", {}))
                self.assertEqual(failed["status"], "failed")
                self.assertEqual(failed["code"], "store_busy")
                self.assertFalse(writer.done())
                status = self.json("GET", "/api/status")
                self.assertEqual(status["sync"], failed)
                self.assertEqual(status["ledger"]["last_attempt"]["state"], "running")
                self.assertEqual(status["ledger"]["counts"], before["counts"])
                self.assertEqual(
                    status["ledger"]["last_successful_sync_at"], before["last_successful_sync_at"]
                )
                self.assertEqual(len(self.json(
                    "GET", f"/api/analysis/{analysis['analysis_id']}/details?kind=detail"
                )["rows"]), 1)
            finally:
                release.set()
            writer.result(timeout=5)

        self.assertEqual(self.wait_sync(self.json("POST", "/api/sync", {}))["status"], "completed")
        with self.server.app.store.read_connection() as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM sync_stage").fetchone()[0], 0)

    def test_native_sources_run_independently_and_old_entry_points_are_retired(self) -> None:
        write_rollout(self.source_root, 2)
        self.configure_windows()
        with patch("aha.server.codex_sessions.probe_source", side_effect=lambda source: source):
            self.json("POST", "/api/codex-sources", {
                "kind": "wsl", "distribution": "Synthetic", "root": "/synthetic/codex",
            })
        sync_codex = self.server.app.store.sync_codex

        def sync(source: Any, *args: Any, **kwargs: Any) -> dict[str, Any]:
            if source.kind == "wsl":
                raise AppError("wsl_unavailable", "WSL 当前不可用。", 409)
            return sync_codex(source, *args, **kwargs)

        with patch.object(self.server.app.store, "sync_codex", side_effect=sync):
            job = self.wait_sync(self.json("POST", "/api/sync", {"trigger": "startup"}))
            self.assertEqual(job["status"], "needs_review", job)
            self.assertEqual(job["result"]["new_count"], 2)
            windows, wsl = job["sources"]
            self.assertEqual(windows["status"], "completed")
            self.assertIsNotNone(windows["last_success_at"])
            self.assertIn("coverage_from", windows["result"])
            self.assertEqual(wsl["status"], "unavailable")
            self.assertIsNone(wsl["last_success_at"])
            repeat = self.wait_sync(self.json("POST", "/api/sync", {}))
            self.assertEqual(repeat["result"]["new_count"], 0)
            self.assertEqual(repeat["sources"][0]["status"], "no_change")

        self.assertEqual(self.analyze()["summary"]["detail_count"], 2)
        for route in ("/api/source/sqlite", "/api/source/sql", "/api/source/binding"):
            self.assertEqual(self.request("POST", route, {})[0], 404)
        self.assertEqual(self.request("POST", "/api/sync", {"path": "old.db"})[0], 400)

    def test_cancel_after_first_source_has_committed_keeps_its_results(self) -> None:
        write_rollout(self.source_root, 1)
        self.configure_windows()
        with patch("aha.server.codex_sessions.probe_source", side_effect=lambda source: source):
            self.json("POST", "/api/codex-sources", {
                "kind": "wsl", "distribution": "Synthetic", "root": "/synthetic/codex",
            })
        sync_codex = self.server.app.store.sync_codex
        entered = threading.Event()

        def sync(source: Any, *args: Any, **kwargs: Any) -> dict[str, Any]:
            if source.kind != "wsl":
                return sync_codex(source, *args, **kwargs)
            entered.set()
            self.assertTrue(kwargs["cancel"].wait(5))
            raise AppError("sync_cancelled", "同步已取消。", 409)

        with patch.object(self.server.app.store, "sync_codex", side_effect=sync):
            job = self.json("POST", "/api/sync", {})
            self.assertTrue(entered.wait(5))
            self.json("POST", f"/api/sync/{job['id']}/cancel", {})
            finished = self.wait_sync(job)
        self.assertEqual(finished["status"], "cancelled")
        self.assertEqual([source["status"] for source in finished["sources"]],
                         ["completed", "cancelled"])
        self.assertEqual(self.analyze()["summary"]["detail_count"], 1)

    def test_scoped_history_sync_defaults_to_last_legacy_day_and_can_expand(self) -> None:
        newer = datetime.fromisoformat("2026-10-27T08:00:00+08:00")
        self.server.app.store.sync_data(build_source_data(
            [detail(created_at=int(newer.timestamp()))], [], [price()], {},
        ))
        write_rollout(self.source_root, 1)
        write_rollout(
            self.source_root, 1,
            session="019aa0bf-0730-7000-8000-000000000002", start=newer,
        )
        self.assertEqual(
            self.json("GET", "/api/codex-sources")["history_default_since"], "2026-10-27"
        )
        self.assertEqual(self.configure_windows()["sources"][0]["since"], "2026-10-27")
        first = self.wait_sync(self.json("POST", "/api/sync", {}))
        self.assertEqual(first["result"]["new_count"], 1)
        self.assertTrue(first["sources"][0]["result"]["coverage_from"].startswith("2026-10-27"))
        self.assertEqual(self.json("POST", "/api/codex-sources", {
            "kind": "windows", "root": str(self.source_root), "since": "2026-10-26",
        })["sources"][0]["since"], "2026-10-26")
        second = self.wait_sync(self.json("POST", "/api/sync", {}))
        self.assertEqual(second["result"]["new_count"], 1)
        self.assertEqual(self.json("GET", "/api/ledger")["counts"]["detail_count"], 3)

    def test_partial_source_does_not_replace_last_success_or_clear_history(self) -> None:
        self.load_usage(3)
        before = self.json("GET", "/api/ledger")
        rollout = next(self.source_root.rglob("*.jsonl"))
        with rollout.open("ab") as stream:
            stream.write(b'{"timestamp":\"bad\",broken}\n')
        job = self.wait_sync(self.json("POST", "/api/sync", {}))
        self.assertEqual(job["status"], "needs_review", job)
        self.assertEqual(job["sources"][0]["status"], "partial")
        after = self.json("GET", "/api/ledger")
        self.assertEqual(after["last_successful_sync_at"], before["last_successful_sync_at"])
        self.assertEqual(after["counts"]["detail_count"], 3)
        self.assertEqual(self.analyze()["summary"]["detail_count"], 3)

    def test_all_preview_tabs_use_local_cursor_pages_and_revision_binding(self) -> None:
        self.load_usage()
        analysis = self.analyze(mode="all")
        self.assertNotIn("details", analysis)
        self.assertNotIn("members", analysis)
        self.assertNotIn("daily", analysis)
        path = f"/api/analysis/{analysis['analysis_id']}/details"
        first = self.json("GET", path + "?kind=detail&size=50")
        self.assertEqual(len(first["rows"]), 50)
        from urllib.parse import quote

        second = self.json(
            "GET", path + "?kind=detail&size=50&cursor=" + quote(first["next_cursor"])
        )
        self.assertEqual(len(second["rows"]), 5)
        self.assertFalse(
            {r["record_key"] for r in first["rows"]} & {r["record_key"] for r in second["rows"]}
        )
        self.assertEqual(self.request("GET", path + "?size=201")[0], 400)
        for kind in ("daily", "models"):
            page = self.json("GET", path + "?kind=" + kind)
            self.assertLessEqual(len(page["rows"]), 50)
        code, _, raw = self.request("GET", path + "?kind=rollup")
        self.assertEqual(code, 400)
        self.assertEqual(json.loads(raw)["code"], "invalid_grain")
        self.load_usage(56)
        self.assertEqual(self.request("GET", path + "?kind=detail")[0], 409)

    def test_assignment_and_project_queries_use_local_records(self) -> None:
        self.load_usage(3)
        analysis = self.analyze()
        rows = self.json("GET", f"/api/analysis/{analysis['analysis_id']}/details")["rows"]
        project = self.json("POST", "/api/projects", {"name": "本地项目"})["project"]
        self.json(
            "POST",
            "/api/assignments",
            {"keys": [rows[0]["record_key"]], "project_id": project["id"]},
        )
        self.assertEqual(int(self.analyze(project["id"])["summary"]["detail_count"]), 1)
        self.assertEqual(
            self.request("GET", f"/api/analysis/{analysis['analysis_id']}/details")[0], 409
        )

    def test_home_trend_and_daily_filter_require_auth_and_current_analysis(self) -> None:
        self.load_usage(3)
        home = self.analyze()
        path = f"/api/analysis/{home['analysis_id']}"
        trend = path + "/trend"
        daily = path + "/details?kind=daily"
        self.assertEqual(self.request("GET", trend, authenticated=False)[0], 401)
        result = self.json("GET", trend)
        self.assertEqual(result["grain"], "month")
        self.assertEqual([point["record_count"] for point in result["points"]], [0, 3])
        self.assertEqual(result["points"][1]["total_cost_usd"], home["summary"]["total_cost_usd"])
        actual = self.json("GET", daily + "&day=2026-10-26")["rows"]
        self.assertEqual(sum(row["record_count"] for row in actual), 3)
        self.assertEqual(self.json("GET", daily + "&day=2026-09-01")["rows"], [])
        for invalid in (
            daily + "&day=2026-09-31",
            daily + "&day=2026-10-27",
            daily + "&day=2026-10-26&day=2026-09-01",
            path + "/details?kind=detail&day=2026-10-26",
        ):
            with self.subTest(url=invalid):
                self.assertEqual(self.request("GET", invalid)[0], 400)
        self.save(home)
        for old in (trend, daily + "&day=2026-10-26"):
            code, _, payload = self.request("GET", old)
            self.assertEqual(code, 409)
            self.assertEqual(json.loads(payload)["code"], "availability_changed")

    def test_target_preview_cannot_be_used_for_new_batch_and_frozen_revision_is_stable(
        self,
    ) -> None:
        self.load_usage(3)
        saved = self.save(self.analyze())
        batch_id = saved.get("batch_id", saved["id"])
        batch = self.json("GET", "/api/batches/" + batch_id)
        preview = self.json(
            "POST",
            f"/api/batches/{batch_id}/analysis",
            {
                "start_date": "2026-09-01",
                "end_date": "2026-10-26",
                "base_version": 1,
                "expected_generation": batch["generation"],
            },
        )
        code, _, body = self.request(
            "POST",
            "/api/batches",
            {
                "analysis_id": preview["analysis_id"],
                "claim": self.claim(),
                "idempotency_key": "http-borrow-target-key",
            },
        )
        self.assertEqual(code, 409, body)
        self.assertEqual(json.loads(body)["code"], "analysis_target_mismatch")
        old_path = f"/api/batches/{batch_id}/revisions/1/download"
        original = self.request("GET", old_path)[2]
        self.json("POST", "/api/projects", {"name": "后来新增项目"})
        revised = self.json(
            "POST",
            f"/api/batches/{batch_id}/revisions",
            {
                "base_version": 1,
                "expected_generation": batch["generation"],
                "claim": self.claim("修改用途"),
                "idempotency_key": "http-frozen-revision-key",
            },
        )
        self.assertEqual(revised["version"], 2)
        self.assertEqual(original, self.request("GET", old_path)[2])

    def test_download_streams_original_package_and_head_has_no_body(self) -> None:
        self.load_usage(3)
        saved = self.save(self.analyze())
        batch_id = saved.get("batch_id", saved["id"])
        path = f"/api/batches/{batch_id}/revisions/{saved['version']}/download"
        with patch.object(Path, "read_bytes", side_effect=AssertionError("whole package read")):
            status, headers, raw = self.request("GET", path)
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Type"], "application/zip")
        self.assertIn("filename*=UTF-8''", headers["Content-Disposition"])
        self.assertEqual(hashlib.sha256(raw).hexdigest(), saved["sha256"])
        status, head, body = self.request("HEAD", path)
        self.assertEqual(status, 200)
        self.assertEqual(body, b"")
        self.assertEqual(int(head["Content-Length"]), len(raw))
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            self.assertEqual(
                set(archive.namelist()),
                {"使用明细.csv", "每日汇总.csv", "费用说明.html", "导出信息.json"},
            )

    def test_persistent_idempotency_replays_after_preview_cache_is_cleared(self) -> None:
        self.load_usage(3)
        analysis = self.analyze()
        payload = {
            "analysis_id": analysis["analysis_id"],
            "claim": self.claim(),
            "idempotency_key": "http-persistent-replay-key",
        }
        first = self.json("POST", "/api/batches", payload)
        self.server.app.invalidate()
        replay = self.json("POST", "/api/batches", payload)
        self.assertEqual(first["id"], replay["id"])
        self.assertEqual(first["version"], replay["version"])
        self.assertEqual(len(self.json("GET", "/api/batches")["batches"]), 1)

    def test_two_instances_keep_sessions_in_one_browser_cookie_jar(self) -> None:
        other = create_server(self.root / "other-data")
        thread = threading.Thread(target=other.serve_forever, daemon=True)
        thread.start()
        browser = build_opener(HTTPCookieProcessor(http.cookiejar.CookieJar()))
        try:
            for server in (self.server, other):
                with browser.open(server.bootstrap_url, timeout=10) as response:
                    self.assertEqual(response.status, 200)
            for server in (self.server, other):
                with browser.open(server.origin + "/api/status", timeout=10) as response:
                    status = json.load(response)
                self.assertEqual(status["version"], __version__)
        finally:
            other.shutdown()
            other.server_close()
            thread.join(timeout=3)
            other.app.close()

    def test_time_range_status_assets_and_invalid_requests_do_not_create_previews(self) -> None:
        with patch("aha.time_ranges.current_time", return_value=datetime.fromisoformat(
            "2026-10-26T08:00:59+08:00"
        )):
            status = self.json("GET", "/api/status")
        self.assertEqual(status["now"], "2026-10-26T08:00:59+08:00")
        self.assertEqual(status["today"], "2026-10-26")
        for asset in ("/form-controls.js", "/time-range-picker.js"):
            status_code, headers, body = self.request("GET", asset)
            self.assertEqual(status_code, 200)
            self.assertEqual(headers["Content-Type"], "text/javascript; charset=utf-8")
            self.assertTrue(body)
        valid = {"kind": "custom", "start": "2026-10-26T08:00",
                 "end": "2026-10-26T08:00", "follow_now": False}
        before = len(self.server.app.analyses)
        for body in (
            {"time_range": None},
            {"time_range": valid, "start_date": "2026-10-26"},
            {"time_range": valid, "end_date": "2026-10-26"},
            {"time_range": {**valid, "start": "2026-10-26T08:00Z"}},
            {"time_range": {**valid, "rollup_policy": "all"}},
            {"time_range": {"kind": "preset", "preset": "all", "follow_now": False}},
        ):
            with self.subTest(body=body):
                code, _, raw = self.request("POST", "/api/analysis", body)
                self.assertEqual(code, 400, raw)
                self.assertEqual(json.loads(raw)["code"], "invalid_time_range")
                self.assertEqual(len(self.server.app.analyses), before)

    def test_exact_time_analysis_both_routes_save_and_old_download(self) -> None:
        self.load_usage(55)
        selected = {"kind": "preset", "preset": "last_24h", "follow_now": False,
                    "end_before": "2026-10-26T08:00:10+08:00"}
        analysis = self.json("POST", "/api/analysis", {"time_range": selected})
        self.assertEqual(analysis["summary"]["record_count"], 10)
        self.assertEqual(analysis["time_range"]["start_at"], "2026-10-25T08:00:10+08:00")
        self.assertTrue(analysis["summary_complete"])
        for kind in ("detail", "daily", "models"):
            page = self.json("GET", f"/api/analysis/{analysis['analysis_id']}/details?kind={kind}")
            represented = len(page["rows"]) if kind == "detail" else sum(
                row["record_count"] for row in page["rows"])
            self.assertEqual(represented, 10)
        with patch("aha.time_ranges.current_time", side_effect=AssertionError("save read clock")):
            saved = self.save(analysis, "precise-http-create")
        batch_id = saved["id"]
        old_url = f"/api/batches/{batch_id}/revisions/1/download"
        original = self.request("GET", old_url)[2]
        with zipfile.ZipFile(io.BytesIO(original)) as package:
            manifest = json.loads(package.read("导出信息.json"))
            self.assertEqual(manifest["manifest_version"], 5)
            self.assertEqual(manifest["selection"]["time_range"], analysis["time_range"])
            self.assertEqual(len(manifest["members"]), 10)
        own = self.json("POST", f"/api/batches/{batch_id}/analysis", {
            "time_range": selected, "base_version": 1, "expected_generation": saved["generation"],
        })
        self.assertEqual(own["summary"], analysis["summary"])
        self.assertEqual(own["availability"]["excluded_summary"]["record_count"], 0)
        code, _, raw = self.request("GET", f"/api/analysis/{own['analysis_id']}/trend")
        self.assertEqual(code, 409)
        self.assertEqual(json.loads(raw)["code"], "analysis_target_mismatch")
        status_code, _, raw = self.request("POST", "/api/batches", {
            "analysis_id": own["analysis_id"], "claim": self.claim(),
            "idempotency_key": "cannot-reuse-target",
        })
        self.assertEqual(status_code, 409, raw)
        self.assertEqual(json.loads(raw)["code"], "analysis_target_mismatch")
        revision = self.json("POST", f"/api/batches/{batch_id}/revisions", {
            "analysis_id": own["analysis_id"], "claim": self.claim("补充用途"),
            "base_version": 1, "expected_generation": saved["generation"],
            "idempotency_key": "precise-current-revision",
        })
        self.assertEqual(revision["version"], 2)
        self.assertEqual(revision["time_range"], own["time_range"])
        self.assertEqual(self.request("GET", old_url)[2], original)

    def test_partial_day_preview_and_package_use_only_historical_detail(self) -> None:
        event = int(datetime.fromisoformat("2026-10-26T08:00:00+08:00").timestamp())
        self.server.app.store.sync_data(build_source_data(
            [detail(created_at=event)], [rollup(date="2026-10-26", model="rollup-only-model")],
            [price()], {},
        ))
        analysis = self.json("POST", "/api/analysis", {"time_range": {
            "kind": "custom", "start": "2026-10-26T08:00", "end": "2026-10-26T08:00",
            "follow_now": False,
        }})
        self.assertTrue(analysis["summary_complete"])
        self.assertEqual(analysis["pending_count"], 0)
        self.assertEqual(analysis["summary"]["record_count"], 1)
        self.assertEqual(analysis["availability"]["excluded_summary"]["total_cost_usd"], "0")
        self.assertNotIn("time_coverage", analysis)
        self.assertFalse(self.json("POST", "/api/batches/preview", {
            "analysis_id": analysis["analysis_id"], "claim": self.claim(),
        })["blocking"])
        saved = self.save(analysis, "http-incomplete-save")
        package_url = f"/api/batches/{saved['id']}/revisions/1/download"
        with zipfile.ZipFile(io.BytesIO(self.request("GET", package_url)[2])) as package:
            manifest = json.loads(package.read("导出信息.json"))
            self.assertEqual(manifest["summary"]["record_count"], 1)
            self.assertTrue(manifest["summary_complete"])
            self.assertNotIn("time_coverage", manifest)


if __name__ == "__main__":
    unittest.main()
