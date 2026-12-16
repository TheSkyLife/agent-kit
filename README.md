# agent-kit

[![CI](https://github.com/TheSkyLife/agent-kit/actions/workflows/ci.yml/badge.svg)](https://github.com/TheSkyLife/agent-kit/actions/workflows/ci.yml)
[![License: GPL v3](https://img.shields.io/badge/License-GPLv3-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](pyproject.toml)

[English](README.md) | [简体中文](README.zh-CN.md)

**A lightweight, cross-platform, cross-agent meta-repository for AI coding assistants.**
One source of truth for rules, skills, and seamless multi-agent handoff — **zero vector DB, only 2 runtime dependencies (`mcp`, `pyyaml`), zero CLI memorization**.

---

## Why agent-kit?

When working across multiple AI coding tools (Claude Code, Codex, Antigravity, DeepSeek harness, Workbuddy, Pi, Grok CLI, Hermes, MiniMax Code, Kimi Code), two problems quickly ruin productivity:
1. **Fragmented rules**: Updating a coding rule means copying files across tools and projects by hand.
2. **Context loss across tools & machines**: Switching from one agent (or laptop) to another forces you to manually re-explain architecture, progress, and filenames.

`agent-kit` solves both with a **Zero-Command + Zero-Filename** architecture:

```text
[AI Agents]  Claude Code / Codex / Antigravity / DeepSeek / Workbuddy / Pi / Grok / Hermes / MiniMax
                                   │  (Standard MCP + AGENTS.md / CLAUDE.md)
                                   ▼
[Gateway]    agent-kit MCP Server (9 tools)  +  Git Hooks (pre-commit / post-commit / post-merge)
                                   │  (Deterministic Python Compiler)
                                   ▼
[SSOT Repo]  agent-kit Git Meta-Repo (core/ + packs/ + skills/ + adapters/, local/ physically isolated)
```

### How It Compares

| Dimension | Static `AGENTS.md` | Single-Vendor Plugins | Heavy Vector-DB Memory | **agent-kit** |
| :--- | :---: | :---: | :---: | :---: |
| Cross-tool SSOT sync | Manual copy | Vendor-locked | Partial | **Auto-compiled via Git hooks** |
| Runtime dependencies | None | Tool-specific | DB + Embeddings + Daemon | **2 packages (`mcp`, `pyyaml`)** |
| Global context budget | Easily bloated | Varies | Unpredictable retrieval | **Strict ≤ 150 lines + on-demand `get_rules`** |
| Cross-tool / cross-machine handoff | None | None | Probabilistic | **Deterministic `.agent-state/` + Git sync** |
| Graceful fallback without MCP | Yes | No | No | **100% plain Markdown + CLI fallback** |

---

## 9 Built-in MCP Tools

Just talk naturally to any connected agent:

| MCP Tool | Natural Language Intent | What Happens Under the Hood |
| :--- | :--- | :--- |
| `init_project` | *"Connect this project to my framework"* | Detects tech stack, registers project, generates multi-agent entry & rules configs, with optional **`state_sync`** (`local`/`tracked`/`external`) to decide whether `.agent-state/` is committed to the project repo; defaults to `local` (single-machine private) |
| `get_handoff` | *"Continue where we left off / start blind review"* | Applies MCP view-level isolation by phase (filters `HANDOFF.md` in `ready_for_review`), returning `task_id`, `review_request_id`, `review_version`, and live evidence status |
| `save_handoff` | *(Triggered on task wrap-up / review submission)* | Atomically appends handoff under a cross-process lock (auto-archives prior handoff/review on new `task_id`); forbids setting `done` directly (use `closed_by_human` + `reason`); `ready_for_review` captures Git snapshot & verifies evidence freshness |
| `collect_evidence` | *"Run checks and collect objective evidence"* | Explicitly executes configured check commands with before/after workspace fingerprinting, writing `EVIDENCE.md` & integrity-checked `EVIDENCE.json` |
| `submit_review` | *"Submit blind review verdict"* | Allowed only in `ready_for_review`; requires matching `task_id`, `review_version`, and `review_request_id`; `approve` requires `valid` evidence; triggers `needs_human` circuit breaker past max rounds |
| `get_rules` | *"Follow our FastAPI conventions"* | Routes via lightweight `INDEX.md`, returns matching `core/` or `packs/` rules + optional `golden/` code |
| `run_on_linux` | *"Run pytest in WSL / remote Linux"* | Maps Windows/WSL paths, blocks dangerous commands, returns exit code + condensed error log |
| `record_lesson` | *"Remember this pitfall for Python projects"* | Leak-scans content, appends rule to `core/` or `packs/`, refreshes `INDEX.md`, commits & auto-syncs all projects |
| `doctor_check` | *"Check framework health"* | Verifies LF endings, `local/` git-ignore isolation, hook permissions, WSL/SSH connectivity, and sync conflicts |

> **Blind Review & Evidence Flow**: `save_handoff(task_id=..., phase="implementing")` (lock or switch `task_id` first so task archiving never clears freshly collected evidence) → `collect_evidence(checks=[...])` → `save_handoff(phase="ready_for_review")` → `get_handoff(role="auto")` → `submit_review(verdict=..., task_id=..., review_version=..., review_request_id=...)`. Evidence statuses are `valid` / `missing` / `stale` / `timeout` / `failed` / `unstable` / `unavailable` / `tampered` / `corrupted` (**only `valid` can be approved**). Boundary: blind-review isolation is enforced via **MCP response view filtering** and metadata digest verification, not OS-level filesystem sandboxing.

---

## Supported Agents & Output Paths

`sync.py` generates a minimal, non-redundant set of deterministic files (byte-for-byte idempotent, with SHA-256 drift detection so manual edits are never silently overwritten):

- **`AGENTS.md`** (≤ 150 lines): Open-standard entry natively read by **Codex, Antigravity, Workbuddy, Pi, Grok CLI, Hermes, MiniMax Code, Kimi Code**.
- **`CLAUDE.md` + `.claude/rules/`**: Native **Claude Code** entry & rules directory (also compatible with Grok CLI / Pi / Hermes / MiniMax Code).
- **`.agents/rules/`**: **Antigravity** rules directory.
- **`.codebuddy/rules/`**: **Workbuddy** rules directory.
- **DeepSeek harness**: Connects directly via MCP (`get_rules` / `get_handoff`), no extra project files needed.

---

## Quick Start (3 Minutes)

### Prerequisites
Install **Git** and **[uv](https://docs.astral.sh/uv/)**:
- **Git**: `winget install Git.Git` (Windows) · `xcode-select --install` (macOS) · `sudo apt install git` (Linux)
- **uv**:
  - Windows PowerShell: `powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"`
  - macOS / Linux: `curl -LsSf https://astral.sh/uv/install.sh | sh`

### 1. Clone & Bootstrap
```bash
git clone https://github.com/TheSkyLife/agent-kit.git
cd agent-kit
uv sync
uv run python scripts/doctor.py --init
```

`--init` automatically:
1. Creates `local/.env` from `local/.env.example` (git-ignored).
2. Installs `pre-commit` (leak scan + `INDEX.md` sync), `post-commit` (background sync), and `post-merge` (multi-machine pull sync) hooks with `chmod 755` on POSIX.
3. Prints a ready-to-paste `mcpServers` JSON snippet adapted to your machine (using the absolute `uv` path to prevent macOS GUI `ENOENT` issues).
4. Runs a full environment health check.

### 2. Mount MCP in Your Agent(s)
Paste the JSON printed by `--init` into your agent's MCP config, or for Claude Code run:
```bash
claude mcp add --scope user agent-kit -- uv --directory <path-to-agent-kit> run mcp_server/server.py
```

### 3. Verify

Restart your agent and say: **"Connect this project to my framework"** (or **"Check framework health"**).

When connecting a project, you can immediately choose the handoff state sync mode:
- **`local`** (default): `.agent-state/` is **not committed** to the project repo; only visible on this machine. Best for single-machine private development.
- **`tracked`**: `.agent-state/` is **committed with the project**; `clone`/`pull` on another machine lets any Agent call `get_handoff` to resume where you left off. Trade-off: history noise and possible merge conflicts.
- **`external`**: state stored in an external Git repo (Phase 2); requires configuring `external_state_dir` in `local/targets.override.yaml`.

Example natural language command: *"Connect this project to my framework, keep handoff state shared with the repo."* (maps to `state_sync="tracked"`)

---

## Repository Layout

```text
agent-kit/
├── mcp_server/     # FastMCP gateway (server.py) & cross-platform path bridge (path_bridge.py)
├── core/           # Universal protocols (implicit-protocol, workflow, clean-code, routing)
├── packs/          # Tech-stack rule packs + golden/ reference code samples
├── skills/         # Self-contained deterministic Python skills (Skill-as-Code)
├── adapters/       # Multi-agent compilation targets (targets.yaml)
├── hooks/          # Git hooks (pre-commit, post-commit, post-merge)
├── scripts/        # Deterministic CLI engines (sync.py, doctor.py, index_gen.py)
├── local/          # Private machine config (physically git-ignored via local/.gitignore)
├── tests/          # Cross-platform pytest suite (100+ tests)
└── INDEX.md        # Auto-maintained lightweight semantic routing index
```

---

## Contributing

Contributions are warmly welcome! Easy ways to get started:
- **Add a tech-stack pack** under `packs/<stack>/` (`rules.md` + `golden/` samples)
- **Add a new agent adapter** in `adapters/targets.yaml` (5 lines of YAML!)
- **Contribute a cross-platform skill** under `skills/<name>/`

See [CONTRIBUTING.md](CONTRIBUTING.md) for guidelines and local test commands.

## License

[GNU General Public License v3.0 (GPL-3.0)](LICENSE)
