"""Extended OpenJarvis FastAPI server powering the My-JARVIS Command Center HUD.

Wraps Stanford OpenJarvis's ``create_app()`` so every native OpenJarvis endpoint
(``/v1/chat/completions``, ``/v1/models``, ``/v1/agents``, ``/health``) remains
available alongside ``/api/jarvis/*`` routes for multi-brain hot-swapping,
morning briefings, messaging channels (Telegram/Discord/Slack/Webhook), neural
speech (Kokoro/OpenAI/ElevenLabs/Whisper), MCP servers, memory, hardware, and
defensive self-auditing.

Cloud production hardening:
- Set ``MY_JARVIS_ACCESS_TOKEN`` to require Bearer token or HMAC-signed HttpOnly
  session cookie authentication on all API routes (HUD unlocks cleanly via lock screen).
- Set ``MY_JARVIS_CLOUD_MODE=true`` (default in Docker/Cloud Run) to disable local
  filesystem repo scanning and stdio subprocess MCPs while keeping Streamable HTTP
  MCPs and passive website audits enabled.
- Emits A+ HTTP security headers (HSTS, CSP, nosniff, X-Frame-Options, COOP, etc.)
  and unauthenticated ``/healthz`` / ``/api/jarvis/health`` probes for Cloud Run
  and Cloudflare edge checks.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import os
import pathlib
from typing import Any, Dict, List, Optional

from fastapi import (
    APIRouter,
    FastAPI,
    File,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
)
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.base import BaseHTTPMiddleware

from openjarvis.my_jarvis.audit import audit_local_repo, audit_website_posture
from openjarvis.my_jarvis.hardware import (
    inspect_hardware,
    recommend_models_for_hardware,
    search_huggingface_gguf,
)
from openjarvis.my_jarvis.runtime import MyJarvisRuntime
from openjarvis.server.app import create_app

logger = logging.getLogger(__name__)

STATIC_DIR = pathlib.Path(__file__).parent / "static"
_SESSION_COOKIE_NAME = "jarvis_session"


def _is_truthy(val: str | None) -> bool:
    return (val or "").strip().lower() in ("1", "true", "yes", "on")


def _session_signature(access_token: str) -> str:
    return hmac.new(
        access_token.encode("utf-8"),
        b"my-jarvis-session-v1",
        hashlib.sha256,
    ).hexdigest()


def _request_is_authenticated(request: Request, access_token: str) -> bool:
    if not access_token:
        return True
    auth_header = request.headers.get("authorization", "")
    if auth_header.lower().startswith("bearer "):
        candidate = auth_header[7:].strip()
        if hmac.compare_digest(candidate, access_token):
            return True
    token_header = request.headers.get("x-jarvis-token", "").strip()
    if token_header and hmac.compare_digest(token_header, access_token):
        return True
    cookie_val = request.cookies.get(_SESSION_COOKIE_NAME, "").strip()
    expected_sig = _session_signature(access_token)
    if cookie_val and hmac.compare_digest(cookie_val, expected_sig):
        return True
    return False


class _JarvisSecurityHeadersMiddleware(BaseHTTPMiddleware):
    """Apply A+ HTTP security response headers for cloud deployments."""

    async def dispatch(self, request: Request, call_next: Any) -> Response:
        response = await call_next(request)
        response.headers.setdefault(
            "Strict-Transport-Security",
            "max-age=31536000; includeSubDomains; preload",
        )
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; "
            "script-src 'self'; "
            "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
            "font-src 'self' https://fonts.gstatic.com; "
            "img-src 'self' data: blob:; "
            "media-src 'self' blob:; "
            "connect-src 'self'; "
            "object-src 'none'; "
            "frame-ancestors 'none'; "
            "base-uri 'self'"
        )
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault(
            "Referrer-Policy", "strict-origin-when-cross-origin"
        )
        response.headers.setdefault(
            "Permissions-Policy",
            "camera=(), geolocation=(), microphone=(self)",
        )
        response.headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
        return response


class _JarvisAccessGateMiddleware(BaseHTTPMiddleware):
    """Enforce Bearer/Cookie authentication on API routes when MY_JARVIS_ACCESS_TOKEN is set."""

    _PUBLIC_EXACT = frozenset(
        {
            "/",
            "/health",
            "/healthz",
            "/api/jarvis/health",
            "/api/jarvis/auth/status",
            "/api/jarvis/auth/login",
            "/api/jarvis/auth/logout",
            "/api/jarvis/channels/webhook/inbound",
        }
    )

    def __init__(self, app: Any, *, access_token: str) -> None:
        super().__init__(app)
        self._access_token = access_token

    async def dispatch(self, request: Request, call_next: Any) -> Response:
        if not self._access_token or request.method == "OPTIONS":
            return await call_next(request)
        path = request.url.path
        if path in self._PUBLIC_EXACT or path.startswith("/jarvis-static/"):
            return await call_next(request)
        if _request_is_authenticated(request, self._access_token):
            return await call_next(request)
        return JSONResponse(
            status_code=401,
            content={
                "detail": "Authentication required. Unlock J.A.R.V.I.S. or supply Authorization: Bearer <token>.",
                "auth_required": True,
            },
        )


# ---------------------------------------------------------------------------
# Request schemas
# ---------------------------------------------------------------------------


class AuthLoginRequest(BaseModel):
    token: str = Field(..., min_length=1, max_length=512)


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=16000)
    brain_id: Optional[str] = None
    use_tools: bool = True


class BrainSwitchRequest(BaseModel):
    target: str = Field(..., min_length=1, max_length=200)


class CustomBrainRequest(BaseModel):
    brain_id: str = Field(..., min_length=1, max_length=80)
    name: str = Field(..., min_length=1, max_length=120)
    provider: str = Field(..., min_length=1, max_length=40)
    model: str = Field(..., min_length=1, max_length=200)
    description: str = ""
    host: str = ""
    env_var: str = ""


class ProviderConfigRequest(BaseModel):
    provider: str = Field(..., min_length=1, max_length=40)
    api_key: str = ""
    host: str = ""


class MemoryAddRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=2000)
    source: str = "hud"


class SiteAuditRequest(BaseModel):
    url: str = Field(..., min_length=1, max_length=2000)


class RepoAuditRequest(BaseModel):
    path: str = Field(".", min_length=1, max_length=2000)


class PersonaUpdateRequest(BaseModel):
    persona: str = Field(..., min_length=10, max_length=4000)


class BriefingConfigRequest(BaseModel):
    city: Optional[str] = None
    include_calendar: Optional[bool] = None
    include_drive: Optional[bool] = None
    include_weather: Optional[bool] = None
    include_news: Optional[bool] = None
    schedule_cron: Optional[str] = None


class ChannelConfigRequest(BaseModel):
    channel: str = Field(..., min_length=1, max_length=40)
    token: str = ""
    extra: str = ""


class WebhookInboundRequest(BaseModel):
    sender: str = "webhook-user"
    content: str = Field(..., min_length=1, max_length=8000)
    channel_name: str = "webhook"
    secret: str = ""


class SpeechKeyRequest(BaseModel):
    provider: str = Field(..., min_length=1, max_length=40)
    api_key: str = ""


class SpeechSynthesizeRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=2000)
    backend: str = "auto"
    voice_id: str = ""
    speed: float = 1.0


class MCPServerAddRequest(BaseModel):
    server_id: str = Field(..., min_length=1, max_length=80)
    name: str = Field(..., min_length=1, max_length=120)
    transport: str = Field(..., min_length=1, max_length=20)
    url: str = ""
    token: str = ""
    command: str = ""
    args: List[str] = Field(default_factory=list)
    description: str = ""


# ---------------------------------------------------------------------------
# App Factory
# ---------------------------------------------------------------------------


def _sync_openjarvis_state(app: FastAPI, runtime: MyJarvisRuntime) -> None:
    """Keep OpenJarvis's native /v1/* state synced with the hot-swapped brain."""
    active = runtime.router.active_brain
    app.state.engine = runtime.router.get_engine_for(active)
    app.state.model = active.model
    app.state.engine_name = active.provider


