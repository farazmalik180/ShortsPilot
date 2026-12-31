# ShortsPilot — Architecture & Implementation Plan

## 1. Overview & Requirements

**ShortsPilot** is a fully autonomous multi-agent system built with **CrewAI Flows** that researches world-fact & geography topics, verifies facts in a sandbox, produces animated 9:16 vector-map Shorts, quality-checks, and publishes **one YouTube Short per day** at `19:00` in a configurable IANA timezone (default `Asia/Karachi`).

### Functional Requirements
1. **Autonomous Daily Pipeline** (`PIPELINE_TIME=14:00`, `PUBLISH_TIME=19:00`, `TIMEZONE=Asia/Karachi`):
   - **Research Agent**: retrieves fresh geography and world-fact stories from Wikipedia, REST Countries, and verified offline seeds with provenance URLs.
   - **Topic Strategist**: selects topic & rotates formats (`map_mystery`, `population_paradox`, `border_anomaly`, `country_comparison`, `geography_explainer`), blocks near-duplicates via embedding similarity against all historical videos, and incorporates Analyst feedback.
   - **Demo Engineer**: runs deterministic Python statistical & geographic verification in an isolated sandbox (restricted subprocess, zero secrets, allowlisted network) and fails the run if verification fails. Never fabricates results.
   - **Script Writer**: writes a 35–55s fast-paced Shorts script with beat-level `highlight_countries` and `stat_callout` where every factual claim links to a retrieved source URL or verified metric.
   - **Fact Checker**: independently verifies every claim against its cited source/artifact; rejects unsupported claims.
   - **Video Producer**: deterministically assembles a 9:16 (1080×1920) vertical MP4 with animated dark-mode Natural Earth vector maps (`tools/geo_visuals.py`), FFmpeg `zoompan`, Piper neural TTS, burned-in captions, and optional comparison bar charts.
   - **Metadata Specialist**: generates honest, non-clickbait title (<=100 chars), description with source links, and tags.
   - **Compliance & Quality Gate**: scores originality, factual accuracy, YouTube policy risk (inauthentic content, misleading metadata, copyright, synthetic-content disclosure), and technical quality (duration 20–60s, 1080×1920, -14 LUFS loudness bounds, caption sync). Enforces config thresholds; never lowers thresholds.
   - **Publisher**: idempotently uploads via official YouTube Data API v3 (`videos.insert` resumable upload) according to `MODE` (`dry_run` | `private_upload` | `live`), setting `status.privacyStatus="private"`, `status.publishAt` (next 19:00 in configured TZ), `status.selfDeclaredMadeForKids=false`, and `status.containsSyntheticMedia` where applicable, reconciling state with `videos.list`.
   - **Analyst**: fetches YouTube channel/video metrics, analyzes format/hook/topic performance, and updates learning memory for the Strategist.
2. **Autonomy Safeguards & Circuit Breakers**:
   - Hard quality gate enforcement; max 2 regeneration attempts per run, then skip and log.
   - **Content buffer**: maintain 2–3 gate-approved videos ahead; if today's generation fails, publish the next buffered approved video; if buffer is empty, skip the day and alert.
   - **Circuit breakers** auto-pause publishing on: repeated gate failures, auth/API errors, copyright/policy notices, abnormal view drops, quota exhaustion, or abnormal token spend. Resumable only via authenticated kill-switch API/CLI.
   - Daily caps on uploads and LLM tokens/spend; global kill switch; full SQLite audit log.
   - **Prompt-injection defense**: retrieved web text is wrapped/sanitized as untrusted data, URL-validated, least-privilege tools, sandboxed code execution.
   - **Dead-man switch**: lightweight watchdog alerts if nothing is scheduled by `17:00` or scheduled video is not public by `19:10` (in live mode), plus daily summaries via email/Telegram.
3. **Deployment & Portability**:
   - **AWS Primary**: AWS CDK (Python), Budget + alerts created before any resource, all resources tagged `project=shortspilot`, EventBridge Scheduler -> ECS Fargate Spot (public subnet, no NAT Gateway, no ALB), S3 state sync (versioned + nightly backups + restore script), SSM Parameter Store (SecureString), CloudWatch Logs (14-day retention), Lambda dead-man watchdog, SNS alerts.
   - **Hugging Face Space**: Public read-only Streamlit dashboard reading **only** a sanitized JSON summary (zero secrets/admin actions).
   - **Private Control Plane**: FastAPI status & kill-switch API (localhost / bearer-token authenticated only).
   - **Portability**: Multi-arch Docker (`linux/amd64`, `linux/arm64`), `docker-compose.yml` + `systemd` timer for Oracle Cloud Always Free ARM VM, and GitHub Actions scheduled workflow.

---

## 2. Verified External API & Documentation Notes (Checked Dec 2026)

