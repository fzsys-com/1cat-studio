# SPDX-License-Identifier: LicenseRef-1Cat-Community-1.0
"""Pinned OpenCode runtime and per-task ACP configuration.

The OpenCode source tree is the ``studio/third_party/opencode`` git submodule
(kept unmodified, pinned to the ``v2.6.7`` tag). The runnable binary is the
matching release artifact staged by ``studio/scripts/prepare-opencode.py``
into ``studio/vendor/opencode/<version>/`` (gitignored); a system ``opencode``
on PATH is used as a fallback, mirroring ``dsh_runtime``.
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import shutil
import time
from pathlib import Path

from .. import db
from ..config import state_root

VERSION = "2.6.7"
PROTOCOL = "acp-v1-stdio"
SOURCE = "https://github.com/anomalyco/opencode"
TOKEN_IDLE_S = 3600
_PROVIDER_ID = "onecat-local"
_tokens: dict[str, dict] = {}


def component_root() -> Path:
    return Path(__file__).resolve().parents[3] / "vendor/opencode" / VERSION


def _resolve_binary() -> tuple[str | None, str | None]:
    """Return (opencode_binary, detected_version) from bundled vendor or PATH."""
    bundled = component_root() / "opencode"
    if bundled.is_file() and os.access(bundled, os.X_OK):
        version = VERSION
        manifest = component_root() / "onecat-component.json"
        if manifest.is_file():
            try:
                version = str(json.loads(manifest.read_text()).get("version") or VERSION)
            except (OSError, ValueError):
                pass
        return str(bundled), version
    system = shutil.which("opencode")
    if system:
        return system, VERSION
    return None, None


def info() -> dict:
    binary, version = _resolve_binary()
    installed = bool(binary)
    error = None if installed else "OpenCode 运行时未安装，请运行 studio/scripts/prepare-opencode.py / OpenCode runtime is missing"
    return {
        "engine": "opencode",
        "name": "OpenCode",
        "version": version or VERSION,
        "runtime_version": version or VERSION,
        "protocol": PROTOCOL,
        "installed": installed,
        "ready": installed,
        "sandbox_ready": True,
        "sandbox_error": None,
        "error": error,
        "binary": binary,
        "source": SOURCE,
        "network": "full",
        "collaboration_modes": ["single", "auto"],
        "capabilities": {
            "rpc": True,
            "acp": True,
            "resume": True,
            "subagents": True,
            "progress": True,
            "batch": True,
            "native_concurrency": True,
            "full_access": True,
        },
    }


def issue_model_token(
    task_id: str,
    project_id: str,
    swarm_id: str | None = None,
    *,
    engine_identity=None,
) -> str:
    now = time.time()
    for key in list(_tokens):
        if _tokens[key]["expires_at"] <= now:
            _tokens.pop(key, None)
    token = secrets.token_urlsafe(32)
    _tokens[hashlib.sha256(token.encode()).hexdigest()] = {
        "task_id": task_id,
        "project_id": project_id,
        "swarm_id": swarm_id,
        "engine": "opencode",
        "engine_identity": engine_identity,
        "expires_at": now + TOKEN_IDLE_S,
    }
    return token


def model_context(token: str | None) -> dict | None:
    if not token:
        return None
    key = hashlib.sha256(token.encode()).hexdigest()
    context = _tokens.get(key)
    if not context:
        return None
    now = time.time()
    if context["expires_at"] <= now:
        _tokens.pop(key, None)
        return None
    context["expires_at"] = now + TOKEN_IDLE_S
    return dict(context)


def revoke_model_token(token: str | None) -> None:
    if token:
        _tokens.pop(hashlib.sha256(token.encode()).hexdigest(), None)


def _studio_internal_base_url() -> str:
    listener = db.settings()
    host = os.environ.get("ONECAT_STUDIO_LISTEN_HOST") or listener["host"]
    host = {"0.0.0.0": "127.0.0.1", "::": "::1"}.get(host, host)
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    port = os.environ.get("ONECAT_STUDIO_LISTEN_PORT", str(listener["port"]))
    return f"http://{host}:{port}/internal/agent/v1"


def prepare(project: dict, task: dict) -> tuple[list[str], dict[str, str], str, Path]:
    """Prepare command, env, scoped token, and workspace cwd for OpenCode ACP.

    The per-task model wiring is injected as ``OPENCODE_CONFIG_CONTENT`` (a
    JSON opencode config), so no config file leaks into the workspace and the
    token never persists on disk.
    """
    binary, _ = _resolve_binary()
    if not binary:
        raise ValueError("OpenCode 运行时未安装 / OpenCode runtime unavailable")

    custom_path = project.get("path")
    workspace = (
        Path(custom_path).expanduser().resolve()
        if isinstance(custom_path, str) and custom_path.strip()
        else state_root() / "agent/projects" / project["id"] / "workspace"
    )
    workspace.mkdir(parents=True, exist_ok=True)
    task_root = state_root() / "agent/tasks" / task["id"] / "opencode"
    home = task_root / "home"
    home.mkdir(parents=True, exist_ok=True, mode=0o700)

    token = issue_model_token(
        task["id"],
        project["id"],
        task.get("swarm_id"),
        engine_identity=task.get("engine_identity"),
    )
    try:
        model_id = str(task["model"])
        from .. import engine

        inst = (
            engine.find_instance(
                instance_id=task.get("engine_instance"),
                model=task.get("model"),
            )
            or engine.private_state()
        )
        raw_ctx = task.get("context_window")
        if not raw_ctx:
            raw_ctx = (
                ((inst.get("onecat_status") or {}).get("model") or {}).get("max_model_len")
                or (inst.get("profile") or {}).get("max_model_len")
            )
        context_window = int(raw_ctx or 32768)
        vision_enabled = bool((inst.get("profile") or {}).get("vision_enabled"))

        readonly = (
            task.get("execution_permission") == "read-only"
            or task.get("permission") == "read-only"
            or task.get("mode") == "plan"
        )
        selector = f"{_PROVIDER_ID}/{model_id}"
        config = {
            "$schema": "https://opencode.ai/config.json",
            "model": selector,
            "small_model": selector,
            "autoupdate": False,
            "provider": {
                _PROVIDER_ID: {
                    "npm": "@ai-sdk/openai-compatible",
                    "name": "1Cat Studio Local",
                    "options": {
                        "baseURL": _studio_internal_base_url(),
                        "apiKey": token,
                    },
                    "models": {
                        model_id: {
                            "name": model_id,
                            "limit": {"context": context_window, "output": context_window},
                            "modalities": {
                                "input": ["text", "image"] if vision_enabled else ["text"],
                                "output": ["text"],
                            },
                            "tool_call": True,
                            "reasoning": True,
                        }
                    },
                }
            },
        }
        if readonly:
            # Deny the mutating tools; ACP permission requests are rejected
            # separately by the runner as a second line of defence.
            config["permission"] = {
                "edit": "deny",
                "write": "deny",
                "bash": "deny",
                "apply_patch": "deny",
            }

        # Studio-managed memory & skills ride along as native opencode
        # ambient instructions / skill sources (see agent/memory.py).
        from .memory import injection_config

        extra = injection_config(workspace)
        for key in ("instructions", "skills"):
            merged = list(config.get(key) or [])
            for entry in extra[key]:
                if entry not in merged:
                    merged.append(entry)
            if merged:
                config[key] = merged

        env = {
            **os.environ,
            "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
            "LANG": os.environ.get("LANG", "C.UTF-8"),
            "HOME": str(home),
            "OPENCODE_CONFIG_CONTENT": json.dumps(config, ensure_ascii=False),
            "OPENCODE_DISABLE_AUTOUPDATE": "1",
            "NO_COLOR": "1",
        }
        return [binary, "acp"], env, token, workspace
    except BaseException:
        revoke_model_token(token)
        raise
