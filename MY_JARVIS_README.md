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

### Option C: Automated GitHub Actions Deploy
Add `GCP_PROJECT_ID`, `GCP_SA_KEY`, and `MY_JARVIS_ACCESS_TOKEN` to your GitHub repo secrets and run **Actions → Deploy My-JARVIS to Google Cloud Run**.

---

## Deploy to Cloudflare (Global Edge Gateway + Workers AI)

Deploy the Cloudflare Worker edge gateway in front of your GCP Cloud Run service (or home machine via Cloudflare Tunnel):
```bash
export CLOUDFLARE_API_TOKEN="your-cloudflare-token"
./deploy/cloudflare/deploy_cloudflare.sh --origin https://my-jarvis-xxxx-uc.a.run.app
```
- Global edge routing, A+ edge security headers, `/edge/health` probe, and optional direct `[ai]` Workers AI binding.
- Or run **Actions → Deploy My-JARVIS Edge Gateway to Cloudflare Workers** with `CLOUDFLARE_API_TOKEN`, `CLOUDFLARE_ACCOUNT_ID`, and `MY_JARVIS_ORIGIN_URL`.

---

## Run Locally

```bash
git clone https://github.com/mak1e/my-jarvis.git
cd my-jarvis
./scripts/setup_my_jarvis.sh
uv run my-jarvis serve --port 8765
```
