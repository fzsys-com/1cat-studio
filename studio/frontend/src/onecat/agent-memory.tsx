// SPDX-License-Identifier: LicenseRef-1Cat-Community-1.0
import { useCallback, useEffect, useState } from "react";
import { Plus, Trash2 } from "lucide-react";
import { Button, Input, Textarea } from "@/onecat/ui";
import { api, mutation, useQuery } from "./api";
import { ErrorNotice, useText } from "./common";
import "./styles/agent-memory.css";

type MemoryEntry = { name: string; bytes?: number; updated?: number; description?: string };
type MemoryList = { items: MemoryEntry[]; truncated?: boolean };
type MemoryDetail = { name: string; content: string };

// Mirrors the backend whitelist (onecat/agent/memory.py NAME_RE).
const NAME_RE = /^[\w][\w-]{0,79}$/u;

const SKILL_TEMPLATE = (name: string) =>
  `---\nname: ${name}\ndescription: \n---\n\n# 用途\n\n# 步骤\n`;

export function AgentMemoryPanel({ projectId }: { projectId: string | null }) {
  const t = useText();
  const [kind, setKind] = useState<"memory" | "skills">("memory");
  const [scope, setScope] = useState<"project" | "global">(projectId ? "project" : "global");
  const [selected, setSelected] = useState<string | null>(null);
  const [detail, setDetail] = useState<string | null>(null);
  const [detailError, setDetailError] = useState("");
  const [saving, setSaving] = useState(false);
  const [notice, setNotice] = useState("");
  const [creating, setCreating] = useState(false);
  const [newName, setNewName] = useState("");

  const projectScope = scope === "project" && Boolean(projectId);
  const params = projectScope ? `?project=${encodeURIComponent(projectId as string)}` : "";
  const active = scope === "global" || Boolean(projectId);
  const list = useQuery<MemoryList>(active ? `/api/agent/${kind}${params}` : null);

  // Switching kind or scope closes whatever is open in the previous context.
  useEffect(() => {
    setSelected(null);
    setDetail(null);
    setDetailError("");
    setNotice("");
    setCreating(false);
    setNewName("");
  }, [kind, scope]);

  useEffect(() => {
    if (scope === "project" && !projectId) setScope("global");
  }, [projectId, scope]);

  const openEntry = useCallback(
    async (name: string) => {
      setSelected(name);
      setDetailError("");
      setNotice("");
      try {
        const loaded = await api<MemoryDetail>(`/api/agent/${kind}/${encodeURIComponent(name)}${params}`);
        setDetail(loaded.content);
      } catch (error) {
        setDetail(null);
        setDetailError(error instanceof Error ? error.message : String(error));
      }
    },
    [kind, params],
  );

  async function save() {
    if (!selected || detail === null) return;
    setSaving(true);
    setNotice("");
    try {
      await mutation(`/api/agent/${kind}/${encodeURIComponent(selected)}${params}`, { content: detail }, "PUT");
      setNotice(t("已保存。", "Saved."));
      list.refresh();
    } catch (error) {
      setDetailError(error instanceof Error ? error.message : String(error));
    } finally {
      setSaving(false);
    }
  }

  async function remove() {
    if (!selected) return;
    try {
      await mutation(`/api/agent/${kind}/${encodeURIComponent(selected)}${params}`, undefined, "DELETE");
      setSelected(null);
      setDetail(null);
      list.refresh();
    } catch (error) {
      setDetailError(error instanceof Error ? error.message : String(error));
    }
  }

  async function create() {
    const name = newName.trim();
    if (!NAME_RE.test(name)) return;
    try {
      await mutation(
        `/api/agent/${kind}/${encodeURIComponent(name)}${params}`,
        { content: kind === "skills" ? SKILL_TEMPLATE(name) : "" },
        "PUT",
      );
      setCreating(false);
      setNewName("");
      list.refresh();
      await openEntry(name);
    } catch (error) {
      setDetailError(error instanceof Error ? error.message : String(error));
    }
  }

  return (
    <div className="oc-agent-memory">
      <div className="oc-agent-memory-controls">
        <div className="oc-agent-memory-tabs" role="tablist" aria-label={t("记忆类型", "Memory kind")}>
          <button
            type="button"
            role="tab"
            aria-selected={kind === "memory"}
            className={kind === "memory" ? "active" : ""}
            onClick={() => setKind("memory")}
          >
            {t("记忆", "Memory")}
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={kind === "skills"}
            className={kind === "skills" ? "active" : ""}
            onClick={() => setKind("skills")}
          >
            {t("技能", "Skills")}
          </button>
        </div>
        <div className="oc-agent-memory-scope" aria-label={t("作用域", "Scope")}>
          <button
            type="button"
            disabled={!projectId}
            className={scope === "project" ? "active" : ""}
            onClick={() => setScope("project")}
            title={
              projectId
                ? t("当前项目工作区 .agent/ 目录", "Current project workspace .agent/ directory")
                : t("先选择一个项目", "Select a project first")
            }
          >
            {t("项目", "Project")}
          </button>
          <button
            type="button"
            className={scope === "global" ? "active" : ""}
            onClick={() => setScope("global")}
            title={t("Studio 全局存储，跨项目共享", "Studio global store, shared across projects")}
          >
            {t("全局", "Global")}
          </button>
        </div>
      </div>

      {list.error && (
        <ErrorNotice
          error={
            t("记忆接口不可用（新后端需要重启 Studio 服务后生效）：", "Memory API unavailable (the new backend takes effect after restarting the Studio service): ") +
            list.error
          }
        />
      )}
      {scope === "project" && !projectId && (
        <p className="oc-agent-note">{t("先选择一个项目，才能管理项目级记忆与技能。", "Select a project to manage project-level memory and skills.")}</p>
      )}

      <div className="oc-agent-memory-list">
        {list.data?.items.map((item) => (
          <button
            type="button"
            key={item.name}
            className={selected === item.name ? "active" : ""}
            onClick={() => openEntry(item.name)}
          >
            <strong>{item.name}</strong>
            {item.description && <span className="oc-agent-memory-desc">{item.description}</span>}
            {item.bytes !== undefined && (
              <time>{new Date((item.updated || 0) * 1000).toLocaleString()}</time>
            )}
          </button>
        ))}
        {active && !list.error && list.data && !list.data.items.length && (
          <p className="oc-agent-note">{t("暂无条目。", "No entries yet.")}</p>
        )}
        {list.data?.truncated && (
          <p className="oc-agent-note">{t("条目过多，仅显示前 200 个。", "Too many entries; showing the first 200.")}</p>
        )}
        <Button
          type="button"
          size="sm"
          variant="ghost"
          disabled={!active || creating}
          onClick={() => {
            setCreating(true);
            setDetailError("");
          }}
        >
          <Plus size={14} />
          {t("新建", "New")}
        </Button>
      </div>

      {creating && (
        <div className="oc-agent-memory-create">
          <Input
            autoFocus
            placeholder={t("名称：字母、数字、下划线、连字符或中文", "Name: letters, digits, underscore, hyphen or CJK")}
            value={newName}
            onChange={(event) => setNewName(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Enter") create();
            }}
          />
          <div className="oc-agent-memory-create-actions">
            <Button size="sm" disabled={!NAME_RE.test(newName.trim())} onClick={create}>
              {t("创建", "Create")}
            </Button>
            <Button
              size="sm"
              variant="ghost"
              onClick={() => {
                setCreating(false);
                setNewName("");
              }}
            >
              {t("取消", "Cancel")}
            </Button>
          </div>
        </div>
      )}

      {selected && (
        <div className="oc-agent-memory-editor">
          <div className="oc-agent-memory-editor-head">
            <strong>{selected}</strong>
            <div>
              <Button size="sm" disabled={saving} onClick={save}>
                {t("保存", "Save")}
              </Button>
              <Button size="sm" variant="ghost" onClick={remove} title={t("删除条目", "Delete entry")}>
                <Trash2 size={14} />
              </Button>
            </div>
          </div>
          {detailError && <ErrorNotice error={detailError} />}
          {detail === null ? (
            <p className="oc-agent-note">{t("无法读取条目内容。", "Could not read the entry.")}</p>
          ) : (
            <Textarea
              aria-label={t("条目内容", "Entry content")}
              rows={10}
              value={detail}
              onChange={(event) => {
                setDetail(event.target.value);
                setNotice("");
              }}
            />
          )}
          {notice && <p className="oc-agent-memory-notice">{notice}</p>}
        </div>
      )}

      <p className="oc-agent-note">
        {t(
          "项目记忆与技能存放在工作区 .agent/ 目录（随仓库走，可加入 .gitignore）；全局记忆与技能由 Studio 管理、跨项目共享。OpenCode 任务会自动把这些目录作为上下文注入。",
          "Project memory and skills live in the workspace .agent/ directory (they travel with the repo and can be gitignored); global memory and skills are managed by Studio and shared across projects. OpenCode tasks automatically receive these directories as context.",
        )}
      </p>
    </div>
    );
  }