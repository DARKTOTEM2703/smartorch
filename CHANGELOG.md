# Changelog

All notable changes to SmartOrch are documented here.

## [Unreleased]

### Added
- **"Pensando…" colapsable en el chat**: en modo `/ask` con effort que activa thinking, el servidor emite el razonamiento como evento `thinking` (`_thought_chunks` ya no lo descarta) y la UI lo muestra como un bloque plegable `💭 Pensando · Xs` (markdown) encima de la respuesta; visible igual en la web y en el panel de VS Code (misma fuente en `media/chat`)

### Added
- **OpenCode Go provider**: `OPENCODE_GO_API_KEY`/`OPENCODE_GO_BASE_URL`/`OPENCODE_GO_MODEL` in `config.py`; seeded as provider `opencode-go` on first run (legacy `CLOUD_PROVIDER=opencode` is normalized to `opencode-go`); selectable from the web UI (catalog → "OpenCode Go") or `cloud_config.json`
- **OpenCode client headers**: all requests to `opencode.ai` send `User-Agent: smartorch/<version>` and a stable `x-opencode-session` per conversation (threaded from `conversation_id` through the agent loop); other providers also get the self-identifying UA
- **Provider catalog**: `opencode-go` entry added to `PROVIDER_CATALOG` (one-click add in the UI)
- **Unit tests** for session id normalization, OpenCode headers, env seeding, legacy migration and forced-provider selection (test_providers.py)

### Changed
- `CLOUD_PROVIDER` now accepts `auto | ollama | "<provider_id>"` (e.g. `opencode-go`); unseeded ids degrade to `auto`
- `providers.chat/chat_stream/cloud_agent_chat/cloud_agent_json` accept an optional `session_id`

---

## [2.2.0] — 2026-10-21

### Added
- **Anti-hallucination preflight**: before `edit_function`/`add_to_class`, verifies the function/class exists in the file; shows fuzzy-matched suggestions if not found (prevents wasted tool calls on hallucinated names)
- **Error pattern memory**: `learning.db` gains an `error_patterns` table; on each retry failure the error type is recorded; on success the winning fix strategy is stored; `_retry_hint()` injects known strategies for that error type
- **Speculative drafting**: in maximo effort, the 1.5b draft model generates a concrete code patch before the 14b acts — gives the main model a starting point and reduces cold-start exploration
- **5 new unit tests** for error pattern memory (33/33 pass)

---

## [2.1.0] — 2026-10-20

### Added
- **Self-critique**: draft model (1.5b) reviews solutions with task-type rubrics before delivering
- **PRM (Process Reward Model)**: on max effort bugfixes, compares candidates and picks the best
- **Structured reasoning**: per-task-type prompts force root-cause → minimal-change → verification
- **Few-shot dynamic learning**: injects similar successful examples from local SQLite history
- **ML dataset export**: JSONL Alpaca format for LoRA fine-tuning with unsloth
- **Security RAG**: HackTricks + PayloadsAllTheThings indexed locally in ChromaDB (E:\smartorch-project\rag-data\)
- **Pentest mode**: nmap, gobuster, ffuf, sqlmap, nikto tools via `--pentest` flag
- **Context bar**: live usage indicator in CLI terminal and web UI
- **Native VS Code diff**: auto-opens diff view when agent proposes file changes
- **Web tools**: web_search and web_fetch available in agent loop
- **Install wizard**: `python install.py` sets up everything in one command with auto RAM detection
- **CLI commands**: `/learn`, `/export`, `/rag-index`, `/rag-status` in REPL
- **Unit tests**: 28 tests for learning.py and critique.py (28/28 pass)

### Changed
- Default model bumped to `qwen2.5-coder:14b` (optimized for RTX 2070 8GB)
- `install.py` auto-detects RAM and recommends the best model
- `pyproject.toml` updated with full Marketplace metadata
- Extension description updated for VS Code Marketplace

### Fixed
- `[llm_start]` step label now shows `[generando]` in CLI instead of raw key
- Task type detection order: security and test now take priority over feature

---

## [2.0.0] — 2026-10-06

### Added
- Agent loop with Ollama native tool calling
- FastAPI + SSE streaming
- Context compressor (7b compress model)
- Effort levels: rápido / normal / máximo
- RAG over codebase (ChromaDB + sentence-transformers)
- VS Code extension: chat webview, project tree, diff view
- CLI REPL with slash commands
- Conversation history (SQLite)
- Experience memory per project
- Project map (AI-generated summaries per file)
- Code graph (call/import analysis)

---

## [1.0.0] — 2026-09-01

### Added
- Initial release: basic Ollama chat integration
- FastAPI server
- Simple VS Code webview
