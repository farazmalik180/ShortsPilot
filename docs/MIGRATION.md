# Portability & Cloud Migration Guide

AWS Free Plan credits expire after 6 months (or upon credit exhaustion). ShortsPilot is containerized with multi-arch Docker (`linux/amd64` and `linux/arm64`) and requires zero AWS-proprietary runtime dependencies when running locally or on another host.

---

## Option A: AWS Lambda Container (Primary Free-Tier Serverless)
- Uses `infra/stack.py` (`AWS_COMPUTE_MODE=lambda`, default): EventBridge Scheduler -> AWS Lambda Container (`2 GB`, `15 min` timeout, Always Free compute), S3 state sync, Lambda dead-man watchdog.
- Cost: **$0.00/month** inside Free Tier/credits (and ~$0.05/month for private ECR storage after 12 months / credit expiry). Zero VPC, zero NAT Gateway, zero Public IPv4 charges. Optional `AWS_COMPUTE_MODE=fargate_spot` is available if runs ever exceed 15 minutes.

---

## Option B: Oracle Cloud Always Free ARM VM (`$0.00/month`)

Oracle Cloud's Always Free tier provides up to **4 Ampere A1 ARM64 OCPUs and 24 GB RAM** permanently free.

### Migration Steps
1. Pull your latest SQLite database from S3 before tearing down AWS:
   ```bash
   uv run python -m infra.state_sync restore --date latest
   ```
2. Provision an Ubuntu ARM64 Ampere VM on Oracle Cloud and install Docker + Docker Compose.
3. Copy the repo (or pull multi-arch image from GHCR), `.env`, `./data/shortspilot.db`, and `./secrets/` to `/opt/shortspilot`.
4. Enable the systemd timer included in `infra/oracle/`:
   ```bash
   sudo cp infra/oracle/shortspilot.service /etc/systemd/system/
   sudo cp infra/oracle/shortspilot.timer /etc/systemd/system/
   sudo systemctl daemon-reload
   sudo systemctl enable --now shortspilot.timer
   ```
5. Verify timer schedule: `systemctl list-timers shortspilot.timer`.
6. Tear down AWS resources with `uv run python -m infra.teardown`.

---

## Option C: GitHub Actions Scheduled Workflow (`$0.00/month` on public repos)

1. Enable `.github/workflows/scheduled_pipeline.yml`.
2. Add repository secrets: `GROQ_API_KEY`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` (and OAuth secrets if running `private_upload` / `live`).
3. Note that GitHub Actions caches (`actions/cache`) expire after 7 days of inactivity; for persistent multi-month state, configure `S3_STATE_BUCKET` or commit sanitized `dashboard/summary.json` to a Hugging Face Space dataset.
