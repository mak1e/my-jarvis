/**
 * My-JARVIS Global Edge Gateway (Cloudflare Worker)
 *
 * Sits cleanly on Cloudflare's global edge in front of your GCP Cloud Run
 * My-JARVIS deployment (or home Ollama server via Cloudflare Tunnel):
 * - Enforces A+ security headers at the edge
 * - Exposes instant edge health probe at /edge/health
 * - Optional direct Cloudflare Workers AI quick-inference at /edge/ai when [ai] binding is enabled
 * - Proxies HUD, /api/jarvis/*, and /v1/* seamlessly with full streaming & HttpOnly cookie pass-through
 */

const EDGE_SECURITY_HEADERS = {
  "Strict-Transport-Security": "max-age=31536000; includeSubDomains; preload",
  "X-Content-Type-Options": "nosniff",
  "X-Frame-Options": "DENY",
  "Referrer-Policy": "strict-origin-when-cross-origin",
  "Permissions-Policy": "camera=(), geolocation=(), microphone=(self)",
  "Cross-Origin-Opener-Policy": "same-origin",
  "X-Jarvis-Edge": "cloudflare-worker",
};

function withEdgeHeaders(resp, envName = "live") {
  const headers = new Headers(resp.headers);
  for (const [k, v] of Object.entries(EDGE_SECURITY_HEADERS)) {
    if (!headers.has(k)) headers.set(k, v);
  }
  headers.set("X-Jarvis-Env", envName);
  return new Response(resp.body, {
    status: resp.status,
    statusText: resp.statusText,
    headers,
  });
}

function timingSafeBearerMatch(authHeader, expectedSecret) {
  if (!expectedSecret) return false;
  const expected = `Bearer ${expectedSecret}`;
  const enc = new TextEncoder();
  const a = enc.encode(authHeader || "");
  const b = enc.encode(expected);
  if (a.byteLength !== b.byteLength) return false;
  return crypto.subtle.timingSafeEqual(a, b);
}

function extractWorkersAIText(result) {
  if (typeof result === "string") return result;
  if (!result || typeof result !== "object") return "";
  if (typeof result.response === "string") return result.response;
  if (Array.isArray(result.choices) && result.choices[0]?.message?.content) {
    return String(result.choices[0].message.content);
  }
  if (result.result && typeof result.result.response === "string") {
    return result.result.response;
  }
  return JSON.stringify(result);
}

function renderSetupLanding(url, envName) {
  const html = `<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width,initial-scale=1" />
  <title>My-JARVIS Edge Gateway (${envName}) — Ready</title>
  <style>
    body{margin:0;min-height:100vh;display:grid;place-items:center;background:#080b10;color:#eef2f7;font-family:system-ui,-apple-system,sans-serif;padding:24px}
    .card{max-width:560px;background:#101620;border:1px solid rgba(148,163,184,.18);border-radius:14px;padding:28px;line-height:1.6}
    h1{margin:0 0 8px;font-size:22px;letter-spacing:-.02em}
    code,pre{font-family:ui-monospace,SFMono-Regular,monospace;background:#0a0e14;padding:2px 6px;border-radius:5px;color:#38bdf8}
    pre{padding:12px;overflow:auto;border:1px solid rgba(148,163,184,.14)}
    .tag{display:inline-block;font-size:11px;font-family:ui-monospace,monospace;padding:3px 8px;border-radius:4px;background:rgba(16,185,129,.15);color:#10b981;margin-bottom:12px}
  </style>
</head>
<body>
  <div class="card">
    <div class="tag">CLOUDFLARE EDGE ONLINE · ${envName.toUpperCase()}</div>
    <h1>J.A.R.V.I.S. Edge Gateway Ready</h1>
    <p>Your Cloudflare Worker is live at <code>${url.origin}</code>. Connect your GCP Cloud Run (or Cloudflare Tunnel) backend by setting <code>ORIGIN_URL</code>:</p>
    <pre>cd deploy/cloudflare
npx wrangler secret put ORIGIN_URL
# Paste your Cloud Run URL, e.g. https://my-jarvis-xxxx-ts.a.run.app</pre>
    <p>Health probe: <code>${url.origin}/edge/health</code></p>
  </div>
</body>
</html>`;
  return withEdgeHeaders(
    new Response(html, {
      status: 200,
      headers: { "Content-Type": "text/html; charset=utf-8" },
    }),
    envName
  );
}