def create_my_jarvis_app(
    runtime: Optional[MyJarvisRuntime] = None,
    *,
    cors_origins: Optional[List[str]] = None,
    access_token: Optional[str] = None,
    cloud_mode: Optional[bool] = None,
) -> FastAPI:
    """Create the combined OpenJarvis + My-JARVIS FastAPI application."""
    rt = runtime or MyJarvisRuntime()
    active = rt.router.active_brain
    initial_engine = rt.router.get_engine_for(active)

    resolved_token = (
        access_token
        if access_token is not None
        else os.environ.get("MY_JARVIS_ACCESS_TOKEN", "")
    ).strip()
    resolved_cloud_mode = (
        cloud_mode
        if cloud_mode is not None
        else _is_truthy(os.environ.get("MY_JARVIS_CLOUD_MODE"))
    )
    allow_stdio_mcp = not resolved_cloud_mode or _is_truthy(
        os.environ.get("MY_JARVIS_ALLOW_STDIO_MCP")
    )
    allow_local_scan = not resolved_cloud_mode or _is_truthy(
        os.environ.get("MY_JARVIS_ALLOW_LOCAL_SCAN")
    )

    env_origins = [
        o.strip()
        for o in os.environ.get("MY_JARVIS_CORS_ORIGINS", "").split(",")
        if o.strip()
    ]
    origins = (
        cors_origins
        or env_origins
        or [
            "http://localhost:8765",
            "http://127.0.0.1:8765",
            "http://localhost:8080",
            "http://127.0.0.1:8080",
            "http://localhost:8000",
            "http://127.0.0.1:8000",
            "http://localhost:5173",
            "http://127.0.0.1:5173",
        ]
    )

    app = create_app(
        engine=initial_engine,
        model=active.model,
        bus=rt.bus,
        engine_name=active.provider,
        cors_origins=origins,
    )
    app.title = "My-JARVIS (Built on Stanford OpenJarvis)"
    app.state.my_jarvis = rt
    app.state.my_jarvis_access_token = resolved_token
    app.state.my_jarvis_cloud_mode = resolved_cloud_mode

    # Apply A+ HTTP security headers and optional cloud access gate
    app.add_middleware(_JarvisSecurityHeadersMiddleware)
    if resolved_token:
        app.add_middleware(_JarvisAccessGateMiddleware, access_token=resolved_token)

    @app.on_event("shutdown")
    async def _shutdown_my_jarvis() -> None:
        rt.shutdown()

    # Cloud Run / Cloudflare edge health probe (always fast & unauthenticated)
    @app.get("/healthz", tags=["health"])
    async def healthz() -> Dict[str, Any]:
        return {
            "ok": True,
            "service": "my-jarvis",
            "cloud_mode": resolved_cloud_mode,
            "auth_enabled": bool(resolved_token),
        }

    api = APIRouter(prefix="/api/jarvis", tags=["my-jarvis"])

    @api.get("/health")
    async def api_health() -> Dict[str, Any]:
        return {
            "ok": True,
            "service": "my-jarvis",
            "cloud_mode": resolved_cloud_mode,
            "auth_enabled": bool(resolved_token),
        }

    # -- Authentication (Cloud Lock Screen & Session Cookie) ----------------

    @api.get("/auth/status")
    async def auth_status(request: Request) -> Dict[str, Any]:
        return {
            "auth_required": bool(resolved_token),
            "authenticated": _request_is_authenticated(request, resolved_token),
            "cloud_mode": resolved_cloud_mode,
        }

    @api.post("/auth/login")
    async def auth_login(
        req: AuthLoginRequest,
        request: Request,
        response: Response,
    ) -> Dict[str, Any]:
        if not resolved_token:
            return {"ok": True, "auth_required": False}
        if not hmac.compare_digest(req.token.strip(), resolved_token):
            raise HTTPException(
                status_code=401, detail="Invalid J.A.R.V.I.S. access token."
            )
        is_https = (
            request.url.scheme == "https"
            or request.headers.get("x-forwarded-proto", "").lower() == "https"
        )
        response.set_cookie(
            key=_SESSION_COOKIE_NAME,
            value=_session_signature(resolved_token),
            httponly=True,
            secure=is_https,
            samesite="strict",
            max_age=60 * 60 * 24 * 14,
            path="/",
        )
        return {"ok": True, "authenticated": True}

    @api.post("/auth/logout")
    async def auth_logout(response: Response) -> Dict[str, Any]:
        response.delete_cookie(key=_SESSION_COOKIE_NAME, path="/")
        return {"ok": True, "authenticated": False}

    # -- Core Status, Persona & Chat ----------------------------------------

    @api.get("/status")
    async def get_status() -> Dict[str, Any]:
        import openjarvis

        speech_st = rt.speech_hub.status()
        mcp_st = rt.mcp_hub.list_servers()
        return {
            "ok": True,
            "openjarvis_version": openjarvis.__version__,
            "cloud_mode": resolved_cloud_mode,
            "auth_required": bool(resolved_token),
            "active_brain": rt.router.active_brain.to_dict(),
            "active_brain_ready": rt.router.is_brain_configured(rt.router.active_brain),
            "memory_count": len(rt.list_memories()),
            "history_count": len(rt.get_history()),
            "mcp_tool_count": mcp_st["total_mcp_tools"],
            "neural_tts_ready": speech_st["neural_tts_ready"],
            "persona": rt.persona,
        }

    @api.post("/persona")
    async def update_persona(req: PersonaUpdateRequest) -> Dict[str, Any]:
        rt.persona = req.persona.strip()
        return {"ok": True, "persona": rt.persona}

    @api.get("/history")
    async def get_history() -> Dict[str, Any]:
        return {"messages": rt.get_history()}

    @api.delete("/history")
    async def clear_history() -> Dict[str, Any]:
        cleared = rt.clear_history()
        return {"ok": True, "cleared": cleared}

    @api.post("/chat")
    async def post_chat(req: ChatRequest) -> Dict[str, Any]:
        try:
            result = rt.chat(
                req.message,
                brain_id=req.brain_id,
                use_tools=req.use_tools,
            )
            _sync_openjarvis_state(app, rt)
            return result
        except Exception as exc:
            logger.exception("Unhandled error in /api/jarvis/chat")
            return JSONResponse(
                status_code=200,
                content={
                    "reply": {
                        "id": "err",
                        "role": "assistant",
                        "content": f"⚠️ Request encountered an unexpected error: `{exc}`",
                        "brain_id": rt.router.active_brain.id,
                        "model": rt.router.active_brain.model,
                        "provider": rt.router.active_brain.provider,
                        "latency_ms": 0.0,
                        "tools_used": [],
                    },
                    "active_brain": rt.router.active_brain.to_dict(),
                    "brain_switched": False,
                },
            )

    # -- Brains & Providers -------------------------------------------------

    @api.get("/brains")
    async def list_brains() -> Dict[str, Any]:
        return {
            "active_brain_id": rt.router.active_brain.id,
            "brains": rt.router.list_brains(probe_live=True),
            "providers": rt.router.get_provider_status(),
        }

    @api.post("/brains/switch")
    async def switch_brain(req: BrainSwitchRequest) -> Dict[str, Any]:
        res = rt.router.switch_brain(req.target)
        if not res.get("ok"):
            raise HTTPException(
                status_code=400, detail=res.get("error", "Invalid brain")
            )
        _sync_openjarvis_state(app, rt)
        return res

    @api.post("/brains/custom")
    async def add_custom_brain(req: CustomBrainRequest) -> Dict[str, Any]:
        try:
            bp = rt.router.add_custom_brain(
                brain_id=req.brain_id,
                name=req.name,
                provider=req.provider,
                model=req.model,
                description=req.description,
                host=req.host,
                env_var=req.env_var,
            )
            return {"ok": True, "brain": bp.to_dict()}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @api.post("/providers")
    async def configure_provider(req: ProviderConfigRequest) -> Dict[str, Any]:
        try:
            res = rt.router.configure_provider(
                provider=req.provider,
                api_key=req.api_key,
                host=req.host,
            )
            _sync_openjarvis_state(app, rt)
            return res
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    # -- Memory Vault -------------------------------------------------------

    @api.get("/memory")
    async def get_memory() -> Dict[str, Any]:
        mems = rt.list_memories()
        return {"count": len(mems), "facts": mems}

    @api.post("/memory")
    async def add_memory(req: MemoryAddRequest) -> Dict[str, Any]:
        res = rt.add_memory(req.text, source=req.source)
        if not res.get("ok"):
            raise HTTPException(
                status_code=400, detail=res.get("error", "Failed to save memory")
            )
        return res

    @api.delete("/memory/{index}")
    async def delete_memory(index: int) -> Dict[str, Any]:
        res = rt.delete_memory(index)
        if not res.get("ok"):
            raise HTTPException(
                status_code=404, detail=res.get("error", "Memory not found")
            )
        return res

    # -- Morning Briefing ---------------------------------------------------

    @api.get("/briefing")
    async def get_briefing(
        city: Optional[str] = Query(default=None),
        network: bool = Query(default=True),
    ) -> Dict[str, Any]:
        report = rt.briefing_service.generate(city=city, include_network=network)
        return {
            "config": rt.briefing_service.config.to_dict(),
            "briefing": report.to_dict(),
        }

    @api.post("/briefing/config")
    async def update_briefing_config(req: BriefingConfigRequest) -> Dict[str, Any]:
        cfg = rt.briefing_service.save_config(**req.model_dump(exclude_none=True))
        return {"ok": True, "config": cfg.to_dict()}

    # -- Messaging Channels (Telegram / Discord / Slack / Webhook) ----------

    @api.get("/channels")
    async def get_channels() -> Dict[str, Any]:
        return {
            "channels": rt.channel_manager.list_channels(),
            "activity": rt.channel_manager.get_activity(),
        }

    @api.post("/channels/configure")
    async def configure_channel(req: ChannelConfigRequest) -> Dict[str, Any]:
        try:
            return rt.channel_manager.configure_channel(
                req.channel,
                token=req.token,
                extra=req.extra,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @api.post("/channels/{channel_id}/connect")
    async def connect_channel(channel_id: str) -> Dict[str, Any]:
        try:
            return rt.channel_manager.connect(channel_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @api.post("/channels/{channel_id}/disconnect")
    async def disconnect_channel(channel_id: str) -> Dict[str, Any]:
        return rt.channel_manager.disconnect(channel_id)

    @api.post("/channels/webhook/inbound")
    async def webhook_inbound(
        req: WebhookInboundRequest,
        request: Request,
    ) -> Dict[str, Any]:
        # In cloud mode with access token enabled, require either JARVIS_WEBHOOK_SECRET or authenticated session
        if resolved_token and not _request_is_authenticated(request, resolved_token):
            from openjarvis.my_jarvis.brains import load_saved_keys

            expected_wh = load_saved_keys().get("JARVIS_WEBHOOK_SECRET", "").strip()
            if not expected_wh or not hmac.compare_digest(req.secret, expected_wh):
                raise HTTPException(
                    status_code=401,
                    detail="Webhook secret or Bearer token required in cloud mode.",
                )
        res = rt.channel_manager.handle_webhook_inbound(
            sender=req.sender,
            content=req.content,
            channel_name=req.channel_name,
            secret=req.secret,
        )
        if not res.get("ok"):
            raise HTTPException(
                status_code=int(res.get("status_code", 400)),
                detail=res.get("error", "Webhook rejected"),
            )
        _sync_openjarvis_state(app, rt)
        return res

    # -- Neural Speech (Kokoro / OpenAI / ElevenLabs / Faster-Whisper) ------

    @api.get("/speech/status")
    async def get_speech_status() -> Dict[str, Any]:
        return rt.speech_hub.status()

    @api.post("/speech/keys")
    async def configure_speech_key(req: SpeechKeyRequest) -> Dict[str, Any]:
        try:
            return rt.speech_hub.configure_key(req.provider, req.api_key)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @api.post("/speech/synthesize")
    async def synthesize_speech(req: SpeechSynthesizeRequest) -> Response:
        res = rt.speech_hub.synthesize(
            req.text,
            backend=req.backend,
            voice_id=req.voice_id,
            speed=req.speed,
        )
        if res is None:
            raise HTTPException(
                status_code=503,
                detail=(
                    "No neural TTS backend is ready. Install Kokoro (`uv sync --extra voice`) "
                    "or configure OPENAI_API_KEY / ELEVENLABS_API_KEY."
                ),
            )
        return Response(
            content=res["audio"],
            media_type=res["media_type"],
            headers={
                "X-Jarvis-TTS-Backend": str(res["backend"]),
                "X-Jarvis-TTS-Voice": str(res["voice_id"]),
            },
        )

    @api.post("/speech/transcribe")
    async def transcribe_speech(file: UploadFile = File(...)) -> Dict[str, Any]:
        raw = await file.read()
        if not raw:
            raise HTTPException(status_code=400, detail="Empty audio upload.")
        res = rt.speech_hub.transcribe(raw, filename=file.filename or "audio.webm")
        if not res.get("ok"):
            raise HTTPException(
                status_code=503, detail=res.get("error", "STT unavailable")
            )
        return res

    # -- MCP Server Hub -----------------------------------------------------

    @api.get("/mcp")
    async def get_mcp_servers() -> Dict[str, Any]:
        data = rt.mcp_hub.list_servers()
        data["stdio_allowed"] = allow_stdio_mcp
        return data

    @api.post("/mcp/servers")
    async def add_mcp_server(req: MCPServerAddRequest) -> Dict[str, Any]:
        if req.transport.strip().lower() == "stdio" and not allow_stdio_mcp:
            raise HTTPException(
                status_code=403,
                detail=(
                    "Stdio subprocess MCP servers are disabled in MY_JARVIS_CLOUD_MODE. "
                    "Use Streamable HTTP MCP servers or set MY_JARVIS_ALLOW_STDIO_MCP=true."
                ),
            )
        try:
            spec = rt.mcp_hub.add_server(
                server_id=req.server_id,
                name=req.name,
                transport=req.transport,
                url=req.url,
                token=req.token,
                command=req.command,
                args=req.args,
                description=req.description,
            )
            return {"ok": True, "server": spec.to_public_dict()}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @api.delete("/mcp/servers/{server_id}")
    async def remove_mcp_server(server_id: str) -> Dict[str, Any]:
        return rt.mcp_hub.remove_server(server_id)

    @api.post("/mcp/servers/{server_id}/connect")
    async def connect_mcp_server(server_id: str) -> Dict[str, Any]:
        try:
            return rt.mcp_hub.connect(server_id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc))

    @api.post("/mcp/servers/{server_id}/disconnect")
    async def disconnect_mcp_server(server_id: str) -> Dict[str, Any]:
        return rt.mcp_hub.disconnect(server_id)

    # -- Hardware, Hugging Face, Defensive Audits & Doctor ------------------

    @api.get("/hardware")
    async def get_hardware() -> Dict[str, Any]:
        profile = inspect_hardware(rt.router.ollama_host)
        recs = recommend_models_for_hardware(profile)
        return {
            "hardware": profile.to_dict(),
            "recommendations": [r.to_dict() for r in recs],
        }

    @api.get("/hf-models")
    async def get_hf_models(
        q: str = Query(default="abliterated", min_length=1, max_length=100),
        limit: int = Query(default=8, ge=1, le=20),
    ) -> Dict[str, Any]:
        return search_huggingface_gguf(q, limit=limit)

    @api.post("/audit/site")
    async def run_site_audit(req: SiteAuditRequest) -> Dict[str, Any]:
        report = audit_website_posture(
            req.url,
            allow_loopback=not resolved_cloud_mode,
        )
        return report.to_dict()

    @api.post("/audit/repo")
    async def run_repo_audit(req: RepoAuditRequest) -> Dict[str, Any]:
        if not allow_local_scan:
            raise HTTPException(
                status_code=403,
                detail=(
                    "Local filesystem repo scanning is disabled in MY_JARVIS_CLOUD_MODE. "
                    "Run `my-jarvis` locally or set MY_JARVIS_ALLOW_LOCAL_SCAN=true."
                ),
            )
        return audit_local_repo(req.path)

    @api.get("/doctor")
    async def run_doctor() -> Dict[str, Any]:
        return rt.run_doctor()

    app.include_router(api)

    # Mount the custom JARVIS HUD UI cleanly
    if STATIC_DIR.is_dir():
        app.mount(
            "/jarvis-static",
            StaticFiles(directory=STATIC_DIR),
            name="my-jarvis-static",
        )

        @app.get("/", include_in_schema=False)
        async def serve_hud_root() -> FileResponse:
            return FileResponse(
                STATIC_DIR / "index.html",
                headers={"Cache-Control": "no-cache, no-store, must-revalidate"},
            )

    return app


__all__ = ["create_my_jarvis_app"]
