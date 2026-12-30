# SPDX-License-Identifier: LicenseRef-1Cat-Community-1.0
"""A transient psutil failure must never silently fail a healthy engine.

2026-12-30 incident: one bad round of psutil/proc reads made Studio mark four
live engines as crashed within 0.45s; VRAM stayed allocated, the API served
503 "No model is ready" until a manual reload. Death verdicts are now
confirmed against the engine's own HTTP port before they are believed.
"""

import json
import logging
import os
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import psutil
import pytest

from onecat import db, jobs, lifecycle


class ReadyHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.path == "/v1/models":
            body = json.dumps({"data": [{"id": "test-model"}]}).encode()
        else:
            body = b"ok"
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture
def answering_port():
    server = ThreadingHTTPServer(("127.0.0.1", 0), ReadyHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_port
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def _closed_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def test_process_dead_false_while_psutil_sees_a_live_process():
    pid = os.getpid()
    data = {"pid": pid, "process_created": psutil.Process(pid).create_time(), "port": 1}
    assert jobs.process_dead(data) is False


def test_process_dead_confirmed_by_http_probe(monkeypatch, answering_port):
    # The incident regression: psutil said "dead" for live engines. A port
    # that still answers HTTP must outrank the psutil verdict.
    monkeypatch.setattr(jobs, "same_process", lambda pid, created: False)
    data = {"pid": 424242, "process_created": 1.0, "port": answering_port, "api_key": ""}
    assert jobs.process_dead(data) is False


def test_process_dead_rescue_is_logged(monkeypatch, answering_port, caplog):
    monkeypatch.setattr(jobs, "same_process", lambda pid, created: False)
    data = {"pid": 424242, "process_created": 1.0, "port": answering_port}
    with caplog.at_level(logging.WARNING, logger="onecat.jobs"):
        assert jobs.process_dead(data) is False
    assert any("treating as alive" in record.getMessage() for record in caplog.records)


def test_process_dead_when_nothing_answers(monkeypatch):
    monkeypatch.setattr(jobs, "same_process", lambda pid, created: False)
    data = {"pid": 424242, "process_created": 1.0, "port": _closed_port()}
    assert jobs.process_dead(data) is True


def test_process_dead_needs_a_pid(monkeypatch):
    monkeypatch.setattr(
        jobs, "engine_answers", lambda data: pytest.fail("must not probe without a pid")
    )
    assert jobs.process_dead({"pid": None, "process_created": 1.0, "port": 1}) is False


def test_reconcile_keeps_ready_instance_when_port_answers(monkeypatch, answering_port):
    # End-to-end shape of the incident: reconcile saw psutil "dead" for a
    # ready instance; the port still answers, so the instance must survive.
    iid = "inst-liveness"
    record = {
        "instance_id": iid,
        "job_id": "job-liveness",
        "state": "ready",
        "phase": "ready",
        "pid": 424242,
        "process_created": 1.0,
        "port": answering_port,
        "api_key": "",
        "profile": {"served_model_name": "test-model"},
        "ready_at": time.time(),
        "health_checked_at": time.time(),
    }
    db.put("engine_instances", iid, record)
    db.put("engine", "active", record)
    monkeypatch.setattr(jobs, "same_process", lambda pid, created: False)

    lifecycle._reconcile_one(record)

    stored = db.get("engine_instances", iid)
    assert stored["state"] == "ready"
    assert stored["pid"] == 424242