1. **YouTube Data API v3 (`videos.insert`, `determine_quota_cost`, `videos` resource)**:
   - **Quota Bucket Change**: Contrary to legacy guides citing 1,600 units out of 10,000, current Google documentation specifies that `videos.insert` uses a **dedicated Video Uploads quota bucket** at **1 unit per call** with a default limit of **100 uploads/day** (and 100/min), separate from the 10,000-unit general pool.
   - **Unverified Project Lock Reversal (Nov 2, 2026)**: Google reversed the July 28, 2020 restriction; unverified API projects are no longer forced into `private` viewing mode. However, omitting `status.privacyStatus` defaults to `public`, so ShortsPilot **always** passes `status.privacyStatus="private"` explicitly alongside `status.publishAt` (ISO 8601 UTC timestamp).
   - **`status.containsSyntheticMedia`**: Boolean field in `status` on `videos.insert`/`videos.update` (echoed in write responses, **not** returned by `videos.list`, so local DB tracks disclosed state).
   - **Shorts Eligibility**: Vertical (9:16) or square (1:1) aspect ratio up to **3 minutes** (ShortsPilot targets 30–60s; note Shorts >1 min with Content ID claims are blocked globally).
   - **OAuth Refresh Token Expiry**: OAuth consent screens in `Testing` status expire refresh tokens after **7 days** (for non-identity scopes like `youtube.upload`). Switching consent screen to `In production` and regenerating the token removes the 7-day expiry.

---

## 3. System Architecture (Mermaid)

```mermaid
flowchart TB
    subgraph Triggers["Triggers & Watchdog"]
        EBS["EventBridge Scheduler (14:00 TZ)"] --> ECS["ECS Fargate Spot Task (Multi-Arch Docker)"]
        DMW["Lambda Dead-Man Watchdog (17:00 & 19:10 TZ)"] --> SNS["SNS / Email / Telegram Alerts"]
    end

    subgraph State["AWS State & Secrets (Tagged project=shortspilot)"]
        S3["S3 Bucket (Versioned SQLite + Learning Memory + Backups)"] <-->|Start/End Sync| ECS
        SSM["SSM Parameter Store (Encrypted OAuth & API Keys)"] -->|Runtime Inject| ECS
        CW["CloudWatch Logs (14-day retention)"]
        ECS --> CW
    end

    subgraph Flow["CrewAI Flow Pipeline"]
        direction TB
        CB{"Circuit Breakers & Kill Switch"} -->|OK| R["1. Research Agent"]
        R -->|Sanitized Sources| TS["2. Topic Strategist (+ Embedding Dedup)"]
        TS --> DE["3. Demo Engineer (Sandboxed Exec + Screen Rec)"]
        DE -->|Verified Output| SW["4. Script Writer"]
        SW --> FC["5. Fact Checker"]
        FC -->|Claims Verified| VP["6. Video Producer (Piper TTS + STT + FFmpeg 9:16)"]
        VP --> MS["7. Metadata Specialist"]
        MS --> CG{"8. Compliance & Quality Gate"}
        CG -->|Fail <=2x| SW
        CG -->|Fail >2x| BUF["Use Approved Buffer / Skip & Alert"]
        CG -->|Pass| PUB["9. Publisher (MODE: dry_run / private_upload / live)"]
        PUB --> YT["YouTube Data API v3 (videos.insert)"]
        AN["10. Analyst"] -->|Metrics -> Learning Memory| TS
    end

    ECS --> Flow
    Flow -->|Sanitized JSON| HF["Hugging Face Space (Public Read-Only Dashboard)"]
    API["FastAPI Private Control API (Localhost / Auth)"] <--> State
```

---

## 4. Data Model (SQLAlchemy + SQLite)

| Table | Purpose | Key Columns |
| --- | --- | --- |
| `runs` | Pipeline execution record | `id`, `run_date`, `mode`, `status`, `started_at`, `finished_at`, `tokens_used`, `estimated_cost_usd`, `error_summary` |
| `topics` | Candidate & selected topics + embedding vector | `id`, `run_id`, `title`, `format`, `embedding_json`, `similarity_max`, `selected`, `source_urls_json` |
| `demos` | Sandboxed demo execution & recording | `id`, `run_id`, `script_code`, `exit_code`, `stdout_excerpt`, `recording_path`, `duration_sec`, `verified` |
| `videos` | Generated video metadata, paths, buffer status | `id`, `run_id`, `title`, `description`, `tags_json`, `script_text`, `video_path`, `duration_sec`, `width`, `height`, `lufs`, `buffer_status` (`generating`/`buffered`/`scheduled`/`published`/`rejected`) |
| `claims` | Claim-to-source provenance & fact-check verdict | `id`, `video_id`, `claim_text`, `source_url`, `demo_verified`, `verdict`, `rationale` |
| `gate_results` | Compliance & quality gate scores | `id`, `video_id`, `originality_score`, `accuracy_score`, `policy_risk_score`, `tech_score`, `passed`, `reasons_json` |
| `upload_records` | Idempotent YouTube upload & schedule ledger | `id`, `video_id`, `youtube_video_id`, `mode`, `privacy_status`, `publish_at`, `contains_synthetic_media`, `reconciled_status`, `uploaded_at` |
| `audit_logs` | Full immutable trace of agent decisions & costs | `id`, `run_id`, `agent_name`, `action`, `input_hash`, `output_summary`, `tokens`, `cost_usd`, `created_at` |
| `circuit_breakers` | Safety pause state & trip reason | `name`, `tripped`, `reason`, `tripped_at`, `reset_by` |
| `learning_memory` | Analyst insights consumed by Topic Strategist | `id`, `metric_window`, `best_formats_json`, `hook_insights`, `avoid_topics_json`, `updated_at` |

