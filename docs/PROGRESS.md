# ShortsPilot — Execution Progress

Track progress across all phases. Update after each phase and commit with a clear message.

## Phase 0: Project Scaffolding & Planning
- [x] Initialize git repository (`main`) and `.gitignore`
- [x] Create `docs/PLAN.md` (requirements, verified API docs, Mermaid architecture, data model, costs, risks, phases)
- [x] Create `docs/PROGRESS.md`
- [x] Create `pyproject.toml`, `.env.example`, `.pre-commit-config.yaml`, and package directory skeleton
- [x] Verify `uv` / Python environment & commit Phase 0

## Phase 1: Core Models, Persistence & Safety Foundations
- [x] `models/config.py` (Pydantic Settings: timezone, times, mode, thresholds, budgets, LLM/YouTube/alert config)
- [x] `models/schemas.py` (Pydantic schemas for all 10 agents, flow state, gate results, alerts)
- [x] `models/db.py` (SQLAlchemy ORM + SQLite session + schema init)
- [x] `tools/safety.py` (prompt-injection sanitizer, circuit breakers, kill switch, audit logger, buffer manager)
- [x] `tools/alerts.py` (email + Telegram alerter + dead-man checks)
- [x] Unit tests for Phase 1 & commit

## Phase 2: LLM Provider Abstraction & Embedding Deduplication
- [x] `tools/llm_provider.py` (Groq/LiteLLM + fallback interface, 429 exponential backoff, throttling, response cache, per-run/per-day token budgets)
- [x] `tools/embedding_tools.py` (deterministic local embeddings + cosine similarity near-duplicate blocker)
- [x] Unit tests for Phase 2 & commit

## Phase 3: Deterministic Research, Sandbox Demo & Video Production Tools
- [x] `tools/research_tools.py` (arXiv, GitHub, RSS/HN fetchers with untrusted-data tagging)
- [x] `tools/sandbox_runner.py` (restricted subprocess / Docker sandbox, no secrets, allowlisted network, timeout)
- [x] `tools/screen_recorder.py` (real demo execution -> vertical 9:16 terminal/code capture)
- [x] `tools/tts_provider.py` (swappable Piper TTS + offline deterministic fallback)
- [x] `tools/stt_provider.py` (free STT caption timing + forced-alignment fallback)
- [x] `tools/media_gen.py` (optional interface, off by default)
- [x] `tools/video_tools.py` (FFmpeg + MoviePy 9:16 compositor, burned-in captions, programmatic charts/diagrams, LUFS normalization & ffprobe tech check)
- [x] Unit & integration tests for Phase 3 & commit

## Phase 4: YouTube Data API v3 Client & Headless Auth
- [x] `tools/youtube_client.py` (resumable upload, `privacyStatus="private"`, `publishAt`, `containsSyntheticMedia`, `selfDeclaredMadeForKids`, reconciliation, quota tracking, token expiry detection)
- [x] `infra/youtube_auth.py` (local headless OAuth flow helper + SSM upload)
- [x] Unit tests with mocked YouTube client & commit

## Phase 5: CrewAI Agents & Flow Orchestration
- [x] Implement all 10 agents in `agents/` (role, goal, backstory, tools, Pydantic outputs)
- [x] Implement `flows/daily_pipeline.py` (CrewAI Flow with regeneration cap=2, buffer fallback, circuit breakers, audit logging)
- [x] Integration & e2e dry-run pipeline tests & commit

## Phase 6: Private Control API & Public HF Space Dashboard
- [x] `api/app.py` (FastAPI status, buffer, audit log, kill-switch & circuit-breaker reset endpoints with auth)
- [x] `dashboard/export_summary.py` & `dashboard/app.py` (sanitized JSON exporter & Streamlit public read-only HF Space)
- [x] API & dashboard sanitization tests & commit

## Phase 7: Infrastructure, Portability & Runbooks
- [x] `infra/bootstrap_budget.py` & `infra/teardown.py`
- [x] `infra/stack.py` & `infra/app.py` (AWS CDK in Python, all resources tagged `project=shortspilot`, S3, SSM, ECR, ECS Fargate Spot, EventBridge Scheduler, CloudWatch, Lambda watchdog, SNS)
- [x] `infra/watchdog_lambda.py` & `infra/state_sync.py` (S3 sync, nightly backup, restore CLI)
- [x] `Dockerfile` (multi-arch `amd64`/`arm64`), `docker-compose.yml`, `infra/oracle/` (compose + systemd), `.github/workflows/scheduled_pipeline.yml`
- [x] `docs/MANUAL_STEPS.md`, `docs/RUNBOOK.md`, `docs/MIGRATION.md`, `docs/AGENTS.md`
- [x] CDK synthesis & infrastructure unit tests & commit

## Phase 8: Evaluations, Full Verification, Demo & Showcase
- [x] `evals/dataset.json` & `evals/run_evals.py` (regression + adversarial cases -> `evals/report.md`)
- [x] `.github/workflows/ci.yml` (ruff, mypy, pytest, evals)
- [x] `scripts/demo.py` (one-command dry-run demo generating real 9:16 MP4 + demo GIFs)
- [x] `README.md` (overview, demo GIFs, Mermaid architecture, setup, design decisions, limitations, costs)
- [x] Run full `ruff`, `mypy`, `pytest`, `evals`, & final commit

## Phase 9: Streamlit Studio & Geo Logue World-Facts Pivot
- [x] Deploy `streamlit_app.py` (ShortsPilot Studio with passcode auth, topic prompt, rollout mode guardrails, run history & circuit-breaker console)
- [x] Pivot niche cleanly to Geography / World Facts (`Geo Logue`-style formats, Wikipedia + REST Countries + verified offline seeds, `YOUTUBE_CATEGORY_ID="27"`)
- [x] Replace terminal screen recording with multi-scene animated 9:16 3D curved-Earth country extrusion (`assets/world_countries.geojson`, `tools/geo_visuals.py`, `assemble_geo_short_video()`) in `@GlobeatMaps` style (flag-patterned rising 3D towers at true proportional scale, World Bank + REST Countries + Wikipedia fetchers, Piper TTS caching & cleanly spelled speech-synced captions)
- [x] Re-verify full `ruff`, `mypy`, `pytest`, `evals`, regenerate `docs/assets/shortspilot-demo.gif` & `dashboard/summary.json`, commit & push
