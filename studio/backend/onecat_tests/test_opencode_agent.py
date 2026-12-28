# SPDX-License-Identifier: LicenseRef-1Cat-Community-1.0
from __future__ import annotations

import json

import pytest

from onecat.agent import engines, opencode_runtime, tasks


def test_opencode_is_default_engine_adapter():
    assert engines.adapter().name == "opencode"
    assert engines.adapter("opencode").name == "opencode"
    assert engines.adapter("opencode").version == opencode_runtime.VERSION
    assert isinstance(engines.adapter("opencode").create_run(
        {"id": "t", "items": [], "project_id": "p"}, {"id": "p", "name": "Demo"}, "hi"
    ), tasks.OpenCodeRun)


def test_opencode_info_reports_missing_runtime(monkeypatch):
    monkeypatch.setattr(opencode_runtime, "_resolve_binary", lambda: (None, None))
    info = opencode_runtime.info()
    assert info["engine"] == "opencode"
    assert info["installed"] is False
    assert info["ready"] is False
    assert info["protocol"] == "acp-v1-stdio"
    assert info["error"]


def test_opencode_runtime_prepare_wires_active_model(tmp_path, monkeypatch):
    monkeypatch.setenv("ONECAT_STUDIO_HOME", str(tmp_path))
    fake_bin = tmp_path / "opencode"
    fake_bin.write_text("#!/bin/sh\n")
    monkeypatch.setattr(opencode_runtime, "_resolve_binary", lambda: (str(fake_bin), opencode_runtime.VERSION))

    project = {"id": "proj-1", "name": "Demo"}
    task = {
        "id": "task-1",
        "model": "inkling-2-mini",
        "context_window": 131072,
        "permission": "danger-full-access",
        "execution_permission": "danger-full-access",
        "mode": "default",
    }
    cmd, env, token, workspace = opencode_runtime.prepare(project, task)
    try:
        assert cmd == [str(fake_bin), "acp"]
        assert env["OPENCODE_DISABLE_AUTOUPDATE"] == "1"
        assert env["HOME"].endswith("/opencode/home")
        config = json.loads(env["OPENCODE_CONFIG_CONTENT"])
        assert config["model"] == "onecat-local/inkling-2-mini"
        assert config["small_model"] == "onecat-local/inkling-2-mini"
        provider = config["provider"]["onecat-local"]
        assert provider["npm"] == "@ai-sdk/openai-compatible"
        assert provider["options"]["baseURL"].endswith("/internal/agent/v1")
        assert provider["options"]["apiKey"] == token
        model = provider["models"]["inkling-2-mini"]
        assert model["limit"] == {"context": 131072, "output": 131072}
        assert model["modalities"]["input"] == ["text"]
        assert "permission" not in config
        assert workspace.is_dir()

        ctx = opencode_runtime.model_context(token)
        assert ctx is not None
        assert ctx["engine"] == "opencode"
        assert ctx["task_id"] == "task-1"
        assert ctx["project_id"] == "proj-1"
    finally:
        opencode_runtime.revoke_model_token(token)
    assert opencode_runtime.model_context(token) is None


def test_opencode_runtime_prepare_readonly_denies_mutating_tools(tmp_path, monkeypatch):
    monkeypatch.setenv("ONECAT_STUDIO_HOME", str(tmp_path))
    monkeypatch.setattr(opencode_runtime, "_resolve_binary", lambda: ("/usr/bin/opencode", opencode_runtime.VERSION))
    _, env, token, _ = opencode_runtime.prepare(
        {"id": "proj-ro"},
        {"id": "task-ro", "model": "m", "permission": "read-only", "execution_permission": "read-only", "mode": "default"},
    )
    try:
        config = json.loads(env["OPENCODE_CONFIG_CONTENT"])
        assert config["permission"]["edit"] == "deny"
        assert config["permission"]["bash"] == "deny"
    finally:
        opencode_runtime.revoke_model_token(token)


def test_opencode_runtime_prepare_missing_binary_raises(monkeypatch):
    monkeypatch.setattr(opencode_runtime, "_resolve_binary", lambda: (None, None))
    with pytest.raises(ValueError, match="OpenCode"):
        opencode_runtime.prepare({"id": "p"}, {"id": "t", "model": "m"})


def test_internal_agent_endpoint_accepts_opencode_token(monkeypatch):
    """Regression: internal agent auth must consult the opencode token store."""
    import httpx
    from fastapi.testclient import TestClient

    from onecat import db, proxy

    state = {"state": "ready", "port": 1234, "profile_id": "p", "launch_id": "one",
             "profile": {"name": "Local", "served_model_name": "local", "gpu_uuids": [], "max_num_seqs": 2}}
    db.put("engine", "active", state)
    record = {"id": "task-oc", "project_id": "project", "state": "running", "items": [], "approvals": [],
              "model_calls": 0, "usage": {"input_tokens": 0, "output_tokens": 0, "cached_tokens": 0,
              "missing_calls": 0, "cache_missing_calls": 0}}
    tasks.runs["task-oc"] = tasks.OpenCodeRun(record, {"id": "project"}, "test")
    token = opencode_runtime.issue_model_token(
        "task-oc", "project", None, engine_identity=proxy.instance_identity(state))
    try:
        original = httpx.AsyncClient

        async def handler(request):
            assert request.headers.get("authorization") != "Bearer " + token
            return httpx.Response(200, json={"choices": [], "usage": {"prompt_tokens": 10, "completion_tokens": 2}})

        async def empty(*args):
            return {}

        monkeypatch.setattr(proxy, "engine_metrics", empty)
        monkeypatch.setattr(proxy, "enrich", empty)
        monkeypatch.setattr(proxy.httpx, "AsyncClient",
                            lambda **kwargs: original(transport=httpx.MockTransport(handler), **kwargs))
        from onecat.app import create_app

        client = TestClient(create_app())
        data = {"model": "local", "messages": [], "stream": False}
        assert client.post("/internal/agent/v1/chat/completions", json=data).status_code == 401
        response = client.post("/internal/agent/v1/chat/completions",
                               headers={"Authorization": "Bearer " + token}, json=data)
        assert response.status_code == 200
        with db.connect() as conn:
            row = conn.execute("SELECT source, metrics FROM requests").fetchone()
        assert row[0] == "agent"
        assert json.loads(row[1])["agent_engine"] == "opencode"
    finally:
        opencode_runtime.revoke_model_token(token)
        tasks.runs.pop("task-oc", None)
    assert opencode_runtime.model_context(token) is None