---

## 5. Cost Estimate & AWS Free Plan Analysis

### Services Within AWS Always Free / Free Tier
- **AWS Budgets**: Free for monitoring + alerts (first 2 action-enabled budgets free).
- **AWS Lambda (Watchdog)**: Always Free (1M requests/mo, 400k GB-sec/mo; we use ~60 invocations/mo).
- **Amazon EventBridge Scheduler**: Free Tier 14M invocations/mo (we use ~90/mo).
- **AWS SSM Parameter Store**: Free for Standard parameters (up to 10,000 parameters).
- **Amazon SNS**: Always Free (1M publishes, 1,000 email deliveries/mo).
- **Amazon CloudWatch Logs**: Always Free 5 GB/mo ingestion & archiving (14-day retention keeps us <50 MB/mo).
- **Amazon S3**: Free Tier / Free Plan credits (SQLite + backups + sanitized JSON <100 MB/mo).
- **Hugging Face Space**: Free CPU Basic tier (`$0.00/mo`).
- **Groq API**: Free tier (`$0.00/mo`, bounded by token budgets & throttling).

### Services Outside Always Free (Consume AWS Free Plan Credits or Pay-As-You-Go)
- **Amazon ECS Fargate Spot** (1 vCPU, 2 GB RAM, ~10 min/day = ~5 hrs/mo): **~$0.07–$0.12/month** (requires Free Plan credits or paid plan; not Always Free).
- **Fargate Public IPv4** ($0.005/hr while task runs, ~5 hrs/mo, avoids $32.40/mo NAT Gateway): **~$0.03/month**.
- **Amazon ECR**: 500 MB free for 12 months / credit-covered, then $0.10/GB-month (**~$0.05–$0.10/month** for a ~1 GB image).
- **Total Estimated AWS Monthly Cost**: **~$0.15–$0.30/month** (and **$0.00/month** on Oracle Cloud Always Free ARM or GitHub Actions portability targets).

---

## 6. Risks & Mitigations

| Risk | Mitigation |
| --- | --- |
| Prompt injection via scraped web/GitHub/arXiv content | Strip HTML/control chars, delimit untrusted content with explicit data tags, never pass raw web text to shell/exec, URL allowlisting. |
| Fabricated stats, quotes, or demo outputs | Demo Engineer executes real code in sandbox; Fact Checker rejects any claim without URL or verified demo stdout hash; Eval suite tests adversarial fabrication. |
| YouTube policy violation / copyright / unrequested live upload | Default `MODE=dry_run`; explicit `privacyStatus="private"`, `containsSyntheticMedia` flag, zero copyrighted audio/video, Gate blocks policy risks. |
| 7-day OAuth refresh token expiry | `docs/MANUAL_STEPS.md` instructs setting OAuth app to `In production` before generating token; expiry detector alerts immediately. |
| LLM 429 rate limits / runaway token cost | Exponential backoff + jitter, token-bucket throttling, SQLite response cache, per-run & per-day hard token caps, fallback provider interface. |
| AWS unexpected spend | AWS Budget + alerts deployed first before any resource; no NAT Gateway/ALB/always-on EC2; teardown script removes all resources. |

---

## 7. Delivery Phases

- **Phase 0**: Repo scaffold, `.gitignore`, `PLAN.md`, `PROGRESS.md`, `pyproject.toml`, `.env.example`, `.pre-commit-config.yaml`.
- **Phase 1**: Config, Pydantic schemas, SQLAlchemy DB, audit logger, safety/prompt-injection/circuit-breaker & alerts modules.
- **Phase 2**: LLM provider abstraction (Groq/LiteLLM + fallback + caching + rate-limit/budget) & local embedding similarity.
- **Phase 3**: Deterministic tools (research fetchers, sandboxed demo runner, screen recorder, Piper TTS, STT captioning, FFmpeg/MoviePy 9:16 + charts).
- **Phase 4**: YouTube Data API v3 client (`videos.insert`, `videos.list` reconciliation, quota ledger) & headless OAuth script.
- **Phase 5**: 10 CrewAI Agents & CrewAI Flow orchestration with retries, buffer, and circuit breakers.
- **Phase 6**: Private FastAPI control API & Hugging Face Space public read-only Streamlit dashboard.
- **Phase 7**: AWS CDK (Python), Budget bootstrap, Teardown, Lambda watchdog, S3 state sync/backup/restore, Multi-arch Dockerfile, Oracle ARM & GitHub Actions portability, Runbooks & Migration docs.
- **Phase 8**: Evaluation harness (regression + adversarial), unit/integration/e2e tests, CI workflow, one-command dry-run demo + GIFs, README & full docs.
