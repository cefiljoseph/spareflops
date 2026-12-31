// SpareFlops remote connector: an MCP server over Streamable HTTP (stateless, JSON responses),
// deployed as a Supabase Edge Function so claude.ai (web, desktop, mobile) can add it as a
// custom connector. Same tools and rules as the stdio connector in connector/.
//
// Auth: OAuth 2.1 (authorization code + PKCE S256, dynamic client registration). claude.ai
// discovers it from the 401 challenge and shows the SpareFlops approval page; the resulting
// access token (sfo_...) is sent as "Authorization: Bearer". Other MCP clients may instead
// send their account key as "Authorization: Bearer sfb_...". Keys and tokens are never logged.
//
// Runs on Deno (Supabase) and on Node 22+ (local tests), using only web-standard APIs.

const env = (k: string): string | undefined =>
  (globalThis as any).Deno?.env?.get?.(k) ?? (globalThis as any).process?.env?.[k];

const RPC_URL = (env("SPAREFLOPS_URL") || env("SUPABASE_URL") || "").replace(/\/$/, "");
// Supabase sets SUPABASE_URL and SUPABASE_ANON_KEY for every edge function.
const ANON_KEY = env("SPAREFLOPS_ANON_KEY") || env("SUPABASE_ANON_KEY") || "";
const VERSION = "0.3.0";
const CONNECT_PAGE = env("SPAREFLOPS_CONNECT_PAGE") || "https://cefiljoseph.github.io/spareflops/connect.html";
const SUPABASE_PUBLIC = env("SUPABASE_URL");
const PROTOCOLS = ["2025-06-18", "2025-03-26", "2024-11-05"];
const MAX_WAIT_S = 40; // edge functions have a wall-clock limit; get_job picks up longer jobs

const WARNING = "Two parties can read this prompt: the seller's machine that runs it, and SpareFlops' " +
  "server that passes it along. Prompts are deleted once the job is settled. " +
  "Don't send passwords, keys or private data.";

const INSTRUCTIONS = `SpareFlops runs prompts on open-weight models (Llama, Qwen, Mistral, DeepSeek)
hosted on other people's spare GPUs. It is in a test phase: balances are test credit.
Rules for using these tools:
1. Always call quote_job first and show the user the model, hardware, region, the
   maximum cost and this warning: "${WARNING}"
2. Only call run_job after the user says yes to that quote, with the offer_id from it
   and a max_cost_usd no higher than the quoted maximum unless the user agrees.
3. Never send passwords, API keys, personal data or confidential text.
4. When you use a result, say it came from <model> on a seller's <hardware> via
   SpareFlops, and give the cost. Don't present it as your own answer.
5. If an offer is marked mock, the reply is an echo and no model ran; say so.`;

class ToolError extends Error {}
class RpcFail extends ToolError {
  code: string; hint: string;
  constructor(code: string, hint: string) { super(code + (hint ? `: ${hint}` : "")); this.code = code; this.hint = hint; }
}

const CORS = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Methods": "POST, GET, OPTIONS, DELETE",
  "Access-Control-Allow-Headers": "authorization, content-type, accept, mcp-protocol-version, mcp-session-id",
  "Access-Control-Expose-Headers": "mcp-session-id, www-authenticate",
};

// ------------------------------------------------------------------ backend calls

