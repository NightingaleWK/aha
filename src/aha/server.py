"""Local HTTP boundary. All usage arithmetic stays in the analysis layer."""

from __future__ import annotations

import copy
import json
import os
import re
import secrets
import shlex
import subprocess
import sys
import tempfile
import threading
from collections import OrderedDict
from collections.abc import Callable
from contextlib import suppress
from datetime import datetime, timedelta, timezone
from http import HTTPStatus
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, unquote, urlsplit

from . import __version__, backup, codex_sessions, quota_scope, source_bindings, time_ranges
from .domain import AppError, content_hash, parse_date
from .instance import PROTOCOL_VERSION, profile_id
from .storage import Store

JSON_LIMIT = 2 * 1024 * 1024
BEIJING = timezone(timedelta(hours=8))
SAFE_ID = r"([A-Za-z0-9_-]{1,128})"
WEB_DIR = Path(__file__).with_name("web")
BACKUP_CHUNK_BYTES = 4 * 1024 * 1024
MAX_TRANSFER_JOBS = 8
MAX_RESTORE_UPLOADS = 4
ASSETS = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/form-controls.js": ("form-controls.js", "text/javascript; charset=utf-8"),
    "/time-range-picker.js": ("time-range-picker.js", "text/javascript; charset=utf-8"),
    "/quota-cycles.js": ("quota-cycles.js", "text/javascript; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
    "/mark.svg": ("mark.svg", "image/svg+xml"),
}


def _equal(value: str, expected: str) -> bool:
    return secrets.compare_digest(value.encode("utf-8"), expected.encode("utf-8"))


def _string(body: dict[str, Any], key: str, default: str = "", limit: int = 4096) -> str:
    value = body.get(key, default)
    if not isinstance(value, str) or len(value) > limit or "\x00" in value:
        raise AppError("invalid_field", "表单内容不完整或格式不正确，请检查后重试。")
    return value.strip()


def _strings(body: dict[str, Any], key: str, maximum: int = 1000) -> list[str]:
    value = body.get(key, [])
    if not isinstance(value, list) or len(value) > maximum:
        raise AppError("invalid_field", "所选内容格式不正确，请重新选择。")
    if any(not isinstance(item, str) or len(item) > 4096 or "\x00" in item for item in value):
        raise AppError("invalid_field", "所选内容包含无效项，请重新选择。")
    return [item.strip() for item in value if item.strip()]


def _project_id(body: dict[str, Any]) -> str | None:
    value = body.get("project_id")
    if value is None:
        return None
    if not isinstance(value, str) or not re.fullmatch(SAFE_ID, value):
        raise AppError("invalid_project", "请选择有效项目。")
    return value


