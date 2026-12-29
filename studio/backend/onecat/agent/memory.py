# SPDX-License-Identifier: LicenseRef-1Cat-Community-1.0
"""Studio-managed agent memory and skills.

Plain markdown files in two scopes:

- project: ``<workspace>/.agent/{memory,skills}`` — travels with the repo,
  writable by the agent itself inside workspace-write permissions.
- global: ``<state_root>/agent/{memory,skills}`` — shared across projects,
  curated through the Studio UI (the agent cannot write there).

OpenCode picks both up per task through its native ``instructions`` and
``skills`` config fields (see ``opencode_runtime.prepare``); the files stay
engine-agnostic markdown for the dsh/pi fallback runtimes.
"""

from __future__ import annotations

import contextlib
import os
import re
import tempfile
from pathlib import Path

from fastapi import HTTPException

from ..config import state_root
from . import projects

MAX_MEMORY_BYTES = 64 * 1024
MAX_SKILL_BYTES = 256 * 1024
MAX_ENTRIES = 200
# Word characters (CJK included); no path separators, no leading dot/dash.
NAME_RE = re.compile(r"^[\w][\w-]{0,79}$", re.UNICODE)

KINDS = ("memory", "skills")


def _limit(kind: str) -> int:
    return MAX_SKILL_BYTES if kind == "skills" else MAX_MEMORY_BYTES


def _store(kind: str, project_id: str | None) -> Path:
    """Resolve the storage directory for a kind/scope pair."""
    if kind not in KINDS:
        raise HTTPException(400, f"Unknown entry kind: {kind}")
    if project_id:
        # projects.root raises 404 for unknown projects.
        return projects.root(project_id) / ".agent" / kind
    return state_root() / "agent" / kind


def _entry_path(kind: str, project_id: str | None, name: str) -> Path:
    if not NAME_RE.match(name or ""):
        raise HTTPException(400, "Invalid entry name / 名称不合法")
    root = _store(kind, project_id)
    if kind == "memory":
        path = root / f"{name}.md"
    else:
        path = root / name / "SKILL.md"
    # Defence in depth: names are already whitelisted; confine the resolved
    # path so a swapped-in symlink can never escape the store.
    resolved_root = root.resolve()
    if not path.resolve().is_relative_to(resolved_root):
        raise HTTPException(400, "Invalid entry name / 名称不合法")
    return path


def _describe(path: Path) -> dict:
    stat = path.stat()
    return {"bytes": stat.st_size, "updated": stat.st_mtime}


def _skill_description(skill_md: Path) -> str:
    """First ``description:`` line of the SKILL.md frontmatter, if any."""
    try:
        head = skill_md.open("r", encoding="utf-8", errors="replace").read(4096)
    except OSError:
        return ""
    in_frontmatter = head.startswith("---")
    for line in head.splitlines()[1 if in_frontmatter else 0 :]:
        if in_frontmatter and line.strip() == "---":
            break
        if line.startswith("description:"):
            return line.split(":", 1)[1].strip()[:300]
    return ""


def list_entries(kind: str, project_id: str | None) -> dict:
    root = _store(kind, project_id)
    items = []
    if root.is_dir():
        for path in sorted(root.iterdir(), key=lambda p: p.name.lower()):
            try:
                if kind == "memory":
                    if path.suffix != ".md" or not path.is_file():
                        continue
                    item = {"name": path.stem, **_describe(path)}
                else:
                    skill_md = path / "SKILL.md"
                    if not path.is_dir() or not skill_md.is_file():
                        continue
                    item = {
                        "name": path.name,
                        "description": _skill_description(skill_md),
                        **_describe(skill_md),
                    }
            except OSError:
                continue
            items.append(item)
            if len(items) >= MAX_ENTRIES:
                break
    return {"items": items, "truncated": len(items) >= MAX_ENTRIES}


def read_entry(kind: str, project_id: str | None, name: str) -> dict:
    path = _entry_path(kind, project_id, name)
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise HTTPException(404, "Entry not found / 条目不存在") from exc
    if len(data) > _limit(kind):
        raise HTTPException(413, "Entry exceeds the size limit / 条目超出大小上限")
    return {"name": name, "content": data.decode("utf-8", errors="replace")}


def write_entry(kind: str, project_id: str | None, name: str, content: str) -> dict:
    data = content.encode("utf-8")
    if len(data) > _limit(kind):
        raise HTTPException(413, "Entry exceeds the size limit / 条目超出大小上限")
    path = _entry_path(kind, project_id, name)
    path.parent.mkdir(parents=True, exist_ok=True)
    # Atomic replace: readers never see a partial entry.
    fd, temporary = tempfile.mkstemp(dir=str(path.parent), prefix=".tmp-")
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise
    return {"name": name, **_describe(path)}


def delete_entry(kind: str, project_id: str | None, name: str) -> None:
    path = _entry_path(kind, project_id, name)
    try:
        path.unlink()
    except OSError as exc:
        raise HTTPException(404, "Entry not found / 条目不存在") from exc
    if kind == "skills":
        skill_dir = path.parent
        try:
            # Remove the skill directory only when nothing else lives in it.
            next(skill_dir.iterdir())
        except StopIteration:
            with contextlib.suppress(OSError):
                skill_dir.rmdir()
        except OSError:
            pass


def injection_config(workspace: Path) -> dict:
    """Sources OpenCode should receive as instructions/skills for a task.

    Only existing directories are returned, so an empty store stays silent.
    Memory directories are passed as ``<dir>/*.md`` globs: opencode expands
    configured instruction paths as glob patterns (directories themselves are
    never matched), while skill paths are scanned as directory roots.
    """
    instructions: list[str] = []
    skills: list[str] = []
    for root in (state_root() / "agent", Path(workspace) / ".agent"):
        memory = root / "memory"
        if memory.is_dir():
            instructions.append(str(memory) + "/*.md")
        skill_dir = root / "skills"
        if skill_dir.is_dir():
            skills.append(str(skill_dir))
    return {"instructions": instructions, "skills": skills}