"""Verify an actual Windows EXE with isolated synthetic sources and local HTTP."""

from __future__ import annotations

import argparse
import csv
import ctypes
import hashlib
import http.client
import io
import json
import os
import runpy
import sqlite3
import subprocess
import sys
import time
import zipfile
from contextlib import closing
from ctypes import wintypes
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from build_windows import read_source_version

BEIJING = timezone(timedelta(hours=8))
MEMBER_NAMES = {"使用明细.csv", "每日汇总.csv", "费用说明.html", "导出信息.json"}
ROW_COUNT = 3
EXPECTED_COST = Decimal("0.0003915")
EXPECTED_TOKENS = 90
EXPECTED_MODEL = "gpt-6.2-sol"


class VerificationError(ValueError):
    """Safe verification failure that does not include credentials or private paths."""


def require(condition: bool, message: str) -> None:
    if not condition:
        raise VerificationError(message)


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def pe_version(executable: Path) -> dict[str, Any]:
    """Read fixed and string Windows version fields through the native API."""
    if sys.platform != "win32":
        raise VerificationError("Native Windows is required for PE inspection.")
    api = ctypes.WinDLL("version", use_last_error=True)
    api.GetFileVersionInfoSizeW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(wintypes.DWORD)]
    api.GetFileVersionInfoSizeW.restype = wintypes.DWORD
    api.GetFileVersionInfoW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
    ]
    api.GetFileVersionInfoW.restype = wintypes.BOOL
    api.VerQueryValueW.argtypes = [
        wintypes.LPCVOID, wintypes.LPCWSTR,
        ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wintypes.UINT),
    ]
    api.VerQueryValueW.restype = wintypes.BOOL
    unused = wintypes.DWORD()
    size = api.GetFileVersionInfoSizeW(str(executable), ctypes.byref(unused))
    require(bool(size), "EXE has no readable Windows version resource.")
    buffer = ctypes.create_string_buffer(size)
    require(bool(api.GetFileVersionInfoW(str(executable), 0, size, buffer)),
            "Cannot read Windows version resource.")

    def query(key: str) -> ctypes.c_void_p:
        pointer, length = ctypes.c_void_p(), wintypes.UINT()
        require(bool(api.VerQueryValueW(buffer, key, ctypes.byref(pointer),
                                       ctypes.byref(length))) and bool(pointer.value),
                "Windows version resource is incomplete.")
        return pointer

    fixed = ctypes.cast(query("\\"), ctypes.POINTER(wintypes.DWORD))
    require(fixed[0] == 0xFEEF04BD, "Windows fixed version signature is invalid.")
    result: dict[str, Any] = {}
    for name, offset in (("file", 2), ("product", 4)):
        result[name + "_version_parts"] = [
            fixed[offset] >> 16, fixed[offset] & 0xFFFF,
            fixed[offset + 1] >> 16, fixed[offset + 1] & 0xFFFF,
        ]
        key = "FileVersion" if name == "file" else "ProductVersion"
        result[name + "_version"] = ctypes.wstring_at(
            query("\\StringFileInfo\\040904B0\\" + key)
        )
    return result


def isolated_environment(root: Path) -> tuple[dict[str, str], Path]:
    """Refuse unknown nonempty directories; never borrow a real user profile."""
    if root.exists():
        require(root.is_dir() and not any(root.iterdir()),
                "Verification data root must be new or empty.")
    root.mkdir(parents=True, exist_ok=True)
    (root / ".aha-artifact-verification.json").write_text(
        json.dumps({"schema_version": 1, "owner": "aha-artifact-verification"}) + "\n",
        encoding="utf-8",
    )
    profile = root / "synthetic-profile"
    for relative in ("AppData/Local", "AppData/Roaming", "Temp"):
        (profile / relative).mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env.pop("PYTHONPATH", None)
    env.pop("PYTHONHOME", None)
    env.pop("CODEX_HOME", None)
    env.update({
        "USERPROFILE": str(profile), "HOME": str(profile),
        "HOMEDRIVE": profile.drive, "HOMEPATH": str(profile)[len(profile.drive):],
        "LOCALAPPDATA": str(profile / "AppData/Local"),
        "APPDATA": str(profile / "AppData/Roaming"),
        "XDG_CONFIG_HOME": str(profile / ".config"),
        "XDG_DATA_HOME": str(profile / ".local/share"),
        "TEMP": str(profile / "Temp"), "TMP": str(profile / "Temp"),
    })
    return env, profile


