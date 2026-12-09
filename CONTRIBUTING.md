# Contributing to agent-kit

Thank you for your interest in contributing to **agent-kit**! Whether you want to add a new tech-stack rule pack, support another AI coding agent, contribute a reusable skill, or improve the core engine, contributions of all sizes are welcome.

## Ways to Contribute

### 1. Add a Tech Stack Pack (`packs/<stack>/`) — Great First PR
1. Create a directory under `packs/<stack-name>/`:
   - `rules.md`: concise, actionable coding rules (start with a `# Title` heading).
   - `golden/`: 1–2 small, idiomatic golden reference files.
2. Register the stack in `adapters/targets.yaml` under `pack_map` (and optionally add detection markers in `scripts/sync.py`).
3. Refresh the index and fill in routing keywords:
   ```bash
   uv run python scripts/index_gen.py
   ```
4. Run tests: `uv run pytest -q`.

### 2. Add a New Agent Adapter (`adapters/targets.yaml`) — 5-Minute PR
Most modern coding agents already read `AGENTS.md` or `CLAUDE.md` natively. If an agent uses its own rules directory or entry file:
1. Add an entry under `adapters:` in `adapters/targets.yaml` (`mode: concat` for a single entry file ≤ 150 lines, or `mode: sync_dir` for a rules directory).
2. Add a row in `core/routing.md` describing the agent's strengths.
3. Update `tests/test_sync.py` to assert the generated output.

### 3. Add a Deterministic Skill (`skills/<skill-name>/`)
1. Create `skills/<skill-name>/` with `SKILL.md`, `main.py` (Python 3.10+, cross-platform `pathlib.Path`), and `test_main.py`.
2. Ensure it works on Windows, macOS, and Linux without OS-specific shell scripts.

## Local Development Setup

```bash
git clone https://github.com/TheSkyLife/agent-kit.git
cd agent-kit
uv sync
uv run python scripts/doctor.py --install-hooks
```

## Before Opening a Pull Request

Please verify all checks pass locally:

```bash
uv run pytest -q
uv run python scripts/doctor.py --check
uv run python scripts/doctor.py --check-leaks
```

### Guardrails
- **No secrets or local paths**: Never commit API keys, tokens, internal IPs, or personal paths (`/Users/<name>/...`, `C:\Users\...`, `D:\...`). Use `# leak-ignore` only for intentionally synthetic test fixtures.
- **Keep global entry lean**: `AGENTS.md` / `CLAUDE.md` must stay **≤ 150 lines**. Put detailed domain rules in `packs/`.
- **Cross-platform hygiene**: All text/code files must use **UTF-8 (no BOM)** and **LF (`\n`)** line endings.
- **Commit messages**: Follow `type(scope): summary` (e.g., `feat(packs): add go-backend rules and golden sample`).
