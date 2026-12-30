# Manual Steps Required from You

ShortsPilot runs locally and in CI in `MODE=dry_run` without any cloud spend or manual credentials. Before switching to live AWS cloud execution or YouTube uploads, complete the manual actions below.

---

## 1. Approve Minimal AWS Spend & Provide Alert Email (Before AWS Deployment)

### Services Outside the AWS Always Free Tier
The following services in `infra/stack.py` fall outside AWS's permanent Always Free tier and consume AWS Free Plan credits (if active) or pay-as-you-go billing:
- **Amazon ECS Fargate Spot** (0.5 vCPU, 1 GB RAM, ~10 min/day ≈ 5 hrs/mo): **~$0.07–$0.12/month**
- **Fargate Public IPv4** ($0.005/hr while running, avoids $32.40/mo NAT Gateway): **~$0.03/month**
- **Amazon ECR** (500 MB free for 12 months / Free Plan credits, then $0.10/GB-mo): **~$0.05–$0.10/month**
- *(S3, Lambda Watchdog, EventBridge Scheduler, SSM Parameter Store Standard, SNS, CloudWatch Logs <5GB, and AWS Budgets operate within Always Free / Free Tier allowances for this workload.)*

### Step 1A: Bootstrap AWS Budget First
Before deploying the CDK stack, create the `$2.00/month` budget with email alerts:
```bash
uv run python -m infra.bootstrap_budget --email YOUR_ALERT_EMAIL@example.com --limit-usd 2.00
```
Confirm the SNS / Budget notification email subscription in your inbox.

---

## 2. Create API Keys (Free Tiers)

1. **Groq API Key (Free Tier)**:
   - Sign in at [console.groq.com](https://console.groq.com) and create an API key.
   - Store locally in `.env` (`GROQ_API_KEY=...`) or push encrypted to AWS SSM Parameter Store:
     ```bash
     aws ssm put-parameter --name /shortspilot/groq_api_key --type SecureString --value "YOUR_KEY" --tags Key=project,Value=shortspilot
     ```
2. **Optional Alerts (Telegram or SMTP)**:
   - For Telegram: message `@BotFather` to get `TELEGRAM_BOT_TOKEN` and retrieve `TELEGRAM_CHAT_ID`.

---

## 3. Authorize YouTube Data API v3 OAuth (Browser Required)

1. In [Google Cloud Console](https://console.cloud.google.com/), create or select a project and enable **YouTube Data API v3**.
2. Configure **OAuth consent screen**:
   - Choose **External** (or Internal for Workspace).
   - **CRITICAL**: Click **Publish App** to move Publishing Status from **Testing** to **In production** *before* authorizing. Under Google's OAuth 2.0 policy, projects left in `Testing` expire refresh tokens every **7 days**.
   - Add scopes: `https://www.googleapis.com/auth/youtube.upload` and `https://www.googleapis.com/auth/youtube.readonly`.
3. Create **OAuth Client ID** -> **Desktop app** -> download JSON to `./secrets/client_secrets.json` (never commit!).
4. Run the headless OAuth helper on your laptop:
   ```bash
   uv run python -m infra.youtube_auth --push-ssm
   ```
   (Approve the browser consent screen—click *Advanced -> Continue* if unverified personal app.)

---

## 4. Rollout Checklist Before Switching `MODE`

Stay on `MODE=dry_run` by default. When ready to progress:
1. **Week of Reviewed Dry Runs**: Inspect 7 days of generated 9:16 MP4s, `evals/report.md`, and `dashboard/summary.json`.
2. **Test Channel First (`MODE=private_upload`)**: Upload private videos (`privacyStatus="private"`, no `publishAt`) to a dedicated test YouTube channel and verify metadata, captions, loudness, and synthetic-media disclosure in YouTube Studio.
3. **OAuth in Production Status**: Confirm refresh token survives >7 days without re-auth.
4. **Budgets & Dead-Man Alerts Verified**: Confirm AWS Budget email, SNS topic, and Telegram/SMTP alerts deliver cleanly.
5. **Switch to `MODE=live`** only after explicit approval.