class Client:
    def __init__(self, descriptor: dict[str, Any]) -> None:
        address = descriptor.get("bootstrap_url")
        if not isinstance(address, str):
            raise VerificationError("Missing private launch address.")
        parsed = urlsplit(address)
        tokens = parse_qs(parsed.query, max_num_fields=2)
        require(
            parsed.scheme == "http" and parsed.hostname == "127.0.0.1"
            and parsed.port is not None and 0 < parsed.port < 65536
            and parsed.path == "/" and not parsed.username and not parsed.password
            and not parsed.fragment and set(tokens) == {"token"}
            and len(tokens["token"]) == 1 and len(tokens["token"][0]) >= 16,
            "Launch descriptor does not name an allowed loopback service.",
        )
        self.port = parsed.port
        self.origin = f"http://127.0.0.1:{self.port}"
        self.cookie, self.csrf = "", ""
        status, headers, _ = self.request("GET", "/?" + parsed.query, expected=303)
        require(status == 303 and headers.get("location") == "/",
                "Bootstrap authentication did not redirect locally.")
        cookie = headers.get("set-cookie", "")
        require("HttpOnly" in cookie and "SameSite=Strict" in cookie,
                "Bootstrap cookie lacks required protections.")
        self.cookie = cookie.split(";", 1)[0]
        identity = self.json("GET", "/api/instance")
        require(
            identity.get("application") == "aha"
            and identity.get("state") == "ready"
            and all(identity.get(key) == descriptor.get(key)
                    for key in ("protocol_version", "run_id", "profile_id")),
            "Launch identity does not match the owned instance.",
        )
        self.csrf = self.json("GET", "/api/status")["csrf_token"]

    def request(
        self, method: str, path: str, body: dict[str, Any] | bytes | None = None,
        *, expected: int = 200, headers: dict[str, str] | None = None,
    ) -> tuple[int, dict[str, str], bytes]:
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        request_headers = {"Cookie": self.cookie} if self.cookie else {}
        payload = None
        if body is not None:
            payload = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
            content_type = (
                "application/octet-stream" if isinstance(body, bytes) else "application/json"
            )
            request_headers.update({"Content-Type": content_type, "Origin": self.origin,
                                    "X-AHA-CSRF": self.csrf})
        if headers:
            request_headers.update(headers)
        try:
            connection.request(method, path, body=payload, headers=request_headers)
            response = connection.getresponse()
            raw = response.read(8 * 1024 * 1024 + 1)
            require(response.status == expected, "Unexpected HTTP status during artifact check.")
            require(len(raw) <= 8 * 1024 * 1024, "Artifact response exceeded synthetic limits.")
            return response.status, {k.lower(): v for k, v in response.getheaders()}, raw
        finally:
            connection.close()

    def json(
        self, method: str, path: str, body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        value = json.loads(self.request(method, path, body)[2])
        if not isinstance(value, dict):
            raise VerificationError("Expected an object from artifact HTTP API.")
        return value

    def sync(self) -> dict[str, Any]:
        return self.wait_sync(self.json("POST", "/api/sync", {}))

    def wait_sync(self, job: dict[str, Any]) -> dict[str, Any]:
        job_id = job["id"]
        deadline = time.monotonic() + 30
        while job["status"] == "running":
            require(time.monotonic() < deadline,
                    "Synthetic sync did not reach its own terminal job.")
            time.sleep(0.05)
            job = self.json("GET", "/api/sync/" + job_id)
        return job

    def transfer(self, job: dict[str, Any]) -> dict[str, Any]:
        job_id = job["id"]
        deadline = time.monotonic() + 30
        while job["status"] == "running":
            require(time.monotonic() < deadline,
                    "Synthetic backup or restore did not reach its terminal job.")
            time.sleep(0.05)
            job = self.json("GET", "/api/backups/" + job_id)
            require(job.get("id") == job_id, "Backup or restore polling changed job identity.")
        require(job["status"] == "completed", "Synthetic backup or restore failed.")
        return job

    def upload_backup(self, raw: bytes) -> str:
        upload = self.json("POST", "/api/restore-uploads", {"size": len(raw)})
        chunk_size = upload.get("chunk_bytes")
        if (
            not isinstance(chunk_size, int) or isinstance(chunk_size, bool)
            or not 0 < chunk_size <= 4 * 1024 * 1024
        ):
            raise VerificationError("Backup upload did not advertise a bounded chunk size.")
        # Even a small synthetic bundle must exercise a nonzero upload offset.
        chunk_size = min(chunk_size, max(1, len(raw) // 2))
        for offset in range(0, len(raw), chunk_size):
            chunk = raw[offset:offset + chunk_size]
            response = self.request(
                "POST", "/api/restore-uploads/" + upload["id"] + "/chunks", chunk,
                headers={"X-AHA-Upload-Offset": str(offset)},
            )
            progress = json.loads(response[2])
            require(progress.get("id") == upload["id"]
                    and progress.get("received") == offset + len(chunk)
                    and progress.get("size") == len(raw),
                    "Backup upload did not preserve its exact chunk progress.")
        return str(upload["id"])


def wait_descriptor(path: Path, process: subprocess.Popen[bytes]) -> dict[str, Any]:
    deadline = time.monotonic() + 40
    while time.monotonic() < deadline:
        if path.is_file():
            value = json.loads(path.read_text("utf-8"))
            if not isinstance(value, dict):
                raise VerificationError("Launch descriptor is not an object.")
            return value
        require(process.poll() is None, "EXE exited before publishing an owned descriptor.")
        time.sleep(0.05)
    raise VerificationError("EXE did not become ready within the startup budget.")


def stop_process(process: subprocess.Popen[bytes], client: Client | None) -> None:
    if process.poll() is not None:
        return
    if client is not None:
        try:
            client.json("POST", "/api/shutdown", {})
            process.wait(timeout=20)
            return
        except (OSError, ValueError, http.client.HTTPException, subprocess.TimeoutExpired):
            pass
    subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"],
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10, check=False)
    process.wait(timeout=10)


def check_shutdown(client: Client, process: subprocess.Popen[bytes], descriptor: Path) -> None:
    client.json("POST", "/api/shutdown", {})
    require(process.wait(timeout=20) == 0, "EXE did not exit successfully.")
    require(not descriptor.exists(), "Owned runtime descriptor remained after shutdown.")
    connection = http.client.HTTPConnection("127.0.0.1", client.port, timeout=1)
    try:
        try:
            connection.connect()
        except OSError:
            return
        raise VerificationError("Owned service port remained open after shutdown.")
    finally:
        connection.close()


def check_material(raw: bytes, version: str, output: Path) -> str:
    """Check the retained package produced by the previous version on synthetic data."""
    with zipfile.ZipFile(io.BytesIO(raw)) as package:
        require(set(package.namelist()) == MEMBER_NAMES and len(package.namelist()) == 4,
                "Evidence package must contain exactly the four expected files.")
        require(sum(member.file_size for member in package.infolist()) < 4 * 1024 * 1024,
                "Evidence exceeded the synthetic size budget.")
        files = {name: package.read(name) for name in MEMBER_NAMES}
    manifest = json.loads(files["导出信息.json"])
    require(manifest["application"] == {"name": "aha", "version": version},
            "Evidence application version differs from the legacy fixture.")
    summary = manifest["summary"]
    require(summary["record_count"] == ROW_COUNT
            and Decimal(summary["total_cost_usd"]) == EXPECTED_COST
            and summary["total_tokens"] == EXPECTED_TOKENS
            and len(manifest["members"]) == ROW_COUNT,
            "Frozen evidence does not preserve the synthetic members or precise totals.")
    for name in MEMBER_NAMES - {"导出信息.json"}:
        require(manifest["files"][name]["sha256"] == hashlib.sha256(files[name]).hexdigest()
                and manifest["files"][name]["bytes"] == len(files[name]),
                "Evidence per-file SHA256 or byte count differs.")
    require(files["使用明细.csv"].startswith(b"\xef\xbb\xbf"), "CSV BOM is missing.")
    rows = list(csv.DictReader(io.StringIO(files["使用明细.csv"].decode("utf-8-sig"))))
    require(len(rows) == ROW_COUNT
            and sum((Decimal(row["total_cost_usd"]) for row in rows), Decimal()) == EXPECTED_COST
            and sum(int(row["total_tokens"]) for row in rows) == EXPECTED_TOKENS
            and all(row["model"] == EXPECTED_MODEL for row in rows),
            "CSV contents differ from the frozen synthetic totals.")
    require(str(EXPECTED_COST) in files["费用说明.html"].decode("utf-8"),
            "HTML report lost the precise synthetic reference cost.")
    output.mkdir()
    for name, contents in files.items():
        (output / name).write_bytes(contents)
    (output / "evidence.zip").write_bytes(raw)
    return hashlib.sha256(raw).hexdigest()


def check_analysis(client: Client, project_id: str = "all") -> None:
    selection = client.json("POST", "/api/analysis", {
        "start_date": "2026-10-26", "end_date": "2026-10-26", "project_id": project_id,
    })
    summary = selection["summary"]
    require(selection["usage_projection_schema_version"] == 23,
            "Codex sync changed the internal usage projection version.")
    require(summary["record_count"] == ROW_COUNT
            and summary["detail_count"] == ROW_COUNT
            and summary["total_tokens"] == EXPECTED_TOKENS
            and Decimal(summary["total_cost_usd"]) == EXPECTED_COST
            and selection["pending_count"] == 0,
            "Verified usage does not match the exact synthetic totals.")
    prefix = f"/api/analysis/{selection['analysis_id']}"
    trend = client.json("GET", prefix + "/trend")
    require(len(trend["points"]) == 1
            and Decimal(trend["points"][0]["total_cost_usd"]) == EXPECTED_COST,
            "Trend does not agree with the verified usage total.")
    for kind in ("daily", "models"):
        rows = client.json("GET", prefix + f"/details?kind={kind}")["rows"]
        require(len(rows) == 1
                and rows[0]["record_count"] == ROW_COUNT
                and rows[0]["total_tokens"] == EXPECTED_TOKENS
                and Decimal(rows[0]["total_cost_usd"]) == EXPECTED_COST,
                "Grouped usage does not agree with the verified usage total.")
    rows = client.json("GET", prefix + "/details")["rows"]
    require(len(rows) == ROW_COUNT
            and len({row["record_key"] for row in rows}) == ROW_COUNT
            and all(row["model"] == EXPECTED_MODEL and row["usage_state"] == "available"
                    and row.get("pricing_basis") for row in rows),
            "Verified detail lost a synthetic record or its pricing basis.")


def check_retired_routes(client: Client) -> None:
    batch = "/api/batches/synthetic"
    client.request("GET", "/api/batches", expected=404)
    client.request("GET", batch, expected=404)
    for method in ("GET", "HEAD"):
        client.request(method, batch + "/revisions/1/download", expected=404)
    for route in ("/api/batches", "/api/batches/preview", batch + "/analysis",
                  batch + "/revisions", batch + "/revisions/1/status",
                  batch + "/withdraw", batch + "/void"):
        client.request("POST", route, {}, expected=404)


def ledger_basis(data_dir: Path) -> dict[str, Any]:
    """Compare synthetic facts, project links and historical data independently of HTTP."""
    path = (data_dir / "aha.sqlite3").resolve()
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=2)) as connection:
        connection.execute("PRAGMA query_only=ON")
        connection.execute("PRAGMA trusted_schema=OFF")
        connection.execute("BEGIN")
        try:
            archive = {
                table: connection.execute(f"SELECT * FROM {table} ORDER BY rowid").fetchall()
                for table in ("batches", "revisions", "revision_members", "usage_claims",
                              "batch_events", "idempotency", "billing_sequence")
            }
            facts = connection.execute(
                "SELECT record_key,version_id,content_hash,project_id,suppressed,"
                "availability_state FROM usage_records ORDER BY record_key"
            ).fetchall()
            projects = connection.execute("SELECT * FROM projects ORDER BY id").fetchall()
            links = connection.execute(
                "SELECT * FROM record_project_links ORDER BY record_key"
            ).fetchall()
            packages = dict(connection.execute("SELECT zip_path,zip_hash FROM revisions"))
            for name, expected in packages.items():
                package = (data_dir / name).resolve()
                require(package.parent == (data_dir / "packages").resolve()
                        and digest(package) == expected,
                        "Original package differs from its archived SHA256.")
            return {"schema": connection.execute("PRAGMA user_version").fetchone()[0],
                    "facts": facts, "projects": projects, "links": links,
                    "archive": archive, "packages": packages}
        finally:
            connection.rollback()


