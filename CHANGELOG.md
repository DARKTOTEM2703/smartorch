# Changelog

All notable changes to SmartOrch are documented here.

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
