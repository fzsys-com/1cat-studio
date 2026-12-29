# SPDX-License-Identifier: LicenseRef-1Cat-Community-1.0
"""Agent memory & skills: CRUD, scope isolation, path safety, opencode injection."""

from __future__ import annotations

import json

import pytest
from fastapi import HTTPException

from onecat import db
from onecat.agent import memory, opencode_runtime, projects


@pytest.fixture
def project(state):
    record = {"id": db.uid(), "name": "Memory test"}
    db.put("agent_projects", record["id"], record)
    projects.root(record["id"]).mkdir(parents=True, exist_ok=True)
    return record


def test_global_memory_crud(client):
    client.put("/api/agent/memory/prefs", json={"content": "# Prefs\nUse Chinese."})
    listing = client.get("/api/agent/memory").json()
    assert [item["name"] for item in listing["items"]] == ["prefs"]
    entry = client.get("/api/agent/memory/prefs").json()
    assert entry["content"].startswith("# Prefs")
    client.put("/api/agent/memory/prefs", json={"content": "v2"})
    assert client.get("/api/agent/memory/prefs").json()["content"] == "v2"
    client.delete("/api/agent/memory/prefs")
    assert client.get("/api/agent/memory").json()["items"] == []
    assert client.get("/api/agent/memory/prefs").status_code == 404


def test_project_memory_is_scoped_and_isolated(client, project):
    pid = project["id"]
    client.put("/api/agent/memory/facts", params={"project": pid}, json={"content": "fact"})
    listing = client.get("/api/agent/memory", params={"project": pid}).json()
    assert listing["items"][0]["name"] == "facts"
    # Project entries never leak into the global scope, and vice versa.
    assert client.get("/api/agent/memory").json()["items"] == []
    assert (projects.root(pid) / ".agent" / "memory" / "facts.md").is_file()
    # An unknown project is a 404, not a filesystem error.
    assert client.get("/api/agent/memory", params={"project": "nope"}).status_code == 404


def test_invalid_names_rejected(client):
    # ".." cannot reach the handler through a URL (clients normalize it away);
    # it is covered by the unit-level checks below.
    for bad in (".hidden", "-lead", "x" * 81):
        assert client.put(f"/api/agent/memory/{bad}", json={"content": "x"}).status_code == 400
    with pytest.raises(HTTPException) as exc:
        memory.write_entry("memory", None, "../escape", "x")
    assert exc.value.status_code == 400
    with pytest.raises(HTTPException) as exc:
        memory.write_entry("memory", None, "a b", "x")
    assert exc.value.status_code == 400


def test_skills_crud_with_frontmatter_description(client, project):
    pid = project["id"]
    content = "---\nname: deploy\ndescription: Deploy the app safely.\n---\n\n# Steps"
    client.put("/api/agent/skills/deploy", params={"project": pid}, json={"content": content})
    listing = client.get("/api/agent/skills", params={"project": pid}).json()
    assert listing["items"][0]["description"] == "Deploy the app safely."
    assert (projects.root(pid) / ".agent" / "skills" / "deploy" / "SKILL.md").is_file()
    client.delete("/api/agent/skills/deploy", params={"project": pid})
    assert client.get("/api/agent/skills", params={"project": pid}).json()["items"] == []


def test_injection_config_lists_only_existing_dirs(client, project):
    pid = project["id"]
    ws = projects.root(pid)
    assert memory.injection_config(ws) == {"instructions": [], "skills": []}
    (memory.state_root() / "agent" / "memory").mkdir(parents=True)
    cfg = memory.injection_config(ws)
    assert cfg["instructions"] == [str(memory.state_root() / "agent" / "memory") + "/*.md"]
    assert cfg["skills"] == []
    client.put("/api/agent/skills/demo", params={"project": pid}, json={"content": "---\n---\nx"})
    cfg = memory.injection_config(ws)
    assert str(ws / ".agent" / "skills") in cfg["skills"]
    assert not any(entry.startswith(str(ws / ".agent" / "memory")) for entry in cfg["instructions"])


def test_prepare_merges_memory_and_skills_into_opencode_config(tmp_path, monkeypatch):
    monkeypatch.setenv("ONECAT_STUDIO_HOME", str(tmp_path))
    fake_bin = tmp_path / "opencode"
    fake_bin.write_text("#!/bin/sh\n")
    monkeypatch.setattr(
        opencode_runtime, "_resolve_binary", lambda: (str(fake_bin), opencode_runtime.VERSION)
    )
    pid = "proj-mem"
    ws = (tmp_path / "agent" / "projects" / pid / "workspace").resolve()
    (memory.state_root() / "agent" / "memory").mkdir(parents=True)
    (ws / ".agent" / "skills").mkdir(parents=True)
    task = {"id": "task-1", "model": "m", "permission": "default", "mode": "default"}
    _, env, _token, workspace = opencode_runtime.prepare({"id": pid, "name": "X"}, task)
    assert workspace == ws
    config = json.loads(env["OPENCODE_CONFIG_CONTENT"])
    assert config["instructions"] == [str(memory.state_root() / "agent" / "memory") + "/*.md"]
    assert config["skills"] == [str(ws / ".agent" / "skills")]


def test_prepare_without_stores_adds_nothing(tmp_path, monkeypatch, project):
    monkeypatch.setenv("ONECAT_STUDIO_HOME", str(tmp_path))
    fake_bin = tmp_path / "opencode"
    fake_bin.write_text("#!/bin/sh\n")
    monkeypatch.setattr(
        opencode_runtime, "_resolve_binary", lambda: (str(fake_bin), opencode_runtime.VERSION)
    )
    task = {"id": "task-1", "model": "m", "permission": "default", "mode": "default"}
    _, env, _token, _workspace = opencode_runtime.prepare(
        {"id": project["id"], "name": "X"}, task
    )
    config = json.loads(env["OPENCODE_CONFIG_CONTENT"])
    assert "instructions" not in config
    assert "skills" not in config