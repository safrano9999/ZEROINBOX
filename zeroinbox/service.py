"""Small asynchronous HTTP service for n8n and OpenClaw.

The service intentionally uses only the Python standard library.  A single
worker provides FIFO execution and prevents concurrent IMAP mutations.  HTTP
requests return immediately with a run id; callers poll until the PDF is ready.
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import shlex
import signal
import threading
import uuid
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from .classifier import destination_list
from .cli import render
from .config import account_config, load_config
from .sorter import classify_sample, list_folders, sort_mail, status


@dataclass
class Run:
    run_id: str
    spec: dict[str, Any]
    status: str = "queued"
    payload: dict[str, Any] = field(default_factory=dict)
    error: str = ""
    report_path: str = ""
    future: Future[Any] | None = None


class RunManager:
    def __init__(self, report_dir: Path | None = None):
        self.report_dir = report_dir
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="zeroinbox-run")
        self.lock = threading.RLock()
        self.runs: dict[str, Run] = {}

    def close(self) -> None:
        self.executor.shutdown(wait=True, cancel_futures=False)

    def submit(self, spec: dict[str, Any]) -> Run:
        run = Run(run_id=uuid.uuid4().hex, spec=spec)
        with self.lock:
            self.runs[run.run_id] = run
            run.future = self.executor.submit(self._execute, run)
        return run

    def get(self, run_id: str) -> Run | None:
        with self.lock:
            return self.runs.get(run_id)

    def _execute(self, run: Run) -> None:
        with self.lock:
            run.status = "running"
        try:
            config = load_config(self.report_dir)
            payload = execute_spec(config, run.spec, run.run_id)
            payload["ok"] = True
            payload["text"] = render(payload)
            with self.lock:
                run.payload = payload
                run.report_path = str(payload.get("reportPath") or "")
                run.status = "completed"
        except Exception as exc:  # noqa: BLE001 - returned as a safe API error
            with self.lock:
                run.error = str(exc)
                run.status = "failed"

    def status_payload(self, run: Run) -> dict[str, Any]:
        with self.lock:
            result: dict[str, Any] = {
                "ok": run.status != "failed",
                "run_id": run.run_id,
                "runId": run.run_id,
                "status": run.status,
            }
            if run.status == "failed":
                result.update({"ok": False, "error": run.error})
            elif run.status == "completed":
                result.update(run.payload)
                result["reportAvailable"] = bool(run.report_path and Path(run.report_path).is_file())
            return result


def _raw_command(spec: dict[str, Any]) -> str:
    raw = spec.get("raw")
    if raw is None:
        command = spec.get("command")
        args = spec.get("args")
        if isinstance(args, list):
            values = ([] if command is None else [command]) + args
            raw = " ".join(shlex.quote(str(item)) for item in values)
        elif isinstance(command, str) and command.strip():
            raw = command
        else:
            raw = args
    if isinstance(raw, list):
        return " ".join(shlex.quote(str(item)) for item in raw)
    if isinstance(raw, str) and raw.strip():
        return raw.strip()
    return "sort --commit"


def _tokens(spec: dict[str, Any]) -> list[str]:
    return shlex.split(_raw_command(spec))


def execute_spec(config: dict[str, Any], spec: dict[str, Any], run_id: str) -> dict[str, Any]:
    tokens = _tokens(spec)
    command = tokens[0].lower() if tokens else "sort"
    options = tokens[1:]
    if command.startswith("/"):
        command = command.lstrip("/")
    if command == "banking":
        command = "sort"
    if command not in {"sort", "status", "folders", "classify-test", "config"}:
        raise ValueError(f"Unsupported ZEROINBOX command: {command}")

    classifier = str(spec.get("classifier") or "").strip().lower() or None
    account = spec.get("account") if isinstance(spec.get("account"), str) else None
    limit = int(spec.get("limit") or 0)
    dry_run = bool(spec.get("dry_run", spec.get("dryRun", False)))
    subject = str(spec.get("subject") or "")
    sender = str(spec.get("sender") or "")
    body = str(spec.get("body") or "")
    index = 0
    while index < len(options):
        token = options[index]
        if token == "--commit":
            dry_run = False
        elif token == "--dry-run":
            dry_run = True
        elif token in {"--account", "-a"} and index + 1 < len(options):
            index += 1
            account = options[index]
        elif token == "--classifier" and index + 1 < len(options):
            index += 1
            classifier = options[index].lower()
        elif token == "--limit" and index + 1 < len(options):
            index += 1
            limit = int(options[index])
        elif token == "--subject" and index + 1 < len(options):
            index += 1
            subject = options[index]
        elif token in {"--from", "--sender"} and index + 1 < len(options):
            index += 1
            sender = options[index]
        elif token == "--body" and index + 1 < len(options):
            index += 1
            body = options[index]
        index += 1

    if command == "sort":
        payload = sort_mail(config, account, dry_run, classifier, max(0, limit), run_id=run_id)
        payload["kind"] = "sort"
        return payload
    if command == "status":
        payload = status(config, account)
        payload["kind"] = "status"
        return payload
    if command == "folders":
        payload = list_folders(config, account)
        payload["kind"] = "folders"
        return payload
    if command == "classify-test":
        payload = classify_sample(config, account or str(config.get("defaultAccount") or ""), subject, sender, body, classifier or "rules")
        payload["kind"] = "classify-test"
        return payload
    selected = account_config(config, account)
    return {
        "kind": "config",
        "account": selected["name"],
        "host": selected.get("host"),
        "destinations": len(destination_list(selected)),
    }


class ServiceHandler(BaseHTTPRequestHandler):
    manager: RunManager
    service_key: str

    server_version = "ZEROINBOX/1"

    def log_message(self, format: str, *args: Any) -> None:
        # Do not log Authorization headers or message content.
        return

    def _authorized(self) -> bool:
        configured = self.service_key
        if not configured and os.environ.get("ZEROINBOX_SERVICE_ALLOW_ANONYMOUS", "").lower() in {"1", "true", "yes"}:
            return True
        supplied = self.headers.get("Authorization", "")
        return bool(configured) and secrets.compare_digest(supplied, f"Bearer {configured}")

    def _json(self, status_code: int, payload: dict[str, Any]) -> None:
        encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def _error(self, status_code: int, message: str) -> None:
        self._json(status_code, {"ok": False, "error": message})

    def _read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0") or 0)
        if length < 0 or length > 1_048_576:
            raise ValueError("Request body is too large.")
        raw = self.rfile.read(length)
        if not raw:
            return {}
        payload = json.loads(raw.decode("utf-8"))
        if not isinstance(payload, dict):
            raise ValueError("Request body must be a JSON object.")
        return payload

    def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        path = urlsplit(self.path).path.rstrip("/") or "/"
        if path in {"/healthz", "/v1/healthz"}:
            self._json(HTTPStatus.OK, {"ok": True, "service": "zeroinbox"})
            return
        if not self._authorized():
            self._error(HTTPStatus.UNAUTHORIZED, "unauthorized")
            return
        parts = path.split("/")
        if len(parts) == 4 and parts[:3] == ["", "v1", "runs"]:
            run = self.manager.get(parts[3])
            if run is None:
                self._error(HTTPStatus.NOT_FOUND, "run_not_found")
                return
            self._json(HTTPStatus.OK, self.manager.status_payload(run))
            return
        if len(parts) == 5 and parts[:3] == ["", "v1", "runs"] and parts[4] == "report":
            run = self.manager.get(parts[3])
            if run is None:
                self._error(HTTPStatus.NOT_FOUND, "run_not_found")
                return
            if run.status != "completed" or not run.report_path:
                self._error(HTTPStatus.CONFLICT, "report_not_ready")
                return
            report = Path(run.report_path)
            if not report.is_file():
                self._error(HTTPStatus.NOT_FOUND, "report_not_found")
                return
            data = report.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "application/pdf")
            self.send_header("Content-Disposition", f'attachment; filename="{report.name}"')
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        self._error(HTTPStatus.NOT_FOUND, "not_found")

    def do_POST(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        path = urlsplit(self.path).path.rstrip("/") or "/"
        if path != "/v1/runs":
            self._error(HTTPStatus.NOT_FOUND, "not_found")
            return
        if not self._authorized():
            self._error(HTTPStatus.UNAUTHORIZED, "unauthorized")
            return
        try:
            spec = self._read_json()
            run = self.manager.submit(spec)
        except (ValueError, json.JSONDecodeError) as exc:
            self._error(HTTPStatus.BAD_REQUEST, str(exc))
            return
        self._json(
            HTTPStatus.ACCEPTED,
            {"ok": True, "run_id": run.run_id, "runId": run.run_id, "status": run.status},
        )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="ZEROINBOX asynchronous HTTP service")
    parser.add_argument("--host", default=os.environ.get("ZEROINBOX_SERVICE_HOST", "0.0.0.0"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("ZEROINBOX_SERVICE_PORT", "8080")))
    parser.add_argument("--report-dir", default=os.environ.get("ZEROINBOX_REPORTS_DIR", ""))
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    manager = RunManager(Path(args.report_dir) if args.report_dir else None)
    handler = type("ConfiguredServiceHandler", (ServiceHandler,), {})
    handler.manager = manager
    handler.service_key = os.environ.get("ZEROINBOX_SERVICE_KEY", "")
    server = ThreadingHTTPServer((args.host, args.port), handler)

    def stop(_signum: int, _frame: Any) -> None:
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    try:
        server.serve_forever(poll_interval=0.5)
    finally:
        server.server_close()
        manager.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
