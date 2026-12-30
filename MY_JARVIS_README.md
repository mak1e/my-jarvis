# My-JARVIS (Built on Stanford's OpenJarvis)

A custom, voice-enabled, multi-brain personal AI built directly on top of Stanford SAIL's [OpenJarvis](https://github.com/open-jarvis/OpenJarvis) (`src/openjarvis/my_jarvis/`), ready to run locally OR deploy to **Google Cloud Run (GCP credits)** and **Cloudflare Workers / Workers AI**.

## Core Capabilities Built on OpenJarvis

1. **Hot-Swappable Multi-Brain Router (`BrainRouter`)** — Switch brains mid-conversation by voice (*"Hey Jarvis, switch your brain to DeepSeek"*), `/brain <name>`, OpenJarvis tool call, or 1-click HUD card across:
   - **Local Ollama** (`qwen3:8b`, `qwen3:32b`, `deepseek-r1:8b`, or any pulled Hugging Face GGUF)
   - **Cloudflare Workers AI (`CloudflareWorkersAIEngine`)** — Serverless GPUs (`@cf/meta/llama-3.3-70b-instruct-fp8-fast`, `@cf/deepseek-ai/deepseek-r1-distill-qwen-32b`, `@cf/qwen/qwen2.5-coder-32b-instruct`) using `CLOUDFLARE_API_TOKEN` + `CLOUDFLARE_ACCOUNT_ID`
   - **Venice AI (`VeniceEngine`)** — Private / uncensored open-weight inference (`deepseek-r1-671b`, `venice-uncensored`) with `include_venice_system_prompt: false`
   - **Frontier Cloud via OpenJarvis `CloudEngine`** — Claude Opus/Sonnet 4.6, DeepSeek V4 Flash, OpenAI GPT-5 Mini, Google Gemini 2.5 Flash, OpenRouter
   - **Always-Ready Offline Core** — Runs local OpenJarvis tools immediately with zero API keys or 500 crashes
2. **Executive Morning Briefing (`MorningBriefingService`)** — Combines Google Calendar, recent Google Drive files, local weather, top Hacker News headlines, and your OpenJarvis `LocalFactStore` priorities into structured cards + a spoken script.
3. **Messaging Channels (`JarvisChannelManager`)** — Bridges OpenJarvis's Telegram, Discord, Slack, and inbound Webhook (`POST /api/jarvis/channels/webhook/inbound`) directly into `MyJarvisRuntime`.
4. **MCP Server Hub (`JarvisMCPHub`)** — Connects Stdio and Streamable HTTP MCP servers via OpenJarvis's `MCPClient` + `MCPToolProvider` and automatically injects discovered tools into `OrchestratorAgent`.
5. **Neural Voice Pipeline (`JarvisSpeechHub`)** — Browser Web Speech API (Push-to-Talk & Hands-Free *"Hey Jarvis"* wake mode) with seamless upgrade to OpenJarvis's Kokoro TTS, Faster-Whisper STT, OpenAI TTS/Whisper, ElevenLabs, and Cartesia.
6. **Hardware/VRAM Fit Advisor, Hugging Face GGUF Explorer & Defensive Self-Auditor** — Machine VRAM/RAM fit scoring, Hugging Face GGUF search (`ollama run hf.co/...`), passive HTTP security header/TLS posture grading (with SSRF guard), and local codebase hygiene scan.
7. **Cloud Production Hardening** — `MY_JARVIS_ACCESS_TOKEN` lock screen + HMAC-signed HttpOnly session cookie + Bearer auth, A+ HTTP security response headers, `MY_JARVIS_CLOUD_MODE=true` guardrails, and `/healthz` readiness probes.

---

## Deploy to Google Cloud Run (GCP Credits)

### Option A: Serverless Scale-to-Zero (Recommended — pennies/month on GCP credits)
```bash
./deploy/gcp/deploy_cloud_run.sh \
  --project YOUR_GCP_PROJECT_ID \
  --region us-central1 \
  --bucket your-unique-jarvis-memory-bucket
```
- Builds [`deploy/my_jarvis/Dockerfile`](deploy/my_jarvis/Dockerfile) via Cloud Build
- Auto-generates and stores `MY_JARVIS_ACCESS_TOKEN` in GCP Secret Manager
- Mounts GCS bucket to `/data` (`OPENJARVIS_HOME=/data`) so memory, brains, and chat history persist across restarts

### Option B: Cloud Run NVIDIA L4 GPU + Bundled Local Ollama
```bash
./deploy/gcp/deploy_cloud_run.sh \
  --project YOUR_GCP_PROJECT_ID \
  --region us-central1 \
  --gpu
```

### Option C: Automated Multi-Environment DevOps (`dev`, `uat`, `live`)
Pushing to the DevOps branches triggers [`.github/workflows/deploy-environments.yml`](.github/workflows/deploy-environments.yml) using keyless GCP Workload Identity Federation (OIDC):

| Git Branch | Environment | Public Domain | Cloud Run Service (`australia-southeast1`) | GCS Bucket |
|---|---|---|---|---|
| `dev` | Development | `https://jarvis-dev.ninearmy.com` | `my-jarvis-dev` | `gen-lang-client-0992160237-my-jarvis-dev-data` |
| `uat` | Staging / UAT | `https://jarvis-uat.ninearmy.com` | `my-jarvis-uat` | `gen-lang-client-0992160237-my-jarvis-uat-data` |
| `live` | Production | `https://jarvis.ninearmy.com` | `my-jarvis` | `gen-lang-client-0992160237-my-jarvis-data` |

---

## Deploy to Cloudflare (Global Edge Gateway + Workers AI)

Deploy any environment's Cloudflare Worker edge gateway with automatic custom domain routing and protected `/edge/ai/v1/chat/completions` Workers AI bridge:
```bash
./deploy/cloudflare/deploy_cloudflare.sh --env live --origin https://my-jarvis-xxxx-ts.a.run.app
./deploy/cloudflare/deploy_cloudflare.sh --env uat  --origin https://my-jarvis-uat-xxxx-ts.a.run.app
./deploy/cloudflare/deploy_cloudflare.sh --env dev  --origin https://my-jarvis-dev-xxxx-ts.a.run.app
```
- Global edge routing, A+ edge security headers, `/edge/health` probe, and protected `[ai]` Workers AI bridge (zero-config Llama 3.3 70B / DeepSeek-R1 32B / Qwen 2.5 Coder 32B via `MY_JARVIS_EDGE_AI_URL`).
- Add `CLOUDFLARE_API_TOKEN` to GitHub repo secrets if you also want GitHub Actions to redeploy `worker.js` changes automatically on branch push.

---

## Run Locally

```bash
git clone https://github.com/mak1e/my-jarvis.git
cd my-jarvis
./scripts/setup_my_jarvis.sh
uv run my-jarvis serve --port 8765
```