async function handleEdgeAI(request, env, envName, isOpenAICompat) {
  if (!env.AI) {
    return withEdgeHeaders(
      Response.json(
        { ok: false, error: "Enable [ai] binding in wrangler.toml to use edge Workers AI." },
        { status: 503 }
      ),
      envName
    );
  }
  if (!env.MY_JARVIS_ACCESS_TOKEN) {
    return withEdgeHeaders(
      Response.json(
        { ok: false, error: "Set MY_JARVIS_ACCESS_TOKEN Worker secret to enable /edge/ai." },
        { status: 503 }
      ),
      envName
    );
  }
  const auth = request.headers.get("authorization") || "";
  if (!timingSafeBearerMatch(auth, env.MY_JARVIS_ACCESS_TOKEN)) {
    return withEdgeHeaders(
      Response.json({ ok: false, error: "Unauthorized" }, { status: 401 }),
      envName
    );
  }

  const body = await request.json().catch(() => ({}));
  const model = body.model || "@cf/meta/llama-3.3-70b-instruct-fp8-fast";
  const messages = Array.isArray(body.messages) && body.messages.length
    ? body.messages.map((m) => ({
        role: String(m.role || "user"),
        content: typeof m.content === "string" ? m.content : JSON.stringify(m.content || ""),
      }))
    : [
        { role: "system", content: "You are J.A.R.V.I.S., a concise personal AI assistant." },
        { role: "user", content: String(body.prompt || "Status report.") },
      ];
  const aiInput = {
    messages,
    max_tokens: Number(body.max_tokens) || 1024,
  };
  if (typeof body.temperature === "number") {
    aiInput.temperature = body.temperature;
  }

  try {
    const result = await env.AI.run(model, aiInput);
    if (!isOpenAICompat) {
      return withEdgeHeaders(Response.json({ ok: true, model, result }), envName);
    }

    const content = extractWorkersAIText(result);
    const usage = result?.usage || {
      prompt_tokens: 0,
      completion_tokens: Math.max(1, Math.ceil(content.length / 4)),
      total_tokens: Math.max(1, Math.ceil(content.length / 4)),
    };
    const created = Math.floor(Date.now() / 1000);
    const id = `cfai-${crypto.randomUUID()}`;

    if (body.stream === true) {
      const chunk = JSON.stringify({
        id,
        object: "chat.completion.chunk",
        created,
        model,
        choices: [{ index: 0, delta: { role: "assistant", content }, finish_reason: "stop" }],
      });
      const sse = `data: ${chunk}\n\ndata: [DONE]\n\n`;
      return withEdgeHeaders(
        new Response(sse, {
          status: 200,
          headers: {
            "Content-Type": "text/event-stream; charset=utf-8",
            "Cache-Control": "no-cache",
          },
        }),
        envName
      );
    }

    return withEdgeHeaders(
      Response.json({
        id,
        object: "chat.completion",
        created,
        model,
        choices: [
          {
            index: 0,
            message: { role: "assistant", content },
            finish_reason: "stop",
          },
        ],
        usage,
      }),
      envName
    );
  } catch (err) {
    return withEdgeHeaders(
      Response.json(
        { error: { message: `Cloudflare Workers AI error: ${String(err)}`, type: "edge_ai_error" } },
        { status: 502 }
      ),
      envName
    );
  }
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const envName = (env.EDGE_ENVIRONMENT || "live").trim();

    // 1. Instant edge liveness probe
    if (url.pathname === "/edge/health") {
      return withEdgeHeaders(
        Response.json({
          ok: true,
          edge: "cloudflare-workers",
          environment: envName,
          hostname: url.hostname,
          origin_configured: Boolean((env.ORIGIN_URL || "").trim()),
          workers_ai_bound: Boolean(env.AI),
          edge_ai_auth_configured: Boolean(env.MY_JARVIS_ACCESS_TOKEN),
          colo: request.cf?.colo || "unknown",
        }),
        envName
      );
    }

    // 2. Protected Cloudflare Workers AI edge inference endpoints
    if (url.pathname === "/edge/ai" && request.method === "POST") {
      return handleEdgeAI(request, env, envName, false);
    }
    if (url.pathname === "/edge/ai/v1/chat/completions" && request.method === "POST") {
      return handleEdgeAI(request, env, envName, true);
    }

    // 3. Proxy to GCP Cloud Run / Tunnel origin
    const originBase = (env.ORIGIN_URL || "").trim().replace(/\/+$/, "");
    if (!originBase) {
      return renderSetupLanding(url, envName);
    }

    const upstreamUrl = new URL(url.pathname + url.search, originBase);
    const proxyHeaders = new Headers(request.headers);
    proxyHeaders.set("X-Forwarded-Host", url.host);
    proxyHeaders.set("X-Forwarded-Proto", "https");
    proxyHeaders.delete("host");

    const init = {
      method: request.method,
      headers: proxyHeaders,
      redirect: "manual",
    };
    if (request.method !== "GET" && request.method !== "HEAD") {
      init.body = request.body;
    }

    try {
      const upstreamResp = await fetch(upstreamUrl.toString(), init);
      return withEdgeHeaders(upstreamResp, envName);
    } catch (err) {
      return withEdgeHeaders(
        Response.json(
          {
            ok: false,
            error: "Edge gateway could not reach My-JARVIS origin.",
            detail: String(err),
          },
          { status: 502 }
        ),
        envName
      );
    }
  },
};