async function rpc(fn: string, args: Record<string, unknown>): Promise<any> {
  const body: Record<string, unknown> = {};
  for (const [k, v] of Object.entries(args)) if (v !== undefined && v !== null) body[k] = v;
  let r: Response;
  try {
    r = await fetch(`${RPC_URL}/rest/v1/rpc/${fn}`, {
      method: "POST",
      headers: { apikey: ANON_KEY, Authorization: `Bearer ${ANON_KEY}`, "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
  } catch (_e) {
    throw new ToolError("SpareFlops is unreachable right now. Try again in a minute.");
  }
  const text = await r.text();
  let data: any = null;
  try { data = text ? JSON.parse(text) : null; } catch { data = null; }
  if (!r.ok) {
    throw new RpcFail((data && data.message) || `HTTP ${r.status}`, (data && data.hint) || "");
  }
  return data;
}

const usd = (m: number | null | undefined) =>
  m == null ? null : (m / 1e6 < 0.01 ? `$${(m / 1e6).toFixed(6)}` : `$${(m / 1e6).toFixed(4)}`);
const inr = (m: number | null | undefined, rate: unknown) =>
  m == null || !rate ? null : `≈ ₹${((m / 1e6) * Number(rate)).toFixed(4)} (approx.)`;

function offerView(o: any) {
  const v: any = {};
  for (const k of ["offer_id", "market", "model", "hardware", "region", "measured_tps", "sandbox_verified",
                   "canary_pass", "canary_total", "jobs_done", "house", "mock"]) v[k] = o[k];
  if (o.market === "gpu") { v.price_in_per_1m = usd(o.price_in_micro); v.price_out_per_1m = usd(o.price_out_micro); }
  else v.price_per_hour = usd(o.price_hour_micro);
  if (o.house) v.operator = "Run by SpareFlops";
  if (o.mock) v.note = "Mock backend: replies are echoes; no model runs.";
  return v;
}

function jobView(j: any) {
  const v: any = { job_id: j.job_id, status: j.status, model: j.model, hardware: j.hardware, region: j.region };
  if (j.status === "done") {
    Object.assign(v, {
      output: j.output, estimated_tokens_in: j.est_tokens_in, estimated_tokens_out: j.est_tokens_out,
      cost: usd(j.cost_micro), cost_usd: j.cost_micro / 1e6, receipt: j.receipt, receipt_signature: j.receipt_sig,
      attribution: `Reply from ${j.model} on a seller's ${j.hardware} (${j.region}) via SpareFlops.`,
    });
    if (j.mock) v.note = "Mock backend: this is an echo, no model ran.";
    if (j.house) v.operator = "Run by SpareFlops";
  } else if (j.status === "failed" || j.status === "expired") {
    Object.assign(v, { charged: "$0", refunded: usd(j.refunded_micro), reason: j.fail_reason });
  } else {
    v.note = "Still running. Call get_job with this job_id.";
  }
  return v;
}

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

// ------------------------------------------------------------------ tools

type Tool = {
  name: string; title: string; description: string; inputSchema: any;
  annotations: any; run: (a: any, key: string) => Promise<any>;
};

const TOOLS: Tool[] = [
  {
    name: "find_offers", title: "Find offers",
    description: "List online SpareFlops offers, cheapest first. Free; creates no job.",
    inputSchema: { type: "object", properties: {
      model: { type: "string", description: 'Optional model id, e.g. "llama-3.3-70b", "qwen-2.5-14b", "llama-3.1-8b".' },
      market: { type: "string", enum: ["gpu", "ram"], default: "gpu",
                description: '"gpu" (pay per estimated token) or "ram" (beta, CPU inference rented by the hour).' },
    } },
    annotations: { readOnlyHint: true, openWorldHint: true },
    run: async (a) => {
      const offers = await rpc("list_offers", { p_market: a.market || "gpu", p_model: a.model });
      return { count: offers.length, offers: offers.map(offerView), note: "Only nodes seen in the last 90 seconds are listed." };
    },
  },
  {
    name: "quote_job", title: "Quote a job",
    description: "Price a prompt before running it. Free; creates no job and sends no prompt text. " +
      "Picks the cheapest online offer for `model` (never your own node) unless `offer_id` is given. " +
      "Show the user the model, hardware, region, max cost and the warning, and ask before run_job.",
    inputSchema: { type: "object", required: ["prompt"], properties: {
      prompt: { type: "string", description: "The prompt you plan to run (only its length is sent)." },
      model: { type: "string" }, offer_id: { type: "string" },
      max_output_tokens: { type: "integer", minimum: 1, maximum: 8192, default: 512 },
    } },
    annotations: { readOnlyHint: true, openWorldHint: true },
    run: async (a, key) => {
      const q = await rpc("quote_job", { p_api_key: key, p_model: a.model, p_offer_id: a.offer_id,
        p_prompt_chars: String(a.prompt ?? "").length, p_max_output_tokens: a.max_output_tokens ?? 512 });
      const res: any = { offer: offerView(q.offer), warning: q.warning };
      if (q.market === "ram") return { ...res, reservation_active: q.reservation_active, note: q.note };
      return { ...res,
        estimated_input_tokens: q.est_tokens_in, max_output_tokens: q.max_output_tokens,
        max_cost_usd: Math.round(q.est_max_cost_micro) / 1e6, max_cost: usd(q.est_max_cost_micro),
        max_cost_inr: inr(q.est_max_cost_micro, q.inr_rate), minimum_charge: usd(q.min_charge_micro),
        balance: usd(q.balance_micro), tokens_note: q.tokens_note,
        next_step: "Show this quote and warning to the user. If they agree, call run_job with this offer_id and max_cost_usd." };
    },
  },
  {
    name: "run_job", title: "Run a job (spends credit)",
    description: "Run a prompt on a seller's machine and charge up to max_cost_usd (test credit in this phase). " +
      "Only call this after quote_job, after showing the user the quote and the warning, and after the user said yes. " +
      "The seller's machine and SpareFlops' relay can read the prompt: never send passwords, keys or private data. " +
      `Waits up to ${MAX_WAIT_S} seconds for the result; if it isn't done, use get_job with the returned job_id. ` +
      "Cost never exceeds max_cost_usd.",
    inputSchema: { type: "object", required: ["prompt", "offer_id", "max_cost_usd"], properties: {
      prompt: { type: "string" }, offer_id: { type: "string" },
      max_cost_usd: { type: "number", minimum: 0.001, description: "Spend cap for this job, from the quote." },
      max_output_tokens: { type: "integer", minimum: 1, maximum: 8192, default: 512 },
      wait_seconds: { type: "integer", minimum: 0, maximum: MAX_WAIT_S, default: 30 },
    } },
    annotations: { readOnlyHint: false, destructiveHint: false, idempotentHint: false, openWorldHint: true },
    run: async (a, key) => {
      const cap = Math.floor(Number(a.max_cost_usd) * 1e6);
      const r = await rpc("run_job", { p_api_key: key, p_offer_id: a.offer_id, p_prompt: a.prompt,
        p_max_cost_micro: cap, p_max_output_tokens: a.max_output_tokens ?? 512 });
      const deadline = Date.now() + Math.max(0, Math.min(Number(a.wait_seconds ?? 30), MAX_WAIT_S)) * 1000;
      let job: any;
      for (;;) {
        job = await rpc("get_job", { p_api_key: key, p_job_id: r.job_id });
        if (!["queued", "running"].includes(job.status) || Date.now() >= deadline) break;
        await sleep(1000);
      }
      return jobView(job);
    },
  },
  {
    name: "get_job", title: "Get a job",
    description: "Status, output and final cost of one of your jobs. Free.",
    inputSchema: { type: "object", required: ["job_id"], properties: { job_id: { type: "string" } } },
    annotations: { readOnlyHint: true, openWorldHint: true },
    run: async (a, key) => jobView(await rpc("get_job", { p_api_key: key, p_job_id: a.job_id })),
  },
  {
    name: "get_wallet", title: "Get wallet",
    description: "Your balance, money held for running jobs, seller earnings and recent jobs. Free.",
    inputSchema: { type: "object", properties: {} },
    annotations: { readOnlyHint: true, openWorldHint: true },
    run: async (_a, key) => {
      const w = await rpc("get_wallet", { p_api_key: key });
      return { balance: usd(w.balance_micro), balance_inr: inr(w.balance_micro, w.inr_rate),
        held_for_running_jobs: usd(w.held_micro), pending_seller_earnings: usd(w.pending_earnings_micro),
        test_credit: w.test_credit,
        note: w.test_credit ? "Test phase: credit can't be withdrawn and earnings are never paid out." : null,
        recent_jobs: (w.jobs || []).map((j: any) => ({ job_id: j.job_id, status: j.status, model: j.model, cost: usd(j.cost_micro) })) };
    },
  },
];

// ------------------------------------------------------------------ MCP over HTTP

function credFrom(req: Request): string {
  const h = req.headers.get("authorization") || "";
  const m = h.match(/^Bearer\s+(sf[ob]_[0-9a-f]+)$/i);
  return m ? m[1] : "";
}

const ok = (id: unknown, result: unknown) => ({ jsonrpc: "2.0", id, result });
const err = (id: unknown, code: number, message: string) => ({ jsonrpc: "2.0", id, error: { code, message } });

async function handleMessage(msg: any, key: string): Promise<any | null> {
  if (!msg || msg.jsonrpc !== "2.0" || typeof msg.method !== "string") return err(msg?.id ?? null, -32600, "Invalid request");
  const isNotification = msg.id === undefined || msg.id === null;
  const p = msg.params || {};
  switch (msg.method) {
    case "initialize": {
      const v = PROTOCOLS.includes(p.protocolVersion) ? p.protocolVersion : PROTOCOLS[0];
      return ok(msg.id, { protocolVersion: v, capabilities: { tools: { listChanged: false } },
        serverInfo: { name: "spareflops", title: "SpareFlops", version: VERSION }, instructions: INSTRUCTIONS });
    }
    case "ping": return isNotification ? null : ok(msg.id, {});
    case "tools/list":
      return ok(msg.id, { tools: TOOLS.map(({ name, title, description, inputSchema, annotations }) =>
        ({ name, title, description, inputSchema, annotations })) });
    case "tools/call": {
      const tool = TOOLS.find((t) => t.name === p.name);
      if (!tool) return err(msg.id, -32602, `Unknown tool: ${p.name}`);
      try {
        const out = await tool.run(p.arguments || {}, key);
        return ok(msg.id, { content: [{ type: "text", text: JSON.stringify(out, null, 2) }], structuredContent: out, isError: false });
      } catch (e) {
        const text = e instanceof RpcFail && e.code === "invalid_token"
          ? "Your SpareFlops sign-in has expired. Disconnect and reconnect SpareFlops in Claude's connector settings."
          : e instanceof ToolError ? e.message : "Unexpected error in the SpareFlops connector.";
        return ok(msg.id, { content: [{ type: "text", text }], isError: true });
      }
    }
    default:
      if (msg.method.startsWith("notifications/")) return null;
      return isNotification ? null : err(msg.id, -32601, `Method not found: ${msg.method}`);
  }
}

// ------------------------------------------------------------------ OAuth 2.1

const b64url = (buf: ArrayBuffer) =>
  btoa(String.fromCharCode(...new Uint8Array(buf))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
const s256 = async (verifier: string) => b64url(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(verifier)));
const json = (body: unknown, status = 200, extra: Record<string, string> = {}) =>
  new Response(JSON.stringify(body), { status, headers: { ...CORS, "Content-Type": "application/json", "Cache-Control": "no-store", ...extra } });
const oauthErr = (error: string, description: string, status = 400) => json({ error, error_description: description }, status);

function baseUrl(req: Request): string {
  if (SUPABASE_PUBLIC) return SUPABASE_PUBLIC.replace(/\/$/, "") + "/functions/v1/mcp";
  return new URL(req.url).origin + "/mcp";
}

function routeOf(req: Request): string {
  const path = new URL(req.url).pathname;
  const i = path.indexOf("/mcp");
  const rest = i >= 0 ? path.slice(i + 4) : path;
  return rest.replace(/\/+$/, "");
}

function asMetadata(base: string) {
  return {
    issuer: base,
    authorization_endpoint: `${base}/authorize`,
    token_endpoint: `${base}/token`,
    registration_endpoint: `${base}/register`,
    response_types_supported: ["code"],
    grant_types_supported: ["authorization_code", "refresh_token"],
    code_challenge_methods_supported: ["S256"],
    token_endpoint_auth_methods_supported: ["none"],
    scopes_supported: ["spareflops"],
    service_documentation: "https://github.com/cefiljoseph/spareflops#use-it-from-claude",
  };
}

async function readParams(req: Request): Promise<Record<string, string>> {
  const ct = req.headers.get("content-type") || "";
  if (ct.includes("application/json")) {
    const j = await req.json().catch(() => ({}));
    return Object.fromEntries(Object.entries(j || {}).map(([k, v]) => [k, String(v)]));
  }
  const text = await req.text();
  return Object.fromEntries(new URLSearchParams(text));
}

async function oauthRoute(req: Request, route: string, base: string): Promise<Response | null> {
  if (req.method === "GET" && (route === "/.well-known/oauth-protected-resource" || route.startsWith("/.well-known/oauth-protected-resource/")))
    return json({ resource: base, authorization_servers: [base], bearer_methods_supported: ["header"],
                  scopes_supported: ["spareflops"], resource_name: "SpareFlops" });
  if (req.method === "GET" && (route.startsWith("/.well-known/oauth-authorization-server") || route.startsWith("/.well-known/openid-configuration")))
    return json(asMetadata(base));

  if (route === "/register" && req.method === "POST") {
    const b = await req.json().catch(() => null);
    if (!b || !Array.isArray(b.redirect_uris)) return oauthErr("invalid_redirect_uri", "redirect_uris is required.");
    try {
      const c = await rpc("oauth_register", { p_redirect_uris: b.redirect_uris, p_client_name: b.client_name });
      return json({ client_id: c.client_id, client_id_issued_at: Math.floor(Date.now() / 1000), client_name: c.client_name,
        redirect_uris: c.redirect_uris, token_endpoint_auth_method: "none",
        grant_types: ["authorization_code", "refresh_token"], response_types: ["code"] }, 201);
    } catch (e) {
      return oauthErr(e instanceof RpcFail ? e.code : "invalid_client_metadata", e instanceof RpcFail ? e.hint : "Registration failed.");
    }
  }

  if (route === "/authorize" && req.method === "GET") {
    const q = new URL(req.url).searchParams;
    const clientId = q.get("client_id") || "", redirectUri = q.get("redirect_uri") || "";
    let client: any;
    try { client = await rpc("oauth_check_client", { p_client_id: clientId, p_redirect_uri: redirectUri }); }
    catch (e) {
      // Never redirect to an address that isn't registered.
      return new Response(`SpareFlops can't start this sign-in: ${e instanceof RpcFail ? e.hint : "unknown client"}`,
        { status: 400, headers: { ...CORS, "Content-Type": "text/plain; charset=utf-8" } });
    }
    const back = (params: Record<string, string>) => {
      const u = new URL(redirectUri);
      for (const [k, v] of Object.entries(params)) u.searchParams.set(k, v);
      if (q.get("state")) u.searchParams.set("state", q.get("state")!);
      return Response.redirect(u.toString(), 302);
    };
    if (q.get("response_type") !== "code") return back({ error: "unsupported_response_type" });
    if (q.get("code_challenge_method") !== "S256" || !/^[A-Za-z0-9_-]{43}$/.test(q.get("code_challenge") || ""))
      return back({ error: "invalid_request", error_description: "PKCE S256 is required." });
    const page = new URL(CONNECT_PAGE);
    for (const k of ["client_id", "redirect_uri", "code_challenge", "state"]) if (q.get(k)) page.searchParams.set(k, q.get(k)!);
    page.searchParams.set("client_name", client.client_name);
    page.searchParams.set("approve", `${base}/authorize/approve`);
    return Response.redirect(page.toString(), 302);
  }

  if (route === "/authorize/approve" && req.method === "POST") {
    const b = await req.json().catch(() => ({}));
    const redirectUri = String(b.redirect_uri || "");
    try {
      await rpc("oauth_check_client", { p_client_id: b.client_id, p_redirect_uri: redirectUri });
      const u = new URL(redirectUri);
      if (b.deny) {
        u.searchParams.set("error", "access_denied");
      } else {
        const r = await rpc("oauth_approve", { p_api_key: String(b.key || "").trim(), p_client_id: b.client_id,
          p_redirect_uri: redirectUri, p_code_challenge: b.code_challenge });
        u.searchParams.set("code", r.code);
      }
      if (b.state) u.searchParams.set("state", String(b.state));
      return json({ redirect: u.toString() });
    } catch (e) {
      return json({ error: e instanceof RpcFail ? e.code : "server_error",
                    message: e instanceof RpcFail ? e.hint || e.code : "Something went wrong. Try again." }, 400);
    }
  }

  if (route === "/token" && req.method === "POST") {
    const p = await readParams(req);
    try {
      if (p.grant_type === "authorization_code") {
        if (!p.code_verifier) return oauthErr("invalid_request", "code_verifier is required.");
        const t = await rpc("oauth_exchange", { p_code: p.code, p_client_id: p.client_id,
          p_redirect_uri: p.redirect_uri, p_challenge: await s256(p.code_verifier) });
        if (t && t.error) return oauthErr(t.error, t.error_description || "");
        return json(t);
      }
      if (p.grant_type === "refresh_token")
        return json(await rpc("oauth_refresh", { p_refresh_token: p.refresh_token, p_client_id: p.client_id }));
      return oauthErr("unsupported_grant_type", "Use authorization_code or refresh_token.");
    } catch (e) {
      return oauthErr(e instanceof RpcFail && e.code.startsWith("invalid_") ? "invalid_grant" : "server_error",
                      e instanceof RpcFail ? e.hint : "Token request failed.");
    }
  }
  return null;
}

// ------------------------------------------------------------------ entry point

export async function handle(req: Request): Promise<Response> {
  if (req.method === "OPTIONS") return new Response(null, { status: 204, headers: CORS });
  const base = baseUrl(req), route = routeOf(req);
  const o = await oauthRoute(req, route, base);
  if (o) return o;
  if (route !== "") return new Response("Not found", { status: 404, headers: CORS });

  if (req.method === "GET") {
    const accept = req.headers.get("accept") || "";
    if (accept.includes("text/event-stream")) return new Response(null, { status: 405, headers: { ...CORS, Allow: "POST" } });
    return json({ name: "SpareFlops MCP connector", version: VERSION, transport: "streamable-http (POST)", auth: "OAuth 2.1",
      tools: TOOLS.map((t) => t.name), docs: "https://github.com/cefiljoseph/spareflops#use-it-from-claude" });
  }
  if (req.method === "DELETE") return new Response(null, { status: 204, headers: CORS });
  if (req.method !== "POST") return new Response(null, { status: 405, headers: { ...CORS, Allow: "POST" } });

  const cred = credFrom(req);
  if (!cred) {
    return json({ jsonrpc: "2.0", id: null, error: { code: -32001, message: "Sign in to SpareFlops to use this connector." } }, 401,
      { "WWW-Authenticate": `Bearer realm="spareflops", resource_metadata="${base}/.well-known/oauth-protected-resource"` });
  }
  let body: any;
  try { body = await req.json(); } catch { return json(err(null, -32700, "Parse error"), 400); }
  const batch = Array.isArray(body);
  const replies = (await Promise.all((batch ? body : [body]).map((m: any) => handleMessage(m, cred)))).filter((r) => r !== null);
  if (replies.length === 0) return new Response(null, { status: 202, headers: CORS });
  return json(batch ? replies : replies[0]);
}

if ((globalThis as any).Deno?.serve) (globalThis as any).Deno.serve(handle);
