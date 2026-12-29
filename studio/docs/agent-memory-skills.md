# Agent 记忆与技能管理（studio 工作台）

日期：2026-12-29 · 状态：已实现（后端待服务重启生效）

## 背景

studio 已整合 opencode 运行时，但 opencode 的记忆/技能能力没有落地到 studio：

- opencode 原生支持 `instructions`（ambient instructions，路径按 glob 展开，
  目录本身不匹配）与 `skills`（技能发现目录，`<name>/SKILL.md`）配置字段
  （见 `third_party/opencode/packages/schema/src/config.ts`）。
- 每任务 HOME 隔离后，`~/.config/opencode` 全局配置不可达，记忆与技能必须
  走显式配置路径。
- 用户需要在工作台直接管理 agent 的记忆与技能，而不是手工编辑文件。

## 设计

### 数据布局（全部为普通 markdown，引擎无关）

| 层级 | 位置 | 写入方 |
|---|---|---|
| 项目记忆 | `<workspace>/.agent/memory/*.md` | agent（原生文件工具）+ studio UI |
| 项目技能 | `<workspace>/.agent/skills/<name>/SKILL.md` | studio UI |
| 全局技能 | `<state_root>/agent/skills/<name>/SKILL.md` | studio UI（跨项目共享） |
| 全局记忆 | `<state_root>/agent/memory/*.md` | studio UI（agent 只读注入） |

`<workspace>` 即 `projects.root(project_id)`（自定义路径或默认工作区）。
项目层随仓库走、可 gitignore；全局层在 studio state，不受每任务 HOME 隔离影响。

### 注入（`opencode_runtime.prepare()`）

prepare 时把存在的目录合并进任务配置：

```python
config["instructions"] += [全局记忆目录/*.md, 项目记忆目录/*.md]   # 原生 ambient instructions（glob）
config["skills"]       += [全局技能目录, 项目技能目录]             # 原生技能发现 + skill 工具
```

注意：`instructions` 的路径按 glob 模式展开（opencode 的 glob 带 `nodir`，
裸目录永远匹配不到），所以记忆目录必须带 `/*.md` 后缀；`skills` 的路径则
作为目录根被递归扫描（找 `<name>/SKILL.md`），传目录本身即可。

- 只读任务照旧注入（读无碍，写已被 permission 挡在工作区内）。
- dsh/pi 备用引擎不受影响：文件就是普通 markdown，不依赖 opencode 注入。
- 不向用户仓库写 AGENTS.md —— `instructions` 是 opencode 的原生通道。

### 后端

- 新模块 `onecat/agent/memory.py`：两个 scope（project/global）× 两类
  （memory/skills）的列表/读取/upsert/删除；名称白名单 + resolve 后 confinement
  双防路径逃逸；单文件 64 KiB（技能 256 KiB）上限；原子写（tmp + replace）。
- API（复用 agent router 的 admin 认证）：
  - `GET /api/agent/memory` / `GET /api/agent/memory/{name}` / `PUT` / `DELETE`
  - `GET /api/agent/skills` / 同形 CRUD
  - 查询参数 `project=<id>` 存在即项目 scope，缺省为全局 scope。

### 前端

- 工作台 infoPanel 新增「记忆」面板（沿用 status/permissions/model 的 Modal 模式）：
  记忆/技能两个 tab，scope 切换（项目/全局），条目内联编辑、新建、删除，
  来源与更新时间标记。
- 组件 `onecat/agent-memory.tsx` + 样式 `styles/agent-memory.css`，
  数据走 `api()`/`mutation()`/`useQuery()` 现有约定。

### 测试

- `onecat_tests/test_agent_memory.py`：CRUD、scope 解析、名称/路径防护、
  大小上限、`injection_config` 目录聚合、prepare 配置合并。

## 非目标（v1）

- 向量检索/自动召回（文件注入已覆盖"常驻记忆"场景）。
- fastCRW/网络搜索增强（另行评估；opencode 配置另有 `websearch` 字段可后续研究）。
- 跨引擎（dsh/pi）注入通道。
- 记忆冲突合并、多 agent 共享写。

## 运维说明

后端改动需重启 `onecat-studio.service` 才生效（该服务承载推理引擎作业，
重启会中断在跑任务与 API —— 由用户在可控时间自行执行）。前端改动构建后
刷新即生效；新面板在后端未重启前会显示"后端未就绪"类提示。