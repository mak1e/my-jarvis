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

function withEdgeHeaders(resp) {
  const headers = new Headers(resp.headers);
  for (const [k, v] of Object.entries(EDGE_SECURITY_HEADERS)) {
    if (!headers.has(k)) headers.set(k, v);
  }
  return new Response(resp.body, {
    status: resp.status,
    statusText: resp.statusText,
    headers,
  });
}

function renderSetupLanding(url) {
  const html = `<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width,initial-scale=1" />
  <title>My-JARVIS Edge Gateway — Ready</title>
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
    <div class="tag">CLOUDFLARE EDGE ONLINE</div>
    <h1>J.A.R.V.I.S. Edge Gateway Ready</h1>
    <p>Your Cloudflare Worker is live at <code>${url.origin}</code>. Connect your GCP Cloud Run (or Cloudflare Tunnel) backend by setting <code>ORIGIN_URL</code>:</p>
    <pre>cd deploy/cloudflare
npx wrangler secret put ORIGIN_URL
# Paste your Cloud Run URL, e.g. https://my-jarvis-xxxx-uc.a.run.app</pre>
    <p>Health probe: <code>${url.origin}/edge/health</code></p>
  </div>
</body>
</html>`;
  return withEdgeHeaders(
    new Response(html, {
      status: 200,
      headers: { "Content-Type": "text/html; charset=utf-8" },
    })
  );
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);

    // 1. Instant edge liveness probe
    if (url.pathname === "/edge/health") {
      return withEdgeHeaders(
        Response.json({
          ok: true,
          edge: "cloudflare-workers",
          origin_configured: Boolean((env.ORIGIN_URL || "").trim()),
          workers_ai_bound: Boolean(env.AI),
          colo: request.cf?.colo || "unknown",
        })
      );
    }

    // 2. Optional direct Cloudflare Workers AI edge inference (requires [ai] binding + MY_JARVIS_ACCESS_TOKEN)
    if (url.pathname === "/edge/ai" && request.method === "POST") {
      if (!env.AI) {
        return withEdgeHeaders(
          Response.json(
            { ok: false, error: "Enable [ai] binding in wrangler.toml to use edge Workers AI." },
            { status: 503 }
          )
        );
      }
      if (env.MY_JARVIS_ACCESS_TOKEN) {
        const auth = request.headers.get("authorization") || "";
        if (auth !== `Bearer ${env.MY_JARVIS_ACCESS_TOKEN}`) {
          return withEdgeHeaders(
            Response.json({ ok: false, error: "Unauthorized" }, { status: 401 })
          );
        }
      }
      const body = await request.json().catch(() => ({}));
      const model = body.model || "@cf/meta/llama-3.3-70b-instruct-fp8-fast";
      const messages = body.messages || [
        { role: "system", content: "You are J.A.R.V.I.S., a concise personal AI assistant." },
        { role: "user", content: body.prompt || "Status report." },
      ];
      const result = await env.AI.run(model, { messages });
      return withEdgeHeaders(Response.json({ ok: true, model, result }));
    }

    // 3. Proxy to GCP Cloud Run / Tunnel origin
    const originBase = (env.ORIGIN_URL || "").trim().replace(/\/+$/, "");
    if (!originBase) {
      return renderSetupLanding(url);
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
      return withEdgeHeaders(upstreamResp);
    } catch (err) {
      return withEdgeHeaders(
        Response.json(
          {
            ok: false,
            error: "Edge gateway could not reach My-JARVIS origin.",
            detail: String(err),
          },
          { status: 502 }
        )
      );
    }
  },
};
