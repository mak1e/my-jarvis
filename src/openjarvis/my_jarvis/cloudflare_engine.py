"""Cloudflare Workers AI OpenAI-compatible inference engine for OpenJarvis.

Connects OpenJarvis directly to Cloudflare's serverless GPU inference network
(``https://api.cloudflare.com/client/v4/accounts/<ACCOUNT_ID>/ai/v1``) using
``CLOUDFLARE_ACCOUNT_ID`` and ``CLOUDFLARE_API_TOKEN`` so users can run
Llama 3.3 70B, DeepSeek R1 Distill 32B, and Qwen 2.5 Coder on Cloudflare credits.
"""

from __future__ import annotations

import logging
import os
from typing import List

import httpx

from openjarvis.core.paths import get_config_dir
from openjarvis.core.registry import EngineRegistry
from openjarvis.engine._openai_compat import _OpenAICompatibleEngine

logger = logging.getLogger(__name__)

CLOUDFLARE_AI_DEFAULT_MODELS: List[str] = [
    "@cf/meta/llama-3.3-70b-instruct-fp8-fast",
    "@cf/deepseek-ai/deepseek-r1-distill-qwen-32b",
    "@cf/qwen/qwen2.5-coder-32b-instruct",
    "@cf/meta/llama-3.1-8b-instruct-fast",
]


def _read_env_or_file(key_name: str) -> str | None:
    val = os.environ.get(key_name, "").strip()
    if val:
        return val
    key_file = get_config_dir() / "cloud-keys.env"
    if key_file.exists():
        try:
            for raw in key_file.read_text(encoding="utf-8").splitlines():
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                if k.strip() == key_name:
                    cleaned = v.strip().strip('"').strip("'")
                    if cleaned:
                        return cleaned
        except OSError:
            pass
    return None


@EngineRegistry.register("cloudflare_ai")
class CloudflareWorkersAIEngine(_OpenAICompatibleEngine):
    """OpenJarvis engine backed by Cloudflare Workers AI OpenAI-compatible API."""

    engine_id = "cloudflare_ai"
    is_cloud = True
    _default_host = "https://api.cloudflare.com"
    _api_prefix = ""

    def __init__(
        self,
        host: str | None = None,
        *,
        account_id: str | None = None,
        api_key: str | None = None,
        timeout: float = 120.0,
    ) -> None:
        self._account_id = (
            account_id or _read_env_or_file("CLOUDFLARE_ACCOUNT_ID") or ""
        ).strip()
        resolved_key = api_key or _read_env_or_file("CLOUDFLARE_API_TOKEN")
        self._edge_bridge_url = (
            _read_env_or_file("MY_JARVIS_EDGE_AI_URL") or ""
        ).strip().rstrip("/")
        self._via_edge_bridge = False

        if host:
            resolved_host = host.rstrip("/")
        elif resolved_key and self._account_id:
            resolved_host = (
                f"https://api.cloudflare.com/client/v4/accounts/{self._account_id}/ai"
            )
        elif self._edge_bridge_url and os.environ.get("MY_JARVIS_ACCESS_TOKEN", "").strip():
            # Zero-config fallback: route through the deployed Cloudflare Worker's
            # protected /edge/ai/v1/chat/completions Workers AI binding.
            resolved_host = self._edge_bridge_url
            resolved_key = os.environ.get("MY_JARVIS_ACCESS_TOKEN", "").strip()
            self._via_edge_bridge = True
        elif self._account_id:
            resolved_host = (
                f"https://api.cloudflare.com/client/v4/accounts/{self._account_id}/ai"
            )
        else:
            resolved_host = "https://api.cloudflare.com"
        self._api_prefix = "/v1"
        super().__init__(host=resolved_host, api_key=resolved_key, timeout=timeout)

    def _resolve_model_id(self, model: str) -> str:
        if model.startswith("cloudflare/"):
            return model[len("cloudflare/") :]
        return model

    def can_serve(self, model: str) -> bool:
        if self._via_edge_bridge:
            return bool(self._api_key and self._edge_bridge_url)
        return bool(self._api_key and self._account_id)

    def health(self) -> bool:
        if self._via_edge_bridge:
            if not (self._api_key and self._edge_bridge_url):
                return False
            try:
                base_origin = self._edge_bridge_url.split("/edge/ai", 1)[0]
                resp = self._client.get(f"{base_origin}/edge/health", timeout=5.0)
                return resp.status_code == 200 and bool(
                    resp.json().get("workers_ai_bound")
                )
            except Exception:
                return False
        if not (self._api_key and self._account_id):
            return False
        try:
            resp = self._client.get(
                f"https://api.cloudflare.com/client/v4/accounts/{self._account_id}/ai/models/search",
                params={"per_page": 1},
                timeout=5.0,
            )
            return resp.status_code == 200
        except httpx.HTTPError:
            return False

    def list_models(self) -> List[str]:
        return list(CLOUDFLARE_AI_DEFAULT_MODELS)


__all__ = ["CLOUDFLARE_AI_DEFAULT_MODELS", "CloudflareWorkersAIEngine"]