def _version(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise AppError("invalid_version", "版本号不正确。")
    return value


def _generation(body: dict[str, Any]) -> int:
    value = body.get("expected_generation")
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise AppError("invalid_generation", "记录信息不完整，请刷新后重试。")
    return value


def _retry_key(body: dict[str, Any]) -> str:
    key = _string(body, "idempotency_key", limit=128)
    if len(key) < 16:
        raise AppError("idempotency_required", "操作信息不完整，请刷新后重试。")
    return key


def _quota_parameters(
    query: dict[str, list[str]], allowed: set[str]
) -> dict[str, str]:
    if set(query) - allowed or any(
        len(values) != 1 or len(values[0]) > 4096 or "\x00" in values[0]
        for values in query.values()
    ):
        raise AppError("invalid_quota_filter", "周期筛选格式不正确，请重新选择。")
    return {key: values[0] for key, values in query.items()}


def _quota_page_size(fields: dict[str, str]) -> int:
    try:
        size = int(fields.get("size", "50"))
    except ValueError:
        raise AppError("invalid_page", "分页参数不正确。") from None
    if not 1 <= size <= 100:
        raise AppError("invalid_page", "每页可查看 1 至 100 条记录。")
    return size


def _quota_since_day(since_at: int) -> str | None:
    return time_ranges.at_epoch(since_at).date().isoformat() if since_at else None


CODEX_SOURCE_KINDS = ("windows", "wsl")
SOURCE_SUCCESS = {"completed", "no_change"}
SOURCE_COUNT_FIELDS = ("new_count", "revised_count", "unchanged_count", "pending_count")


def _source_outcome(result: dict[str, Any]) -> dict[str, Any]:
    run_state = result["state"]
    fields = {
        key: result[key] for key in (*SOURCE_COUNT_FIELDS, "files", "issues", "coverage")
        if key in result
    }
    if type(result.get("data_revision")) is int:
        fields["data_revision"] = result["data_revision"]
    for field, source_field in (("coverage_from", "first_at"), ("coverage_through", "last_at")):
        stamp = result.get(source_field)
        if type(stamp) is int:
            fields[field] = datetime.fromtimestamp(stamp, BEIJING).isoformat(timespec="seconds")
    if run_state in {"failed", "cancelled"}:
        code = result.get("error_code")
        if code in {"source_unavailable", "wsl_unavailable"}:
            status = "unavailable"
        elif code == "sync_cancelled" or run_state == "cancelled":
            status = "cancelled"
        else:
            status = "failed"
        return {
            "status": status, "code": code, "message": result.get("error_message"),
            "result": fields,
        }
    if run_state == "running":
        return {"status": "running"}
    if run_state == "needs_review" or fields.get("coverage") == "partial":
        return {"status": "partial", "result": fields}
    status = "completed" if any(fields.get(key) for key in SOURCE_COUNT_FIELDS[:2]) else "no_change"
    return {
        "status": status, "result": fields, "last_success_at": result.get("completed_at"),
        "last_success_range": {
            key: fields[key] for key in ("coverage_from", "coverage_through") if key in fields
        },
    }


class Application:
    """Own per-launch previews and finite sync jobs; Store owns durable state."""

    def __init__(self, data_dir: Path) -> None:
        self.store = Store(data_dir)
        self.lock = threading.RLock()
        self.bootstrap_token = secrets.token_urlsafe(32)
        self.session_token = secrets.token_urlsafe(32)
        self.csrf_token = secrets.token_urlsafe(32)
        self.launch_id = secrets.token_hex(16)
        self.analyses: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self.jobs: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self.workers: dict[str, threading.Thread] = {}
        self.cancel = threading.Event()
        self.sync_cancels: dict[str, threading.Event] = {}
        self.startup_job: str | None = None
        self.closed = False
        self.transfer_jobs: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self.restore_uploads: dict[str, dict[str, Any]] = {}
        self.transfer_cancels: dict[str, threading.Event] = {}
        self.transfer_directory: tempfile.TemporaryDirectory[str] | None = None

    def close(self) -> None:
        self.begin_shutdown()
        with self.lock:
            workers = list(self.workers.values())
        for worker in workers:
            worker.join()
        with self.lock:
            self.analyses.clear()
        self.store.close()
        if self.transfer_directory is not None:
            self.transfer_directory.cleanup()

    def begin_shutdown(self) -> None:
        self.cancel.set()
        with self.lock:
            self.closed = True
            for signal in self.sync_cancels.values():
                signal.set()
            self.cancel_transfers()

    def cancel_transfers(self) -> None:
        with self.lock:
            for signal in self.transfer_cancels.values():
                signal.set()

    def _transfer_root(self) -> Path:
        if self.transfer_directory is None:
            self.transfer_directory = tempfile.TemporaryDirectory(prefix="aha-backups-")
        return Path(self.transfer_directory.name)

    def _transfer_job(self, job_id: str) -> dict[str, Any]:
        with self.lock:
            job = self.transfer_jobs.get(job_id)
            if job is None:
                raise AppError("backup_not_found", "未找到此次备份或还原，请重新操作。", 404)
            public = {key: value for key, value in job.items() if not key.startswith("_")}
            return copy.deepcopy(public)

    def _new_transfer(
        self, kind: str, archive: Path, destination: Path | None = None
    ) -> dict[str, Any]:
        with self.lock:
            if self.closed:
                raise AppError("application_closed", "程序正在退出，请重新启动。", 409)
            if any(job["status"] == "running" for job in self.transfer_jobs.values()):
                raise AppError("backup_in_progress", "已有备份或还原正在进行，请等待或取消。", 409)
            while len(self.transfer_jobs) >= MAX_TRANSFER_JOBS:
                _, old = self.transfer_jobs.popitem(last=False)
                with suppress(OSError):
                    Path(old["_archive"]).unlink(missing_ok=True)
            job_id = secrets.token_hex(16)
            signal = threading.Event()
            self.transfer_jobs[job_id] = {
                "id": job_id, "kind": kind, "status": "running",
                "started_at": datetime.now(BEIJING).isoformat(),
                "_archive": str(archive),
            }
            self.transfer_cancels[job_id] = signal
            worker = threading.Thread(
                target=self._transfer_worker, args=(job_id, kind, archive, destination, signal),
                name="aha-backup-transfer", daemon=True,
            )
            self.workers[job_id] = worker
            worker.start()
            return self._transfer_job(job_id)

    def _transfer_worker(
        self, job_id: str, kind: str, archive: Path, destination: Path | None,
        signal: threading.Event,
    ) -> None:
        try:
            if kind == "backup":
                result = self.store.create_backup(archive, cancel=signal)
                public = {key: value for key, value in result.items() if key != "archive_path"}
            else:
                if destination is None:
                    raise AppError("invalid_restore_directory", "请选择新的还原目录。")
                result = self.store.restore_backup(archive, destination, cancel=signal)
                command = self._restored_command(destination)
                public = {**result, "open_command": (
                    subprocess.list2cmdline(command) if sys.platform == "win32"
                    else shlex.join(command)
                )}
            with self.lock:
                self.transfer_jobs[job_id].update(
                    status="completed", result=public, finished_at=datetime.now(BEIJING).isoformat()
                )
        except AppError as error:
            with self.lock:
                self.transfer_jobs[job_id].update(
                    status="cancelled" if signal.is_set() else "failed",
                    code=error.code, message=error.message,
                    finished_at=datetime.now(BEIJING).isoformat(),
                )
        except Exception:
            with self.lock:
                self.transfer_jobs[job_id].update(
                    status="failed", code="backup_failed",
                    message="备份或还原未完成，当前台账未被替换，请检查空间后重试。",
                    finished_at=datetime.now(BEIJING).isoformat(),
                )
        finally:
            if kind == "restore":
                with suppress(OSError):
                    archive.unlink(missing_ok=True)
            with self.lock:
                self.workers.pop(job_id, None)
                self.transfer_cancels.pop(job_id, None)

    def _create_backup(self) -> dict[str, Any]:
        with self.lock:
            if self.closed:
                raise AppError("application_closed", "程序正在退出，请重新启动。", 409)
            archive = self._transfer_root() / (secrets.token_hex(16) + ".aha-backup")
            return self._new_transfer("backup", archive)

    def _create_upload(self, body: dict[str, Any]) -> dict[str, Any]:
        size = body.get("size")
        if (
            isinstance(size, bool) or not isinstance(size, int)
            or not 0 < size <= backup.MAX_ARCHIVE_BYTES
        ):
            raise AppError("invalid_backup_size", "完整备份包大小无效或超过 4 GiB。", 413)
        with self.lock:
            if self.closed:
                raise AppError("application_closed", "程序正在退出，请重新启动。", 409)
            if len(self.restore_uploads) >= MAX_RESTORE_UPLOADS:
                raise AppError(
                    "upload_in_progress", "待还原文件过多，请先完成或取消已有上传。", 409
                )
            upload_id = secrets.token_hex(16)
            path = self._transfer_root() / (upload_id + ".upload")
            path.touch(exist_ok=False)
            self.restore_uploads[upload_id] = {"path": path, "size": size, "received": 0}
            return {"id": upload_id, "size": size, "received": 0, "chunk_bytes": BACKUP_CHUNK_BYTES}

    def append_upload(self, upload_id: str, offset: int, chunk: bytes) -> dict[str, Any]:
        with self.lock:
            upload = self.restore_uploads.get(upload_id)
            if upload is None:
                raise AppError("upload_not_found", "上传已取消或过期，请重新选择备份。", 404)
            if offset != upload["received"]:
                raise AppError("upload_offset_conflict", "上传进度已变化，请重新选择备份。", 409)
            if not chunk or len(chunk) > BACKUP_CHUNK_BYTES or offset + len(chunk) > upload["size"]:
                raise AppError("invalid_backup_chunk", "备份上传分块大小不正确。", 413)
            try:
                with upload["path"].open("ab") as stream:
                    if stream.write(chunk) != len(chunk):
                        raise OSError("short write")
            except OSError as exc:
                with suppress(OSError):
                    upload["path"].unlink(missing_ok=True)
                del self.restore_uploads[upload_id]
                raise AppError(
                    "backup_upload_failed", "无法保存备份上传，请检查空间后重试。", 500
                ) from exc
            upload["received"] += len(chunk)
            return {"id": upload_id, "received": upload["received"], "size": upload["size"]}

    def _restore_upload(self, upload_id: str, body: dict[str, Any]) -> dict[str, Any]:
        raw = _string(body, "destination", limit=4096)
        destination = Path(raw) if raw else self.store.data_dir.resolve().parent / (
            "aha-restored-" + datetime.now(BEIJING).strftime("%Y%m%d-%H%M%S-") + upload_id[:8]
        )
        destination = destination.resolve()
        current = self.store.data_dir.resolve()
        if (
            raw and not Path(raw).is_absolute()
            or destination == current or current in destination.parents
        ):
            raise AppError("invalid_restore_directory", "请使用当前资料目录以外的新绝对目录。")
        if destination.exists():
            raise AppError(
                "restore_destination_exists", "还原目录已存在，请选择一个全新的目录。", 409
            )
        with self.lock:
            upload = self.restore_uploads.get(upload_id)
            if upload is None:
                raise AppError("upload_not_found", "上传已取消或过期，请重新选择备份。", 404)
            if upload["received"] != upload["size"]:
                raise AppError("incomplete_backup_upload", "备份尚未上传完整，请重新上传。", 409)
            job = self._new_transfer("restore", upload["path"], destination)
            self.transfer_jobs[job["id"]]["_upload_id"] = upload_id
            del self.restore_uploads[upload_id]
            return job

    def _cancel_upload(self, upload_id: str) -> dict[str, Any]:
        with self.lock:
            upload = self.restore_uploads.pop(upload_id, None)
            if upload is not None:
                with suppress(OSError):
                    upload["path"].unlink(missing_ok=True)
            for job_id, job in self.transfer_jobs.items():
                if job.get("_upload_id") == upload_id:
                    return self._cancel_transfer(job_id)
        return {"id": upload_id, "status": "cancelled"}

    def _cancel_transfer(self, job_id: str) -> dict[str, Any]:
        with self.lock:
            if signal := self.transfer_cancels.get(job_id):
                signal.set()
            return self._transfer_job(job_id)

    def backup_download(self, job_id: str) -> tuple[Path, str]:
        with self.lock:
            job = self.transfer_jobs.get(job_id)
            if job is None or job["kind"] != "backup" or job["status"] != "completed":
                raise AppError("backup_not_ready", "完整备份尚未生成，请等待完成后下载。", 409)
            path = Path(job["_archive"])
            if not path.is_file():
                raise AppError("backup_not_found", "此备份已清理，请重新生成。", 404)
            stamp = job["started_at"][:19].replace(":", "").replace("-", "").replace("T", "-")
            return path, f"aha完整备份-{stamp}.aha-backup"

    @staticmethod
    def _restored_command(destination: Path) -> list[str]:
        command = [sys.executable]
        if not getattr(sys, "frozen", False):
            command += ["-m", "aha"]
        command += ["--data-dir", str(destination)]
        return command

    def _open_restored(self, job_id: str) -> dict[str, Any]:
        job = self._transfer_job(job_id)
        if job["kind"] != "restore" or job["status"] != "completed":
            raise AppError("restore_not_ready", "还原尚未完成，请等待后再打开。", 409)
        destination = Path(job["result"]["destination"])
        if not (destination / "aha.sqlite3").is_file():
            raise AppError("restore_not_found", "还原资料已移动，请从实际位置打开。", 404)
        command = self._restored_command(destination)
        try:
            subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, close_fds=True)
        except OSError as exc:
            raise AppError(
                "restore_open_failed", "无法打开还原台账，请保留该目录后重新启动。", 500
            ) from exc
        return {"message": "已启动还原台账，请在新打开的页面确认本机来源。"}

    def invalidate(self) -> None:
        with self.lock:
            self.analyses.clear()

    def status(self) -> dict[str, Any]:
        with self.lock:
            latest_job = max(self.jobs.values(), key=lambda job: job["started_at"], default=None)
            current_sync = copy.deepcopy(latest_job)
            sources = self._source_status(job=latest_job)
            latest_transfer = next(reversed(self.transfer_jobs), None)
            current_transfer = self._transfer_job(latest_transfer) if latest_transfer else None
            current_uploads = [
                {"id": key, "size": value["size"], "received": value["received"]}
                for key, value in self.restore_uploads.items()
            ]
        captured = time_ranges.current_time()
        return {
            "version": __version__,
            "today": captured.date().isoformat(),
            "now": captured.isoformat(timespec="seconds"),
            "timezone": "Asia/Shanghai",
            "csrf_token": self.csrf_token,
            "launch_id": self.launch_id,
            "sources": sources,
            "data_directory": str(self.store.data_dir.resolve()),
            "backup_limits": {
                "archive_bytes": backup.MAX_ARCHIVE_BYTES,
                "chunk_bytes": BACKUP_CHUNK_BYTES,
            },
            "ledger": self.store.ledger_status(),
            "startup_sync": self._job(self.startup_job) if self.startup_job else None,
            "sync": current_sync,
            "backup": current_transfer,
            "restore_uploads": current_uploads,
        }

    def _job(self, job_id: str | None) -> dict[str, Any]:
        with self.lock:
            if job_id is None or job_id not in self.jobs:
                raise AppError("sync_not_found", "未找到这次同步，请重新打开同步状态。", 404)
            return copy.deepcopy(self.jobs[job_id])

    def _source_status(
        self,
        bindings: dict[str, source_bindings.CodexBinding] | None = None,
        *,
        job: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        sources = []
        binding_error = None
        if bindings is None:
            try:
                bindings = source_bindings.configured_codex_sources(self.store)
            except AppError as error:
                bindings = {}
                binding_error = error.message
        job_sources = {source["kind"]: source for source in job["sources"]} if job else {}
        with self.store.read_connection() as connection:
            for kind in CODEX_SOURCE_KINDS:
                binding = bindings.get(kind)
                entry: dict[str, Any] = {
                    "kind": kind,
                    "root": binding.source.root if binding else "",
                    "distribution": binding.source.distribution if binding else None,
                    "since": binding.since if binding else None,
                    "configured": binding is not None,
                    "status": "ready" if binding else "unconfigured",
                    "last_success_at": None,
                }
                if binding:
                    attempt = connection.execute(
                        "SELECT state,completed_at,result_json,error_code,error_message,"
                        "data_revision FROM sync_runs WHERE source_id=? "
                        "ORDER BY rowid DESC LIMIT 1",
                        (binding.source_id,),
                    ).fetchone()
                    if attempt:
                        entry.update(_source_outcome({
                            **self.store._decode(attempt["result_json"]), **dict(attempt),
                        }))
                        if entry["status"] not in SOURCE_SUCCESS:
                            success = connection.execute(
                                "SELECT completed_at,result_json FROM sync_runs WHERE source_id=? "
                                "AND state='completed' ORDER BY rowid DESC LIMIT 1",
                                (binding.source_id,),
                            ).fetchone()
                            if success:
                                last = _source_outcome({
                                    **self.store._decode(success["result_json"]),
                                    "state": "completed", "completed_at": success["completed_at"],
                                })
                                entry["last_success_at"] = last["last_success_at"]
                                entry["last_success_range"] = last["last_success_range"]
                    current = job_sources.get(kind)
                    if current and current["configured"] and all(
                        entry[key] == current[key] for key in ("root", "distribution", "since")
                    ):
                        entry.update(copy.deepcopy(current))
                elif binding_error:
                    entry.update(status="unavailable", message=binding_error)
                sources.append(entry)
        return sources

    def _configure_source(self, body: dict[str, Any]) -> dict[str, Any]:
        if set(body) - {"kind", "root", "distribution", "since"}:
            raise AppError("invalid_field", "来源设置包含未识别的字段。")
        kind = _string(body, "kind", limit=16)
        root = _string(body, "root")
        distribution = _string(body, "distribution", limit=256) or None
        if kind == "windows" and distribution is None:
            proposed = codex_sessions.CodexSource("windows", root)
        elif kind == "wsl" and distribution is not None:
            proposed = codex_sessions.CodexSource("wsl", root, distribution)
        else:
            raise AppError("invalid_source", "请选择 Codex 来源及其 WSL 发行版。")
        with self.lock:
            self._check_sync_available()
            previous = source_bindings.configured_codex_sources(self.store).get(kind)
        if "since" in body:
            date_value = _string(body, "since", limit=10)
            since = parse_date(date_value).isoformat() if date_value else None
        else:
            since = (
                previous.since if previous else source_bindings.history_default_since(self.store)
            )
        source = codex_sessions.probe_source(proposed)
        with self.lock:
            self._check_sync_available()
            source_bindings.bind_codex_source(
                self.store, source, previous.source_id if previous else None, since=since
            )
            return {"sources": self._source_status()}

    def _check_sync_available(self) -> None:
        if self.closed or self.cancel.is_set():
            raise AppError("application_closed", "程序正在退出，请重新启动。", 409)
        if any(job["status"] == "running" for job in self.jobs.values()):
            raise AppError("sync_in_progress", "已有同步正在进行，请等待本次完成。", 409)

    def _sync_source(
        self,
        entry: dict[str, Any],
        binding: source_bindings.CodexBinding,
        trigger: str,
        signal: threading.Event,
    ) -> None:
        progress: dict[str, Any] = {
            "phase": "inventory", "batch": 1, "read_bytes": 0, "total_bytes": None,
            "committed_bytes": 0, "new_count": 0,
        }

        def show_reading(read: int, total: int) -> None:
            with self.lock:
                progress.update(phase="reading", read_bytes=read, total_bytes=total)

        def show_committing() -> None:
            with self.lock:
                progress.update(
                    phase="committing", total_bytes=plan.total_bytes,
                    read_bytes=max(progress["read_bytes"], plan.read_bytes),
                )

        plan = codex_sessions.ScanPlan(on_read=show_reading)
        startup_id = f"{self.launch_id}-{entry['kind']}" if trigger == "startup" else None
        totals = dict.fromkeys(SOURCE_COUNT_FIELDS, 0)
        with self.lock:
            entry.update(status="running", progress=progress)
        try:
            while True:
                if signal.is_set() or self.cancel.is_set():
                    raise AppError("sync_cancelled", "同步已取消。", 409)
                result = self.store.sync_codex(
                    binding.source, binding.source_id, trigger=trigger, startup_id=startup_id,
                    cancel=signal, since=binding.since, plan=plan, on_commit=show_committing,
                )
                startup_id = None
                for key in totals:
                    totals[key] += result.get(key, 0)
                outcome = _source_outcome({**result, **totals})
                with self.lock:
                    progress.update(
                        committed_bytes=plan.read_bytes, total_bytes=plan.total_bytes,
                        new_count=totals["new_count"],
                    )
                    if not plan.has_more:
                        progress["read_bytes"] = plan.read_bytes
                        progress["phase"] = (
                            "complete" if outcome["status"] in SOURCE_SUCCESS else "blocked"
                        )
                        entry.update(outcome)
                        return
                    entry["result"] = outcome["result"]
                    progress.update(phase="reading", batch=progress["batch"] + 1)
        except AppError as error:
            failure = _source_outcome({
                "state": "failed", "error_code": error.code, "error_message": error.message,
            })
        except Exception:
            failure = {
                "status": "failed", "code": "sync_failed",
                "message": "同步未完成，已保存的本地用量仍可查看。",
            }
        with self.lock:
            committed = entry.get("result")
            if committed is not None:
                failure["result"] = committed
            entry.update(failure)
            progress.update(
                phase="paused" if failure["status"] == "cancelled" else "blocked",
                read_bytes=progress["committed_bytes"],
            )

    def _sync_worker(
        self,
        job_id: str,
        bindings: dict[str, source_bindings.CodexBinding],
        trigger: str,
        signal: threading.Event,
        quota_members: dict[str, int],
    ) -> None:
        try:
            job = self.jobs[job_id]
            for entry in job["sources"]:
                if binding := bindings.get(entry["kind"]):
                    self._sync_source(entry, binding, trigger, signal)
            for entry in job["sources"]:
                binding = bindings.get(entry["kind"])
                if binding is not None and binding.source_id in quota_members:
                    self._sync_quota_source(
                        entry, binding, quota_members[binding.source_id], signal,
                    )
            with self.lock:
                configured = [entry for entry in job["sources"] if entry["configured"]]
                states = {entry["status"] for entry in configured}
                if signal.is_set() or "cancelled" in states:
                    status = "cancelled"
                elif states <= SOURCE_SUCCESS:
                    status = "completed"
                elif states & (SOURCE_SUCCESS | {"partial"}):
                    status = "needs_review"
                else:
                    status = "failed"
                job.update(
                    status=status, finished_at=datetime.now(BEIJING).isoformat(),
                    result={
                        key: sum(entry.get("result", {}).get(key, 0) for entry in configured)
                        for key in SOURCE_COUNT_FIELDS
                    },
                )
                if status == "failed" or status == "cancelled":
                    first: dict[str, Any] = next(
                        (entry for entry in configured if entry.get("message")), {}
                    )
                    job["message"] = first.get(
                        "message", "本次同步未完成，已保存的本地用量仍可查看。"
                    )
                    if code := first.get("code"):
                        job["code"] = code
        finally:
            with self.lock:
                self.sync_cancels.pop(job_id, None)
                self.workers.pop(job_id, None)

    def _sync_quota_source(
        self,
        entry: dict[str, Any],
        binding: source_bindings.CodexBinding,
        since_at: int,
        signal: threading.Event,
    ) -> None:
        progress: dict[str, Any] = {
            "phase": "inventory", "batch": 1, "read_bytes": 0,
            "total_bytes": None, "committed_bytes": 0,
        }
        outcome: dict[str, Any] = {
            "status": "running", "observations": 0, "links": 0, "progress": progress,
            "source_id": binding.source_id, "since": _quota_since_day(since_at),
        }

        def show_reading(read: int, total: int) -> None:
            with self.lock:
                progress.update(phase="reading", read_bytes=read, total_bytes=total)

        plan = codex_sessions.ScanPlan(on_read=show_reading)
        with self.lock:
            entry["quota"] = outcome
        first_at = last_at = None
        try:
            if entry["status"] == "unavailable":
                raise AppError(
                    entry.get("code", "source_unavailable"),
                    "无法读取该端 Codex 日志，已采集的额度记录仍可查看。",
                    409,
                )
            while True:
                if signal.is_set() or self.cancel.is_set():
                    raise AppError("sync_cancelled", "额度采集已取消。", 409)
                result = self.store.capture_quota(
                    binding.source, binding.source_id, since_at, cancel=signal, plan=plan,
                )
                if type(result.get("first_at")) is int:
                    first_at = result["first_at"] if first_at is None else min(
                        first_at, result["first_at"]
                    )
                if type(result.get("last_at")) is int:
                    last_at = result["last_at"] if last_at is None else max(
                        last_at, result["last_at"]
                    )
                with self.lock:
                    for key in ("observations", "links"):
                        outcome[key] += result[key]
                    outcome["quota_revision"] = result["quota_revision"]
                    if first_at is not None and last_at is not None:
                        outcome["coverage_from"] = time_ranges.at_epoch(first_at).isoformat()
                        outcome["coverage_through"] = time_ranges.at_epoch(last_at).isoformat()
                    progress.update(
                        read_bytes=plan.read_bytes, committed_bytes=plan.read_bytes,
                        total_bytes=plan.total_bytes,
                    )
                    if not plan.has_more:
                        progress["phase"] = "complete"
                        outcome["status"] = (
                            "partial" if result["coverage"] == "partial" else "completed"
                        )
                        if outcome["status"] == "partial":
                            outcome["message"] = "部分日志未能读取，周期覆盖可能不完整。"
                        elif first_at is None:
                            outcome["message"] = "所选范围的日志中暂无可核实的主周额度快照。"
                        break
                    progress.update(phase="reading", batch=progress["batch"] + 1)
        except AppError as error:
            with self.lock:
                status = "failed"
                if error.code == "sync_cancelled":
                    status = "cancelled"
                elif error.code in {"source_unavailable", "wsl_unavailable"}:
                    status = "unavailable"
                outcome.update(status=status, code=error.code, message=error.message)
                progress.update(phase="paused" if status == "cancelled" else "blocked")
        except Exception:
            with self.lock:
                outcome.update(
                    status="failed", code="quota_sync_failed",
                    message="额度采集未完成，已保存的周期仍可查看。",
                )
                progress["phase"] = "blocked"
        with suppress(AppError):
            quota_scope.record_attempt(self.store, binding.source_id, outcome)

    def _start_sync(self, body: dict[str, Any]) -> dict[str, Any]:
        trigger = _string(body, "trigger", "manual", 16)
        if trigger not in {"startup", "manual"} or set(body) - {"trigger"}:
            raise AppError("invalid_sync", "请选择打开时同步或手动同步，并先确认 Codex 来源。")
        with self.lock:
            if trigger == "startup" and self.startup_job is not None:
                return self._job(self.startup_job)
            self._check_sync_available()
            bindings = source_bindings.configured_codex_sources(self.store)
            if not bindings:
                raise AppError("source_binding_required", "请先在数据来源中确认 Codex 来源。", 409)
            quota_members = quota_scope.capture_sources(self.store, bindings)
            job_id = secrets.token_hex(16)
            job: dict[str, Any] = {
                "id": job_id,
                "status": "running",
                "trigger": trigger,
                "started_at": datetime.now(BEIJING).isoformat(),
                "sources": self._source_status(bindings),
            }
            for entry in job["sources"]:
                if entry["configured"]:
                    entry["status"] = "ready"
                    for field in ("message", "result", "code"):
                        entry.pop(field, None)
                    source_id = bindings[entry["kind"]].source_id
                    if source_id in quota_members:
                        entry["quota"] = {
                            "status": "ready", "source_id": source_id,
                            "since": _quota_since_day(quota_members[source_id]),
                        }
            signal = threading.Event()
            worker = threading.Thread(
                target=self._sync_worker,
                args=(job_id, bindings, trigger, signal, quota_members),
                name="aha-codex-sync",
                daemon=True,
            )
            self.jobs[job_id] = job
            self.sync_cancels[job_id] = signal
            self.workers[job_id] = worker
            try:
                worker.start()
            except RuntimeError as error:
                self.jobs.pop(job_id)
                self.sync_cancels.pop(job_id)
                self.workers.pop(job_id)
                raise AppError("sync_failed", "无法启动 Codex 同步，请重试。", 500) from error
            if trigger == "startup":
                self.startup_job = job_id
            while len(self.jobs) > 32:
                first = next(iter(self.jobs))
                if first == self.startup_job:
                    self.jobs.move_to_end(first)
                    continue
                self.jobs.pop(first)
            return copy.deepcopy(job)

    def start_configured_sync(self) -> None:
        # A binding or source problem cannot prevent reading the existing ledger.
        with suppress(AppError):
            self._start_sync({"trigger": "startup"})

    def _cancel_sync(self, job_id: str) -> dict[str, Any]:
        with self.lock:
            job = self._job(job_id)
            if signal := self.sync_cancels.get(job_id):
                signal.set()
            return job

    def _analysis(self, analysis_id: str, *, check_claims: bool = True) -> dict[str, Any]:
        with self.lock:
            result = self.analyses.get(analysis_id)
        if result is None:
            raise AppError("analysis_expired", "预览已过期，请更新预览后保存。", 409)
        self.store.validate_analysis(result, check_claims=check_claims)
        if check_claims and result.get("target_batch_id"):
            batch = self.store.batch_detail(result["target_batch_id"])
            if (
                not batch["can_edit"]
                or batch["generation"] != result["expected_generation"]
                or batch["active_version"] != result["expected_active_version"]
            ):
                raise AppError("stale_batch", "报销记录已变化，请刷新后重试。", 409)
        return result

    def _editable_batch(self, body: dict[str, Any], batch_id: str) -> dict[str, Any]:
        batch = self.store.batch_detail(batch_id)
        if batch["lifecycle"] == "voided":
            raise AppError("batch_voided", "这条报销记录已作废，请新建记录。", 409)
        if batch.get("archived_usage"):
            raise AppError("legacy_batch_archived", "这条历史报销可查看和下载原材料。", 409)
        if not batch["can_edit"]:
            raise AppError("inactive_revision", "当前记录不能修改，请先核对报销状态。", 409)
        if batch["generation"] != _generation(body) or batch["active_version"] != _version(
            body.get("base_version")
        ):
            raise AppError("stale_batch", "报销记录已变化，请刷新后重试。", 409)
        return batch

    def _batch_analysis(
        self, body: dict[str, Any], batch_id: str | None, *, for_save: bool = False
    ) -> dict[str, Any]:
        if body.get("analysis_id"):
            result = self._analysis(
                _string(body, "analysis_id", limit=128), check_claims=not for_save
            )
            if result.get("target_batch_id") != batch_id:
                raise AppError("analysis_target_mismatch", "请为这条报销记录重新预览用量。", 409)
            if batch_id is not None and (
                result["expected_generation"] != _generation(body)
                or result["expected_active_version"] != _version(body.get("base_version"))
            ):
                raise AppError("stale_batch", "报销记录已变化，请刷新后重试。", 409)
            return result
        if batch_id is None:
            raise AppError("analysis_required", "请先更新用量预览。")
        batch = self._editable_batch(body, batch_id)
        current = next(
            item for item in batch["revisions"] if item["version"] == batch["active_version"]
        )
        result = copy.deepcopy(current["analysis"])
        result.update(
            {
                "frozen_basis": {"batch_id": batch_id, "version": batch["active_version"]},
                "target_batch_id": batch_id,
                "expected_generation": batch["generation"],
                "expected_active_version": batch["active_version"],
                "availability_mode": "available",
            }
        )
        return result

    def _new_analysis(self, body: dict[str, Any], batch_id: str | None = None) -> dict[str, Any]:
        if batch_id is None and any(
            key in body for key in ("target_batch_id", "exclude_batch_id", "batch_id")
        ):
            raise AppError("invalid_analysis_target", "请通过报销记录选择要修改的用量。")
        batch = self._editable_batch(body, batch_id) if batch_id else None
        mode = _string(body, "availability_mode", "available", 16)
        if batch_id and mode != "available":
            raise AppError("read_only_analysis", "修改报销记录时请选择可用用量。", 409)
        options = {
            "availability_mode": mode,
            "target_batch_id": batch_id,
            "expected_generation": batch["generation"] if batch else None,
            "expected_active_version": batch["active_version"] if batch else None,
        }
        project = _string(body, "project_id", "all", 128)
        if "time_range" in body:
            if "start_date" in body or "end_date" in body:
                raise AppError("invalid_time_range", "请只选择一种时间范围格式。")
            result = self.store.analyze_time_range(body["time_range"], project, **options)
        else:
            result = self.store.analyze(
                _string(body, "start_date", limit=10),
                _string(body, "end_date", limit=10), project, **options,
            )
        requested = body.get("classification_revision", result["classification_revision"])
        if (
            isinstance(requested, bool)
            or not isinstance(requested, int)
            or requested != result["classification_revision"]
        ):
            raise AppError("classification_changed", "项目归属已变化，请更新预览。", 409)
        analysis_id = secrets.token_urlsafe(24)
        result["analysis_id"] = analysis_id
        with self.lock:
            self.analyses[analysis_id] = result
            while len(self.analyses) > 24:
                self.analyses.popitem(last=False)
        return result

    def _claim(self, body: dict[str, Any]) -> dict[str, Any]:
        claim = body.get("claim", {})
        if not isinstance(claim, dict):
            raise AppError("invalid_claim", "申请说明格式不正确。")
        amount = claim.get("amount")
        if amount is not None and (not isinstance(amount, str) or len(amount) > 128):
            raise AppError("invalid_amount", "申请金额格式不正确。")
        return {
            "purpose": _string(claim, "purpose", limit=4000),
            "amount": amount,
            "currency": _string(claim, "currency", "CNY", 3),
            "amount_note": _string(claim, "amount_note", limit=4000),
        }

    def _quota_read(self, path: str, query: dict[str, list[str]]) -> dict[str, Any]:
        if path == "/api/quota-cycles":
            fields = _quota_parameters(query, {"kind", "cursor", "size", "summary"})
            summary = fields.get("summary", "1")
            if summary not in {"0", "1"}:
                raise AppError("invalid_quota_filter", "周期摘要选项不正确。")
            return self.store.list_quota_cycles(
                kind=fields.get("kind", "all"), cursor=fields.get("cursor"),
                size=_quota_page_size(fields), include_summary=summary == "1",
            )
        if path == "/api/quota-cycles/compare":
            fields = _quota_parameters(query, {"kind", "ids", "as_of", "revision"})
            cycle_ids = fields.get("ids", "").split(",")
            if not all(re.fullmatch(SAFE_ID, cycle_id) for cycle_id in cycle_ids):
                raise AppError("invalid_quota_filter", "请选择有效的额度周期。")
            if not fields.get("as_of") or not fields.get("revision"):
                raise AppError("invalid_quota_filter", "周期对比资料不完整，请刷新周期列表。")
            return self.store.compare_quota_cycles(
                kind=fields.get("kind", "all"), cycle_ids=cycle_ids,
                as_of=fields["as_of"], revision=fields["revision"],
            )
        match = re.fullmatch(r"/api/quota-cycles/" + SAFE_ID + r"(?:/(details|evidence))?", path)
        if not match:
            raise AppError("not_found", "未找到此内容。", 404)
        if match[2] == "evidence":
            _quota_parameters(query, set())
            return self.store.quota_cycle_evidence(match[1])
        allowed = {"project_id", "model"}
        if match[2] == "details":
            fields = _quota_parameters(
                query, allowed | {"view", "as_of", "revision", "cursor", "size"},
            )
            return self.store.quota_cycle_details(
                match[1], project_id=fields.get("project_id", "all"),
                model=fields.get("model", "all"),
                view=fields.get("view", "matched"), size=_quota_page_size(fields),
                cursor=fields.get("cursor"), revision=fields.get("revision"),
                as_of=fields.get("as_of"),
            )
        fields = _quota_parameters(query, allowed)
        return self.store.quota_cycle(
            match[1], project_id=fields.get("project_id", "all"), model=fields.get("model", "all"),
        )

    def get(self, path: str, query: dict[str, list[str]]) -> Any:
        if path == "/api/quota-cycles" or path.startswith("/api/quota-cycles/"):
            return self._quota_read(path, query)
        if path == "/api/status":
            return self.status()
        if path == "/api/codex-sources":
            return {
                "sources": self._source_status(),
                "windows_default": codex_sessions.default_local_root(),
                "distributions": codex_sessions.list_distributions(),
                "history_default_since": source_bindings.history_default_since(self.store),
            }
        if match := re.fullmatch(r"/api/backups/" + SAFE_ID, path):
            return self._transfer_job(match[1])
        if path == "/api/ledger":
            return self.store.ledger_status()
        if match := re.fullmatch(r"/api/sync/" + SAFE_ID, path):
            return self._job(match[1])
        if path == "/api/reconciliations":
            return {"cases": self.store.list_reconciliations()}
        if path == "/api/reconciliations/summary":
            return self.store.reconciliation_summary()
        if path == "/api/reconciliations/page":
            from .reconciliation import FILTER_FIELDS

            if any(len(values) != 1 for values in query.values()):
                raise AppError("invalid_reconciliation_filter", "每项核对筛选请只选择一个值。")
            if set(query) - FILTER_FIELDS - {"cursor", "size"}:
                raise AppError("invalid_reconciliation_filter", "核对筛选格式不正确。")
            try:
                size = int(query.get("size", ["50"])[0])
            except ValueError:
                raise AppError("invalid_page", "分页参数不正确。") from None
            return self.store.reconciliation_page(
                {key: values[0] for key, values in query.items() if key in FILTER_FIELDS},
                cursor=query.get("cursor", [None])[0], size=size,
            )
        if match := re.fullmatch(r"/api/reconciliations/" + SAFE_ID, path):
            return {"case": self.store.reconciliation_detail(match[1])}
        if path == "/api/projects":
            return self.store.config()
        if path == "/api/projects/directories":
            return self.store.project_directories()
        if path == "/api/project-associations":
            return self.store.association_status()
        if path == "/api/project-associations/records":
            from .associations import FILTER_FIELDS

            if any(len(values) != 1 for values in query.values()):
                raise AppError("invalid_assignment_filter", "每项筛选请只选择一个值。")
            if set(query) - FILTER_FIELDS - {"cursor", "size"}:
                raise AppError("invalid_assignment_filter", "项目关联筛选格式不正确。")
            try:
                size = int(query.get("size", ["50"])[0])
            except ValueError:
                raise AppError("invalid_page", "分页参数不正确。") from None
            return self.store.association_records(
                {key: values[0] for key, values in query.items() if key in FILTER_FIELDS},
                cursor=query.get("cursor", [None])[0], size=size,
            )
        if path == "/api/batches":
            return {"batches": self.store.list_batches()}
        if match := re.fullmatch(r"/api/batches/" + SAFE_ID, path):
            return self.store.batch_detail(match[1])
        if match := re.fullmatch(r"/api/analysis/" + SAFE_ID + r"/trend", path):
            return self.store.analysis_trend(self._analysis(match[1]))
        if match := re.fullmatch(r"/api/analysis/" + SAFE_ID + r"/details", path):
            result = self._analysis(match[1])
            kind = query.get("kind", ["detail"])[0]
            if kind not in {"detail", "daily", "models"}:
                raise AppError("invalid_grain", "请选择逐条明细、按日统计或按模型统计。")
            try:
                size = int(query.get("size", ["50"])[0])
            except ValueError:
                raise AppError("invalid_page", "分页参数不正确。") from None
            if not 1 <= size <= 200:
                raise AppError("invalid_page", "每页可查看 1 至 200 条记录。")
            if len(query.get("day", [])) > 1:
                raise AppError("invalid_date", "请选择一个日期。")
            return self.store.analysis_details(
                result, cursor=query.get("cursor", [None])[0], size=size, kind=kind,
                day=query.get("day", [None])[0],
            )
        raise AppError("not_found", "未找到此内容。", 404)

    def post(self, path: str, body: dict[str, Any]) -> Any:
        if path == "/api/quota-scope":
            with self.lock:
                self._check_sync_available()
                return self.store.set_quota_scope(body)
        if match := re.fullmatch(r"/api/quota-cycles/" + SAFE_ID + r"/reason", path):
            kind = body.get("kind")
            revision = body.get("expected_revision")
            if (
                set(body) != {"kind", "expected_revision"}
                or (kind is not None and (
                    not isinstance(kind, str) or kind not in {"natural", "card", "direct"}
                ))
                or type(revision) is not int or revision < 0
            ):
                raise AppError("invalid_quota_reason", "请选择已核实的开启方式并刷新后重试。")
            return self.store.set_quota_cycle_reason(match[1], kind, expected_revision=revision)
        if path == "/api/projects/directories/visibility":
            return self.store.update_project_directory_visibility(body)
        if path == "/api/projects/preview":
            return self.store.preview_project_binding(body)
        if path == "/api/projects/apply":
            result = self.store.apply_project_binding(
                _string(body, "preview_id", limit=128), _retry_key(body)
            )
            self.invalidate()
            return result
        if path == "/api/project-associations/preview":
            return self.store.preview_associations(body)
        if path == "/api/project-associations/apply":
            result = self.store.apply_associations(
                _string(body, "preview_id", limit=128),
                _string(body, "reason", limit=4000), _retry_key(body),
            )
            self.invalidate()
            return result
        if path == "/api/codex-sources":
            return self._configure_source(body)
        if path == "/api/backups":
            return self._create_backup()
        if path == "/api/restore-uploads":
            return self._create_upload(body)
        if match := re.fullmatch(r"/api/restore-uploads/" + SAFE_ID + r"/restore", path):
            return self._restore_upload(match[1], body)
        if match := re.fullmatch(r"/api/restore-uploads/" + SAFE_ID + r"/cancel", path):
            return self._cancel_upload(match[1])
        if match := re.fullmatch(r"/api/backups/" + SAFE_ID + r"/cancel", path):
            return self._cancel_transfer(match[1])
        if match := re.fullmatch(r"/api/backups/" + SAFE_ID + r"/open", path):
            return self._open_restored(match[1])
        if path == "/api/sync":
            return self._start_sync(body)
        if match := re.fullmatch(r"/api/sync/" + SAFE_ID + r"/cancel", path):
            return self._cancel_sync(match[1])
        if path == "/api/session-metadata":
            bindings = source_bindings.configured_codex_sources(self.store)
            if "windows" not in bindings:
                raise AppError("source_binding_required", "请先确认 Windows Codex 来源。", 409)
            result = self.store.refresh_metadata([Path(bindings["windows"].source.root)])
            self.invalidate()
            return result
        if path == "/api/projects" or re.fullmatch(r"/api/projects/" + SAFE_ID, path):
            project_id = None if path == "/api/projects" else path.rsplit("/", 1)[1]
            directories = _strings(body, "directories", 500)
            existing = next(
                (p for p in self.store.config()["projects"] if p["id"] == project_id), None
            )
            if directories or (existing and existing["directories"]):
                from .projects import canonical_path

                if not existing or {canonical_path(d) for d in directories} != {
                    canonical_path(d) for d in existing["directories"]
                }:
                    raise AppError(
                        "project_binding_preview_required",
                        "请先预览目录关联影响，再确认保存。", 409,
                    )
            result = self.store.save_project(
                project_id,
                _string(body, "name", limit=160),
                _string(body, "description", limit=4000),
                directories,
            )
            self.invalidate()
            return result
        if path == "/api/assignments":
            keys, sessions = _strings(body, "keys"), _strings(body, "session_ids")
            if bool(keys) == bool(sessions):
                raise AppError("invalid_selection", "一次请按记录或会话选择。")
            if keys:
                result = self.store.assign_keys(keys, _project_id(body))
            else:
                result = self.store.assign_sessions(
                    list(dict.fromkeys(sessions)), _project_id(body)
                )
            self.invalidate()
            return result
        if path == "/api/reconciliations/batch-preview":
            return self.store.preview_reconciliation_batch(body)
        if path == "/api/reconciliations/batch":
            result = self.store.apply_reconciliation_batch(body)
            self.invalidate()
            return result
        if match := re.fullmatch(r"/api/reconciliations/" + SAFE_ID, path):
            result = self.store.resolve_reconciliation(
                match[1],
                _string(body, "choice", limit=32),
                _string(body, "reason", limit=4000),
                expected_generation=_generation(body),
                idempotency_key=_retry_key(body),
            )
            self.invalidate()
            return result
        if path == "/api/analysis":
            return self._new_analysis(body)
        if match := re.fullmatch(r"/api/batches/" + SAFE_ID + r"/analysis", path):
            return self._new_analysis(body, match[1])
        if path == "/api/batches/preview":
            batch_id = (
                None
                if body.get("batch_id") is None
                else _string(body, "batch_id", limit=128) or None
            )
            result = self._batch_analysis(body, batch_id)
            if result["availability_mode"] != "available":
                raise AppError("read_only_analysis", "全部用量仅供查看，请切换到可用用量。", 409)
            if not result["summary"]["record_count"]:
                raise AppError("empty_analysis", "当前没有可用用量，请调整项目或日期。", 409)
            conflicts = self.store.overlaps(result, batch_id)
            return {"overlaps": conflicts, "conflicts": conflicts, "blocking": bool(conflicts)}
        if path == "/api/batches" or re.fullmatch(r"/api/batches/" + SAFE_ID + r"/revisions", path):
            batch_id = None if path == "/api/batches" else path.split("/")[3]
            key = _retry_key(body)
            signature = content_hash({"path": path, "body": body})
            if prior := self.store.replay_create(key, signature):
                return prior
            result = self._batch_analysis(body, batch_id, for_save=True)
            return self.store.create_batch(
                result,
                self._claim(body),
                key,
                batch_id,
                expected_generation=_generation(body) if batch_id else None,
                expected_active_version=_version(body.get("base_version")) if batch_id else None,
                request_signature=signature,
            )
        if match := re.fullmatch(r"/api/batches/" + SAFE_ID + r"/(withdraw|void)", path):
            batch_id, action = match[1], match[2]
            method = self.store.withdraw_batch if action == "withdraw" else self.store.void_batch
            return method(
                batch_id, _generation(body), _string(body, "reason", limit=4000), _retry_key(body)
            )
        if match := re.fullmatch(r"/api/batches/" + SAFE_ID + r"/revisions/([0-9]+)/status", path):
            return self.store.set_status(
                match[1],
                _version(int(match[2])),
                _string(body, "status", limit=32),
                expected_generation=_generation(body),
            )
        raise AppError("not_found", "未找到此操作。", 404)


class LocalHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    block_on_close = False
    allow_reuse_address = False
    request_queue_size = 16

    def __init__(self, app: Application, port: int = 0) -> None:
        self.app = app
        self.on_shutdown: Callable[[], None] | None = None
        self.stopping = threading.Event()
        self._state = "ready"
        self._state_lock = threading.Lock()
        self._requests = threading.Condition()
        self._request_count = 0
        self.profile_id = profile_id(app.store.data_dir)
        super().__init__(("127.0.0.1", port), RequestHandler)
        self.origin = f"http://127.0.0.1:{self.server_port}"
        self.session_cookie_name = f"aha_session_{self.server_port}"

    @property
    def bootstrap_url(self) -> str:
        return f"{self.origin}/?token={self.app.bootstrap_token}"

    def mark_starting(self) -> None:
        with self._state_lock:
            self._state = "starting"

    def mark_ready(self) -> None:
        with self._state_lock:
            if not self.stopping.is_set():
                self._state = "ready"

    def mark_stopping(self) -> None:
        with self._state_lock:
            self.stopping.set()
            self._state = "stopping"
        self.app.begin_shutdown()

    def instance_identity(self) -> dict[str, Any]:
        with self._state_lock:
            return {
                "application": "aha",
                "protocol_version": PROTOCOL_VERSION,
                "run_id": self.app.launch_id,
                "profile_id": self.profile_id,
                "state": self._state,
            }

    def request_shutdown(self) -> None:
        self.mark_stopping()
        if self.on_shutdown is not None:
            self.on_shutdown()
        else:
            threading.Thread(target=self.shutdown, name="aha-shutdown", daemon=True).start()

    def ensure_active(self) -> None:
        if self.stopping.is_set():
            raise AppError("application_closed", "程序正在退出，请稍后重新打开。", 409)

    def process_request(self, request: Any, client_address: Any) -> None:
        # Reserve before starting a worker so shutdown cannot miss an accepted request.
        with self._requests:
            self._request_count += 1
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._request_finished()
            raise

    def process_request_thread(self, request: Any, client_address: Any) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._request_finished()

    def _request_finished(self) -> None:
        with self._requests:
            self._request_count -= 1
            self._requests.notify_all()

    def wait_for_requests(self) -> None:
        with self._requests:
            self._requests.wait_for(lambda: self._request_count == 0)

    def handle_error(self, request: Any, client_address: Any) -> None:
        # The base class prints tracebacks and paths. User-facing errors use JSON instead.
        return


class RequestHandler(BaseHTTPRequestHandler):
    server: LocalHTTPServer
    server_version = "aha"
    sys_version = ""

    def setup(self) -> None:
        super().setup()
        self.connection.settimeout(20)

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _response_headers(
        self, status: int, length: int, content_type: str, headers: dict[str, str] | None = None
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; script-src 'self'; "
            "style-src 'self'; img-src 'self'; connect-src 'self'; "
            "base-uri 'none'; form-action 'self'; frame-ancestors 'none'",
        )
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()

    def _send(
        self, status: int, payload: bytes, content_type: str, headers: dict[str, str] | None = None
    ) -> None:
        self._response_headers(status, len(payload), content_type, headers)
        if self.command != "HEAD":
            self.wfile.write(payload)

    def _send_file(self, path: Path, filename: str, fallback: str = "aha-evidence.zip") -> None:
        with path.open("rb") as source:
            self._response_headers(
                HTTPStatus.OK,
                os.fstat(source.fileno()).st_size,
                "application/zip",
                {
                    "Content-Disposition": f"attachment; filename={fallback}; "
                    "filename*=UTF-8''" + quote(filename)
                },
            )
            if self.command != "HEAD":
                while chunk := source.read(1024 * 1024):
                    self.wfile.write(chunk)

    def _json(self, status: int, payload: Any) -> None:
        self._send(
            status,
            json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8"),
            "application/json; charset=utf-8",
        )

    def _error(self, error: AppError) -> None:
        self._json(error.status, {"code": error.code, "message": error.message})

    def send_error(self, code: int, message: str | None = None, explain: str | None = None) -> None:
        self._json(code, {"code": "http_error", "message": "请求格式不受支持。"})

    def _boundary(self) -> tuple[str, dict[str, list[str]]]:
        hosts = self.headers.get_all("Host", [])
        expected = f"127.0.0.1:{self.server.server_port}"
        if hosts != [expected] or self.client_address[0] != "127.0.0.1":
            raise AppError("local_only", "仅允许从本机启动地址访问。", 403)
        origins = self.headers.get_all("Origin", [])
        if origins and origins != [self.server.origin]:
            raise AppError("invalid_origin", "请求来源不正确，请从程序打开的页面访问。", 403)
        if self.headers.get("Sec-Fetch-Site") == "cross-site":
            raise AppError("invalid_origin", "请求来源不正确。", 403)
        if len(self.path) > 4096:
            raise AppError("invalid_path", "请求地址过长。", 400)
        parsed = urlsplit(self.path)
        path = unquote(parsed.path)
        if (
            parsed.scheme
            or parsed.netloc
            or "\\" in path
            or "\x00" in path
            or ".." in path.split("/")
        ):
            raise AppError("invalid_path", "请求地址不正确。", 400)
        try:
            return path, parse_qs(parsed.query, max_num_fields=16)
        except ValueError:
            raise AppError("invalid_query", "请求参数过多。") from None

    def _authenticated(self) -> None:
        try:
            cookies = SimpleCookie()
            cookies.load(self.headers.get("Cookie", ""))
            cookie = cookies.get(self.server.session_cookie_name)
        except CookieError:
            cookie = None
        if cookie is None or not _equal(cookie.value, self.server.app.session_token):
            raise AppError(
                "authentication_required", "访问凭证已失效，请从程序启动地址重新打开。", 401
            )

    def _content_length(self, limit: int) -> int:
        if self.headers.get_all("Origin", []) != [self.server.origin]:
            raise AppError("invalid_origin", "请求来源不正确，请重新打开本机页面。", 403)
        if not _equal(self.headers.get("X-AHA-CSRF", ""), self.server.app.csrf_token):
            raise AppError("invalid_csrf", "操作凭证已失效，请刷新页面。", 403)
        lengths = self.headers.get_all("Content-Length", [])
        if self.headers.get("Transfer-Encoding") or len(lengths) != 1 or not lengths[0].isdigit():
            raise AppError("invalid_length", "请求长度不正确。", 400)
        length = int(lengths[0])
        if length > limit:
            raise AppError("request_too_large", "请求分块过大，请重新选择文件或稍后重试。", 413)
        return length

    def _binary_body(self) -> bytes:
        length = self._content_length(BACKUP_CHUNK_BYTES)
        if self.headers.get_content_type() != "application/octet-stream":
            raise AppError("invalid_content_type", "备份分块必须使用二进制传输。", 415)
        raw = self.rfile.read(length)
        if len(raw) != length:
            raise AppError("incomplete_request", "读取备份分块失败，请重新上传。", 400)
        return raw

    def _body(self) -> dict[str, Any]:
        limit = JSON_LIMIT
        length = self._content_length(limit)
        if self.headers.get_content_type() != "application/json":
            raise AppError("invalid_content_type", "请求必须使用 JSON。", 415)
        raw = self.rfile.read(length)
        if len(raw) != length:
            raise AppError("incomplete_request", "读取请求失败，请重试。", 400)

        def pairs(items: list[tuple[str, Any]]) -> dict[str, Any]:
            result: dict[str, Any] = {}
            for key, value in items:
                if key in result:
                    raise ValueError("duplicate key")
                result[key] = value
            return result

        def invalid_constant(value: str) -> None:
            raise ValueError("invalid constant")

        try:
            result = json.loads(
                raw.decode("utf-8"), object_pairs_hook=pairs, parse_constant=invalid_constant
            )
        except (UnicodeError, ValueError, RecursionError):
            raise AppError("invalid_json", "请求内容不是有效的 JSON。") from None
        if not isinstance(result, dict):
            raise AppError("invalid_json", "请求内容必须是 JSON 对象。")
        return result

    def do_GET(self) -> None:
        try:
            path, query = self._boundary()
            app = self.server.app
            if path == "/" and "token" in query:
                self.server.ensure_active()
                tokens = query["token"]
                if len(tokens) != 1 or not _equal(tokens[0], app.bootstrap_token):
                    raise AppError(
                        "authentication_required", "启动地址已失效，请重新运行程序。", 401
                    )
                self._send(
                    HTTPStatus.SEE_OTHER,
                    b"",
                    "text/plain",
                    {
                        "Location": "/",
                        "Set-Cookie": (
                            f"{self.server.session_cookie_name}={app.session_token}; Path=/; "
                            "HttpOnly; SameSite=Strict"
                        ),
                    },
                )
                return
            self._authenticated()
            if path == "/api/instance":
                self._json(HTTPStatus.OK, self.server.instance_identity())
                return
            self.server.ensure_active()
            if path == "/licenses":
                notices = Path(__file__).with_name("licenses") / "THIRD_PARTY_NOTICES.txt"
                payload = (
                    notices.read_bytes()
                    if notices.is_file()
                    else (
                        "aha 源码运行模式\n\n"
                        "Python 与 zstandard 的许可证随各自运行环境和安装包提供。\n"
                        "Windows 成品内置本次构建实际运行时、zstandard、zstd 和 "
                        "PyInstaller 的许可证原文，可在此页面查看。\n"
                        "CC Switch 数据语义参考与固定提交见项目 README。\n"
                    ).encode()
                )
                self._send(HTTPStatus.OK, payload, "text/plain; charset=utf-8")
                return
            if path in ASSETS:
                name, content_type = ASSETS[path]
                self._send(HTTPStatus.OK, (WEB_DIR / name).read_bytes(), content_type)
                return
            if match := re.fullmatch(r"/api/backups/" + SAFE_ID + r"/download", path):
                file_path, filename = app.backup_download(match[1])
                self._send_file(file_path, filename, "aha-backup.aha-backup")
                return
            if match := re.fullmatch(
                r"/api/batches/" + SAFE_ID + r"/revisions/([0-9]+)/download", path
            ):
                file_path, filename = app.store.download(match[1], _version(int(match[2])))
                self._send_file(file_path, filename)
            else:
                self._json(HTTPStatus.OK, app.get(path, query))
        except AppError as error:
            self._error(error)
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            return
        except Exception:
            self._json(
                500,
                {
                    "code": "internal_error",
                    "message": "操作未完成。请重试或重新启动程序；已保存资料会保留。",
                },
            )

    def do_HEAD(self) -> None:
        self.do_GET()

    def do_POST(self) -> None:
        try:
            path, _ = self._boundary()
            self._authenticated()
            if match := re.fullmatch(r"/api/restore-uploads/" + SAFE_ID + r"/chunks", path):
                self.server.ensure_active()
                offsets = self.headers.get_all("X-AHA-Upload-Offset", [])
                if len(offsets) != 1 or not offsets[0].isdigit() or len(offsets[0]) > 20:
                    raise AppError("invalid_upload_offset", "备份上传位置不正确。")
                chunk = self._binary_body()
                result = self.server.app.append_upload(match[1], int(offsets[0]), chunk)
                self._json(HTTPStatus.OK, result)
                return
            body = self._body()
            if path == "/api/shutdown":
                self.server.request_shutdown()
                self._json(HTTPStatus.OK, {"message": "正在退出程序，已保存资料会保留。"})
                return
            self.server.ensure_active()
            self._json(HTTPStatus.OK, self.server.app.post(path, body))
        except AppError as error:
            self._error(error)
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            return
        except Exception:
            self._json(
                500,
                {
                    "code": "internal_error",
                    "message": "操作未完成。请重试或重新启动程序；已保存资料会保留。",
                },
            )


def create_server(data_dir: Path, port: int = 0) -> LocalHTTPServer:
    app = Application(data_dir)
    try:
        return LocalHTTPServer(app, port)
    except BaseException:
        app.close()
        raise