def restored_executable(
    executable: Path, data_dir: Path, profile: Path, env: dict[str, str],
    *, expected_basis: dict[str, Any], with_tray: bool,
) -> None:
    """A restored EXE must keep history usable while requiring a fresh source binding."""
    command = [str(executable), "--data-dir", str(data_dir), "--no-browser"]
    if not with_tray:
        command.append("--no-tray")
    descriptor = data_dir / "runtime.json"
    process = subprocess.Popen(command, cwd=profile, env=env,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    client = None
    try:
        client = Client(wait_descriptor(descriptor, process))
        status = client.json("GET", "/api/status")
        require(not any(source["configured"] for source in status["sources"]),
                "Restored ledger reused the original machine's bindings.")
        check_analysis(client)
        for project in expected_basis["projects"]:
            check_analysis(client, project[0])
        check_retired_routes(client)
        blocked = json.loads(client.request(
            "POST", "/api/sync", {"trigger": "startup"}, expected=409,
        )[2])
        require(blocked.get("code") == "source_binding_required",
                "Restored ledger accepted startup sync without a new source confirmation.")
        require(ledger_basis(data_dir) == expected_basis,
                "Blocked restored sync changed published facts or archived data.")
        confirmed = client.json("POST", "/api/codex-sources", {
            "kind": "windows", "root": str(profile / ".codex"),
        })
        require(confirmed["sources"][0]["configured"],
                "Restored ledger did not accept the explicit source confirmation.")
        for _ in range(2):
            job = client.sync()
            require(job["status"] == "completed"
                    and job["result"]["new_count"] == 0
                    and job["result"]["revised_count"] == 0,
                    "Restored Codex sync duplicated or revised known usage.")
        require(ledger_basis(data_dir) == expected_basis,
                "Restored source binding or repeat sync changed the ledger basis.")
        check_shutdown(client, process, descriptor)
    finally:
        stop_process(process, client)


def restore_archive(client: Client, raw: bytes, target: Path) -> None:
    uploaded = client.upload_backup(raw)
    recovered = client.transfer(client.json(
        "POST", "/api/restore-uploads/" + uploaded + "/restore",
        {"destination": str(target.resolve())},
    ))
    result = recovered["result"]
    require(Path(result["destination"]) == target.resolve()
            and result["archive_sha256"] == hashlib.sha256(raw).hexdigest()
            and (target / "restore-info.json").is_file(),
            "Complete backup did not restore into the requested independent directory.")


def check_backup_roundtrip(
    client: Client, executable: Path, data_root: Path, profile: Path, env: dict[str, str],
    *, with_tray: bool,
) -> dict[str, Any]:
    from aha.migrations import SCHEMA_VERSION

    original_dir, recovered_dir = data_root / "store", data_root / "restored-store"
    before = ledger_basis(original_dir)
    require(len(before["facts"]) == ROW_COUNT and not before["packages"],
            "A fresh ledger was not limited to the expected verified activity.")
    job = client.transfer(client.json("POST", "/api/backups", {}))
    result = job["result"]
    require(result["store_schema_version"] == SCHEMA_VERSION
            and result["counts"]["usage_records"] == ROW_COUNT,
            "Complete backup did not include the current synthetic facts.")
    _, headers, raw = client.request("GET", "/api/backups/" + job["id"] + "/download")
    backup_sha = hashlib.sha256(raw).hexdigest()
    require(backup_sha == result["sha256"] and len(raw) == result["size"]
            and ".aha-backup" in headers.get("content-disposition", ""),
            "Complete backup download differs from its verified descriptor.")
    (data_root / "complete.aha-backup").write_bytes(raw)
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        names = set(archive.namelist())
        require("aha.sqlite3" in names and "manifest.json" in names
                and "runtime.json" not in names and ".instance.lock" not in names
                and not any(name.startswith("temporary/") for name in names),
                "Complete backup omitted the database or included private runtime files.")
    restore_archive(client, raw, recovered_dir)
    require(ledger_basis(recovered_dir) == before and ledger_basis(original_dir) == before,
            "Backup roundtrip changed facts, project links or the original ledger.")
    restored_executable(
        executable, recovered_dir, profile, env, expected_basis=before, with_tray=with_tray,
    )
    require(ledger_basis(original_dir) == before,
            "Running the restored EXE changed the original ledger.")
    return {"sha256": backup_sha, "size": len(raw), "restored_source_rebound": True,
            "facts": ROW_COUNT}


def check_legacy_backup(
    client: Client, backup: Path, executable: Path, data_root: Path, profile: Path,
    env: dict[str, str], *, with_tray: bool,
) -> dict[str, Any]:
    from aha.migrations import SCHEMA_VERSION

    limit = 8 * 1024 * 1024
    require(0 < backup.stat().st_size <= limit, "Expected the small synthetic legacy backup.")
    raw = backup.read_bytes()
    reference = data_root / "legacy-reference"
    (reference / "packages").mkdir(parents=True)
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        require(sum(item.file_size for item in archive.infolist()) <= limit,
                "Synthetic legacy backup exceeded the expansion budget.")
        manifest = json.loads(archive.read("manifest.json"))
        require(manifest["store_schema_version"] == 7,
                "Expected the legacy backup produced before reimbursement retirement.")
        (reference / "aha.sqlite3").write_bytes(archive.read("aha.sqlite3"))
        for name in archive.namelist():
            if name.startswith("packages/"):
                member = reference / name
                require(member.resolve().parent == (reference / "packages").resolve()
                        and member.suffix == ".zip" and not member.exists(),
                        "Synthetic legacy archive has an invalid package path.")
                member.write_bytes(archive.read(name))
    before = ledger_basis(reference)
    require(before["schema"] == 7 and len(before["facts"]) == ROW_COUNT
            and all(row[-1] == "claimed" for row in before["facts"])
            and len(before["packages"]) == 3,
            "Synthetic legacy ledger lacks the expected occupied records or history.")
    for index, name in enumerate(sorted(before["packages"]), start=1):
        check_material((reference / name).read_bytes(), manifest["application_version"],
                       data_root / f"legacy-material-{index}")
    recovered = data_root / "restored-legacy"
    restore_archive(client, raw, recovered)
    upgraded = {**before, "schema": SCHEMA_VERSION,
                "facts": [(*row[:-1], "available") for row in before["facts"]]}
    require(ledger_basis(recovered) == upgraded,
            "Legacy backup altered historical records, original packages or project links.")
    restored_executable(
        executable, recovered, profile, env, expected_basis=upgraded, with_tray=with_tray,
    )
    require(digest(backup) == hashlib.sha256(raw).hexdigest(),
            "Restoring changed the original legacy archive.")
    return {"sha256": hashlib.sha256(raw).hexdigest(), "from_schema": before["schema"],
            "to_schema": SCHEMA_VERSION, "original_package_sha256": sorted(
                before["packages"].values()), "previously_claimed_facts": ROW_COUNT}


def verify(
    executable: Path, source_root: Path, data_root: Path, *, with_tray: bool = False,
    legacy_backup: Path | None = None,
) -> dict[str, Any]:
    require(sys.platform == "win32", "Run artifact verification with native Windows Python.")
    version = read_source_version(source_root)
    resource = pe_version(executable)
    expected_parts = [int(part) for part in version.split(".")] + [0]
    require(all(resource[key + "_version"] == version
                and resource[key + "_version_parts"] == expected_parts
                for key in ("file", "product")),
            "EXE Windows version does not match the source product version.")
    env, profile = isolated_environment(data_root)
    sys.path.insert(0, str(source_root / "src"))
    fixtures = runpy.run_path(str(source_root / "tests" / "native_usage_fixtures.py"))
    source = profile / ".codex"
    rollout = fixtures["write_rollout"](source, ROW_COUNT - 1)
    data_dir = data_root / "store"
    descriptor = data_dir / "runtime.json"
    command = [str(executable), "--data-dir", str(data_dir), "--no-browser"]
    if not with_tray:
        command.append("--no-tray")
    project_id = ""
    full_backup: dict[str, Any] = {}
    legacy_restore: dict[str, Any] = {}
    for iteration in range(2):
        process = subprocess.Popen(command, cwd=profile, env=env,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        client = None
        try:
            launch = wait_descriptor(descriptor, process)
            client = Client(launch)
            require(client.json("GET", "/api/status")["version"] == version,
                    "Runtime version does not match the source.")
            if iteration == 0:
                for name in (
                    "index.html", "app.js", "form-controls.js", "time-range-picker.js",
                    "quota-cycles.js", "style.css", "mark.svg",
                ):
                    route = "/" if name == "index.html" else "/" + name
                    require(client.request("GET", route)[2]
                            == (source_root / "src" / "aha" / "web" / name).read_bytes(),
                            "Packaged HTTP resource differs from the source.")
                require(b"CPython" in client.request("GET", "/licenses")[2],
                        "Packaged runtime license notices are missing.")
                sources = client.json("GET", "/api/status")["sources"]
                require(not any(source["configured"] for source in sources),
                        "A fresh ledger synchronized before confirming a source.")
                client.json("POST", "/api/codex-sources", {
                    "kind": "windows", "root": str(source),
                })
                first = client.sync()
                require(first["status"] == "completed"
                        and first["result"]["new_count"] == ROW_COUNT - 1,
                        "Synthetic Codex first sync failed.")
                fixtures["write_rollout"](source, ROW_COUNT, first_index=ROW_COUNT - 1)
                startup = client.wait_sync(client.json("POST", "/api/sync", {"trigger": "startup"}))
                startup_job_id = startup["id"]
                require(startup["status"] == "completed" and startup["result"]["new_count"] == 1,
                        "A complete line appended to the rollout was not read incrementally.")
                from zstandard import ZstdCompressor

                archive = source / "archived_sessions" / (rollout.name + ".zst")
                archive.parent.mkdir()
                archive.write_bytes(ZstdCompressor().compress(rollout.read_bytes()))
                rollout.unlink()
                for _ in range(2):
                    job = client.sync()
                    require(job["status"] == "completed"
                            and job["result"]["new_count"] == 0
                            and job["result"]["revised_count"] == 0,
                            "Compressed archive replay changed known usage.")
                before = client.json("GET", "/api/ledger")
                unavailable = source.with_name("temporarily-unavailable")
                source.rename(unavailable)
                try:
                    failed = client.sync()
                    require(failed["status"] == "failed"
                            and failed["sources"][0]["status"] == "unavailable",
                            "Unavailable Codex root did not report an independent source error.")
                    after = client.json("GET", "/api/ledger")
                    require(after["counts"] == before["counts"]
                            and after["last_successful_sync_at"]
                            == before["last_successful_sync_at"],
                            "Unavailable source changed history or the last success time.")
                finally:
                    unavailable.rename(source)
                recovered = client.sync()
                require(recovered["status"] == "completed"
                        and recovered["result"]["new_count"] == 0,
                        "Recovered Codex source duplicated known usage.")
                for endpoint in ("/api/source/sql", "/api/source/sqlite", "/api/source/binding"):
                    client.request("POST", endpoint, {}, expected=404)
                check_analysis(client)
                check_retired_routes(client)
                project = client.json("POST", "/api/projects", {"name": "合成项目"})["project"]
                project_id = project["id"]
                client.json("POST", "/api/assignments", {
                    "session_ids": [fixtures["SESSION"]], "project_id": project_id,
                })
                check_analysis(client, project_id)
                full_backup = check_backup_roundtrip(
                    client, executable, data_root, profile, env, with_tray=with_tray,
                )
                if legacy_backup is not None:
                    legacy_restore = check_legacy_backup(
                        client, legacy_backup, executable, data_root, profile, env,
                        with_tray=with_tray,
                    )
                reopened = subprocess.run(command, cwd=profile, env=env,
                                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                          timeout=30, check=False)
                require(reopened.returncode == 0
                        and json.loads(descriptor.read_text("utf-8")) == launch,
                        "Reopening did not reuse the same owned instance.")
                require(client.json("POST", "/api/sync", {"trigger": "startup"})["id"]
                        == startup_job_id,
                        "Reopening did not preserve the startup job.")
            else:
                deadline = time.monotonic() + 10
                status = client.json("GET", "/api/status")
                while not status["startup_sync"] and time.monotonic() < deadline:
                    time.sleep(0.05)
                    status = client.json("GET", "/api/status")
                require(status["startup_sync"] is not None,
                        "A configured source did not start a job on launch.")
                job = client.wait_sync(status["startup_sync"])
                require(job["status"] == "completed"
                        and job["result"]["new_count"] == 0
                        and job["result"]["revised_count"] == 0,
                        "Automatic Codex sync after restart changed known usage.")
                check_analysis(client, project_id)
                check_retired_routes(client)
            check_shutdown(client, process, descriptor)
        finally:
            stop_process(process, client)
    return {
        "schema_version": 1, "verified": True, "version": version,
        "executable_sha256": digest(executable), "pe_version": resource,
        "complete_backup": full_backup,
        "legacy_backup": legacy_restore or None,
        "verified_at": datetime.now(BEIJING).isoformat(timespec="seconds"),
        "scopes": ["native-exe", "pe-version", "http-authentication", "resource-bytes",
                   "codex-windows-incremental", "codex-archive-idempotence",
                   "unavailable-source-history-preserved", "legacy-endpoints-retired",
                   "codex-configured-startup", "usage-projection-23",
                   "full-backup-download", "chunked-backup-upload", "new-directory-restore",
                   "restored-source-rebinding", "restored-repeat-sync-idempotence",
                   "verified-usage-and-project", "reimbursement-routes-retired",
                   "same-directory-reopen", "persistent-restart", "shutdown-cleanup",
                   *(["legacy-backup-original-packages"] if legacy_restore else [])],
        "tray_enabled": with_tray, "tray_physical_checked": False,
        "browser_driven": False, "office_checked": False, "manual_checks": [],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Verify a built Windows aha EXE in isolation")
    parser.add_argument("--exe", required=True, type=Path)
    parser.add_argument("--source-root", required=True, type=Path)
    parser.add_argument("--data-root", required=True, type=Path)
    parser.add_argument("--report", required=True, type=Path)
    parser.add_argument("--with-tray", action="store_true")
    parser.add_argument("--legacy-backup", type=Path, help="Synthetic schema 7 fixture")
    args = parser.parse_args()
    try:
        result = verify(args.exe.resolve(strict=True), args.source_root.resolve(strict=True),
                        args.data_root.resolve(), with_tray=args.with_tray,
                        legacy_backup=args.legacy_backup)
    except Exception as error:
        result = {"schema_version": 1, "verified": False, "error_code": type(error).__name__,
                  "message": str(error) if isinstance(error, VerificationError)
                  else "Artifact verification could not complete; inspect the owned fixture."}
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", "utf-8")
        parser.exit(1, f"Artifact verification failed ({type(error).__name__}).\n")
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", "utf-8")
    print("AHA_ARTIFACT_VERIFIED=true", flush=True)


if __name__ == "__main__":
    main()
