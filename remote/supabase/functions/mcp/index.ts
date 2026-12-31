// SpareFlops remote connector: an MCP server over Streamable HTTP (stateless, JSON responses),
// deployed as a Supabase Edge Function so claude.ai (web, desktop, mobile) can add it as a
// custom connector. Same tools and rules as the stdio connector in connector/.
//
// Auth (test phase): the buyer's account key (sfb_...) comes from either
//   * the connector URL: .../functions/v1/mcp?key=sfb_...   (claude.ai custom connectors), or
//   * an "Authorization: Bearer sfb_..." header               (other MCP clients).
// The key is never logged or echoed. OAuth replaces the URL key before real money is enabled.
//
// Runs on Deno (Supabase) and on Node 22+ (local tests), using only web-standard APIs.

const env = (k: string): string | undefined =>
  (globalThis as any).Deno?.env?.get?.(k) ?? (globalThis as any).process?.env?.[k];

const RPC_URL = (env("SPAREFLOPS_URL") || env("SUPABASE_URL") || "").replace(/\/$/, "");
// Supabase sets SUPABASE_URL and SUPABASE_ANON_KEY for every edge function.
const ANON_KEY = env("SPAREFLOPS_ANON_KEY") || env("SUPABASE_ANON_KEY") || "";
const VERSION = "0.2.0";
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

const CORS = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Methods": "POST, GET, OPTIONS, DELETE",
  "Access-Control-Allow-Headers": "authorization, content-type, accept, mcp-protocol-version, mcp-session-id",
  "Access-Control-Expose-Headers": "mcp-session-id",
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
    const msg = (data && data.message) || `HTTP ${r.status}`;
    throw new ToolError(msg + (data && data.hint ? `: ${data.hint}` : ""));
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
  annotations: any; needsKey: boolean; run: (a: any, key: string) => Promise<any>;
};

const TOOLS: Tool[] = [
  {
    name: "find_offers", title: "Find offers", needsKey: false,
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
    name: "quote_job", title: "Quote a job", needsKey: true,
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
    name: "run_job", title: "Run a job (spends credit)", needsKey: true,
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
    name: "get_job", title: "Get a job", needsKey: true,
    description: "Status, output and final cost of one of your jobs. Free.",
    inputSchema: { type: "object", required: ["job_id"], properties: { job_id: { type: "string" } } },
    annotations: { readOnlyHint: true, openWorldHint: true },
    run: async (a, key) => jobView(await rpc("get_job", { p_api_key: key, p_job_id: a.job_id })),
  },
  {
    name: "get_wallet", title: "Get wallet", needsKey: true,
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

function keyFrom(req: Request): string {
  const url = new URL(req.url);
  const q = url.searchParams.get("key");
  if (q) return q.trim();
  const h = req.headers.get("authorization") || "";
  const m = h.match(/^Bearer\s+(sfb_[0-9a-f]+)$/i);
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
        if (tool.needsKey && !/^sfb_[0-9a-f]+$/.test(key))
          throw new ToolError("No SpareFlops key on this connector. Create an account at https://cefiljoseph.github.io/spareflops/#account " +
            "and add the connector with the personal URL shown there.");
        const out = await tool.run(p.arguments || {}, key);
        return ok(msg.id, { content: [{ type: "text", text: JSON.stringify(out, null, 2) }], structuredContent: out, isError: false });
      } catch (e) {
        const text = e instanceof ToolError ? e.message : "Unexpected error in the SpareFlops connector.";
        return ok(msg.id, { content: [{ type: "text", text }], isError: true });
      }
    }
    default:
      if (msg.method.startsWith("notifications/")) return null;
      return isNotification ? null : err(msg.id, -32601, `Method not found: ${msg.method}`);
  }
}

export async function handle(req: Request): Promise<Response> {
  if (req.method === "OPTIONS") return new Response(null, { status: 204, headers: CORS });
  if (req.method === "GET") {
    const accept = req.headers.get("accept") || "";
    if (accept.includes("text/event-stream")) return new Response(null, { status: 405, headers: { ...CORS, Allow: "POST" } });
    return Response.json({ name: "SpareFlops MCP connector", version: VERSION, transport: "streamable-http (POST)",
      tools: TOOLS.map((t) => t.name), docs: "https://github.com/cefiljoseph/spareflops#use-it-from-claude" }, { headers: CORS });
  }
  if (req.method === "DELETE") return new Response(null, { status: 204, headers: CORS });
  if (req.method !== "POST") return new Response(null, { status: 405, headers: { ...CORS, Allow: "POST" } });

  let body: any;
  try { body = await req.json(); } catch { return Response.json(err(null, -32700, "Parse error"), { status: 400, headers: CORS }); }
  const key = keyFrom(req);
  const batch = Array.isArray(body);
  const replies = (await Promise.all((batch ? body : [body]).map((m: any) => handleMessage(m, key)))).filter((r) => r !== null);
  if (replies.length === 0) return new Response(null, { status: 202, headers: CORS });
  return Response.json(batch ? replies : replies[0], { headers: CORS });
}

if ((globalThis as any).Deno?.serve) (globalThis as any).Deno.serve(handle);
