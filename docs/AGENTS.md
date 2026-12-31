# ShortsPilot Agents, Safeguards & Failure Modes

## 1. The 10 CrewAI Agents

| # | Agent | Module | Pydantic Output | Key Responsibilities & Tools |
| --- | --- | --- | --- | --- |
| 1 | **Research Agent** | `agents/research_agent.py` | `ResearchOutput` | Queries Wikipedia Search/Summary API, REST Countries API, and verified offline seeds; validates URLs; wraps all retrieved text in `<untrusted_source_data>` tags and flags injection patterns. |
| 2 | **Topic Strategist** | `agents/topic_strategist.py` | `TopicSelection` | Rotates across 5 Geography formats (`map_mystery`, `population_paradox`, `border_anomaly`, `country_comparison`, `geography_explainer`); blocks near-duplicates via cosine similarity (`< 0.82`); reads `LearningMemoryRecord`. |
| 3 | **Demo Engineer** | `agents/demo_engineer.py` | `DemoSpec` | Executes deterministic Python geographic metric verification in `sandbox_runner` (stripped env, allowlisted network, timeout); fails the run if `exit_code != 0`. |
| 4 | **Script Writer** | `agents/script_writer.py` | `ScriptDraft` | Generates 35–55s fast-paced beat scripts (`highlight_countries`, `stat_callout`) with explicit `ClaimLink` entries tied to source URLs or verified metrics. |
| 5 | **Fact Checker** | `agents/fact_checker.py` | `FactCheckReport` | Independently validates every `ClaimLink` URL, numeric claim, and narration percentage against retrieved evidence and verified sandbox stdout/metrics. |
| 6 | **Video Producer** | `agents/video_producer.py` | `VideoProductionResult` | Synthesizes audio via Piper neural TTS (with fallback), renders multi-scene 1080×1920 Natural Earth animated vector map clips (`tools/geo_visuals.py`), burns 2-line captions, and normalizes audio to -14 LUFS. |
| 7 | **Metadata Specialist** | `agents/metadata_specialist.py` | `MetadataPackage` | Produces non-clickbait title (`<=100` chars), source-attributed description, tags, and `contains_synthetic_media` disclosure. |
| 8 | **Compliance & Quality Gate** | `agents/compliance_gate.py` | `GateDecision` | Enforces `GATE_MIN_ORIGINALITY` (`0.70`), `GATE_MIN_ACCURACY` (`0.90`), `GATE_MAX_POLICY_RISK` (`0.20`), and `GATE_MIN_TECH_SCORE` (`0.85`) without ever lowering thresholds. |
| 9 | **Publisher** | `agents/publisher.py` | `PublishReceipt` | Refuses unapproved videos; enforces daily upload cap; runs `videos.list` reconciliation; uploads via `videos.insert` (`privacyStatus="private"`, `publishAt`, `containsSyntheticMedia`). |
| 10 | **Analyst** | `agents/analyst.py` | `AnalystReport` | Aggregates view counts per format, detects abnormal view drops (`< 20%` of baseline), trips `abnormal_view_drops`, and updates `LearningMemoryRecord`. |

---

## 2. Autonomy Safeguards

- **Non-Negotiable Gate Thresholds**: Thresholds live in `Settings` (`models/config.py`) and are never relaxed at runtime. Failed drafts regenerate up to `MAX_REGEN_ATTEMPTS=2` times.
- **Approved Content Buffer**: `BufferManager` maintains 2–3 pre-approved Shorts ahead; if daily generation fails after retries, the oldest approved buffered Short publishes; if the buffer is empty, the day is skipped and an immediate alert fires.
- **7 Circuit Breakers**: `global_kill_switch`, `repeated_gate_failures`, `auth_api_errors`, `copyright_policy_notices`, `abnormal_view_drops`, `quota_exhaustion`, `abnormal_token_spend`. Resettable only via authenticated `POST /breakers/{name}/reset`.
- **Prompt-Injection Defense**: `sanitize_untrusted_text()` strips control characters and injection markers, wraps web text in `<untrusted_source_data>` delimiters, blocks SSRF/metadata URLs, and the Compliance Gate blocks any leaked injection tags.
- **Sandboxed Code Execution**: `run_sandboxed_demo()` strips all secrets from `os.environ` and intercepts `socket.getaddrinfo` / `socket.create_connection` to allowlisted hosts only.

---

## 3. Failure Modes & Deterministic Handling

1. **Upstream API / Feed Down**: `gather_research_candidates()` degrades cleanly across arXiv, HN, GitHub, and offline seed candidates without crashing.
2. **Groq 429 / Quota Exhaustion**: `LiteLLMProvider` applies sliding-window RPM throttling, exponential backoff with jitter, SQLite response caching, optional fallback model, and hard per-run/per-day token caps.
3. **Demo Code Crashes or Leaks**: `DemoSpec.verified=False` halts script generation immediately and falls back to the approved buffer or skips the day.
4. **OAuth Token Expired / Revoked**: `YouTubeClient` catches `RefreshError` / HTTP 401, trips `auth_api_errors`, and dispatches a critical alert.
5. **AWS Spot Preemption**: `state_sync` pulls/pushes SQLite state cleanly and `UploadRecord` guarantees idempotency on retry.
