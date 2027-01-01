# SpareFlops v1: final decisions

> **Superseded in part by [FREE.md](FREE.md) (1 January 2027):** SpareFlops is now free and open source. Every pricing, wallet, fee and payout decision below is history.

Written by the lead after round 1, round 2 and the monetisation review. Where this file and a team file disagree, this file wins.

## Where the team agreed (unanimous in round 2)
- RAM market ships in v1 only as **CPU inference rented by the hour, labelled "beta"**: same job pipeline, 1-hour minimum, allow-listed models. Renting a whole machine for arbitrary code is a waitlist. First thing cut if we slip.
- **No self-listing form.** Offers come only from nodes that have run `spareflops check` (measured speed). The website's Sell page becomes "Run a node" with the install command first.
- **Jobs route through the coordinator in v1.** Every surface states it plainly: "Two parties can read this prompt: the seller's machine that runs it, and SpareFlops' server that passes it along. Prompts are deleted once the job is settled. Don't send passwords, keys or private data." (Engineering must delete prompt text at settlement and test it, or the deletion sentence is cut.)
- **GPU rate card leads with 24B–70B models.** 8B stays allowed (connector bulk tasks, house/test nodes) but isn't headlined.
- **Website served outside the artifact**; the Claude artifact stays as a demo labelled "Sample data".
- **INR shown beside USD** as "≈ ₹", from a dated rate in config. Ledger is micro-USD.
- **Minimum charge $0.001 per GPU job; 1-hour minimum for RAM.** A spend cap below the minimum is rejected.
- **No real money in v1.** Test credit only: $5 once per account, global cap. Test earnings are never payable. Real-money hooks (kyc_status, 7-day holdback, payout CSV) exist behind `real_money=false`. Business owns the go-live checklist; no engineer can flip it alone.
- No crypto or tokens. No paid "verified" badges. No interest on balances.

## Contested points: rulings
1. **Billing count:** the coordinator's own count bills (PM, conceded by Engineering). Because the coordinator now runs in Postgres (below), v1 counts tokens as `ceil(chars / 4)`, and the UI calls them "estimated tokens". The node's self-reported count is stored as a fraud signal; a difference over 25% is a strike. Real tokenizers move to v2 with an edge function.
2. **Routing:** auto-route to the cheapest online offer for the model, never to the buyer's own node. `quote_job` must name the offer it picked before `run_job` spends (Design).
3. **Consent:** a checkbox once per account on the website, and the warning repeated in every connector quote (PM + Business).
4. **"Verified" badge:** none in v1. Show canary pass counts and "sandbox verified: yes/no" from the node's real probe (Design + Engineering).
5. **Sandbox:** verified only on Linux (network namespace + private home view via `unshare`). macOS/Windows nodes may run, labelled "sandbox not verified".
6. **Streaming:** none in v1. Cost meter updates once when the job finishes.
7. **Pairing:** API-key paste in v1 (`spareflops init --key …`). Device-code linking is v1.1.
8. **Disabled UPI field:** removed (Business). No dead fields.

## Architecture (the founder asked for Supabase, which changes Engineering's plan)
The coordinator is **Supabase Postgres + RPC functions**, exposed through Supabase's REST API (`/rest/v1/rpc/<fn>`). No server of our own to host.
- Project: `spareflops`, region ap-south-1 (Mumbai). URL `https://mxmcqczkvciotfknrpab.supabase.co`. Publishable key: `sb_publishable_Ubl1pFNlUXRsuDtKfiREnw_hM--7gvl` (safe to ship in clients).
- All tables have **RLS on with no policies** for `anon`/`authenticated`: clients can't read or write tables directly. Clients only call `SECURITY DEFINER` RPCs with `set search_path = public`, granted to `anon`. Each RPC authenticates by a secret key that is stored only as a SHA-256 hash (pgcrypto `digest`).
- Buyer keys look like `sfb_…`, node keys like `sfn_…`, generated with `gen_random_bytes(24)`.
- A platform HMAC secret lives in a private `app_config` table and signs each job receipt (`hmac(…,'sha256')`).
- Money: `bigint` micro-USD. Ledger entries per job sum to zero. Seller gets `floor(cost*9000/10000)`, platform the remainder.

### RPC surface (names are final)
| RPC | Caller | Purpose |
|---|---|---|
| `create_account(p_display_name text)` | anyone | returns `{account_id, api_key}`; grants $5 test credit once, subject to global cap |
| `get_wallet(p_api_key)` | buyer/seller | balance, held, pending seller earnings, last 20 jobs |
| `register_node(p_api_key, p_name, p_hardware, p_region, p_os, p_backend, p_sandbox_verified, p_measured_tps)` | seller | returns `{node_id, node_key}` |
| `set_offer(p_node_key, p_market, p_model, p_price_in_micro, p_price_out_micro, p_price_hour_micro)` | node | one active offer per node per market; price bands enforced; model must be on allow-list |
| `heartbeat(p_node_key, p_status)` | node | `online`/`paused`; a node counts as online if seen in the last 90 s |
| `list_offers(p_market, p_model)` | anyone | public: online offers only; shows hardware, region, prices, measured tps, canary pass/total, sandbox_verified, house flag. Never shows account ids or keys |
| `market_stats()` | anyone | counts per market, cheapest prices, updated_at |
| `quote_job(p_api_key, p_model, p_offer_id, p_prompt_chars, p_max_output_tokens)` | buyer | picks offer (cheapest online unless offer given, never own node), returns offer, estimated max cost, min charge, warning text |
| `run_job(p_api_key, p_offer_id, p_prompt, p_max_cost_micro, p_max_output_tokens)` | buyer | holds `max_cost` from balance, queues job, returns `job_id` |
| `claim_job(p_node_key)` | node | returns the oldest queued job for this node, marks it running |
| `complete_job(p_node_key, p_job_id, p_output, p_node_tokens_in, p_node_tokens_out)` | node | settles, signs receipt, deletes prompt text |
| `fail_job(p_node_key, p_job_id, p_reason)` | node | full refund of the hold |
| `get_job(p_api_key, p_job_id)` | buyer | status, output, estimated tokens, cost, receipt |
| `reserve_ram(p_api_key, p_offer_id, p_hours)` | buyer | RAM beta: charges hours × price (1-hour min) upfront; during the window, `run_job` on that offer costs 0 |
| `expire_stale()` | called inside other RPCs | queued > 120 s or running > 300 s → refund |

### Config values (from MONETISATION.md)
`platform_fee_bps=1000`, `min_charge_gpu_micro=1000`, GPU price band 10,000–20,000,000 micro per 1M tokens, RAM band 50,000–5,000,000 micro per hour, `holdback_days=7`, `test_grant_micro=5000000` once per account, `test_grant_global_cap_micro=5000000000`, `test_earnings_payable=false`, `self_trade_block=true`, default per-job cap 1,000,000 micro, `real_money=false`, `inr_rate=85.5` dated `2026-12-31` (display only, labelled approx.).

### Model allow-list v1
GPU: `llama-3.1-8b`, `qwen-2.5-14b`, `mistral-small-24b`, `deepseek-r1-32b`, `llama-3.3-70b`. RAM (CPU): `llama-3.3-70b`, `qwen-2.5-72b`, `deepseek-r1-70b`.

## Surfaces and packaging
1. **Seller node:** pip-installable Python package, one command `spareflops` with verbs `init`, `check`, `offer`, `start`, `status`, `pause`, `earnings`, `logs`, `uninstall`. Backends: `mock` (deterministic, default, says so loudly), `ollama`, `llamacpp`, localhost only (a remote backend URL is refused, which blocks proxying a paid AI account). `logs` never prints prompt text.
2. **Buyer connector:** one MCP server (official `mcp` Python SDK, stdio) with tools `find_offers`, `quote_job`, `run_job` (requires `max_cost_usd`; tool description tells Claude to show the quote and warning and get the user's yes first), `get_job`, `get_wallet`. Shipped as a **Claude Code plugin** bundling the MCP server, a skill (when to offload, quote first, repeat the warning, credit the model in answers) and slash commands. v1.1: the same tools as a remote connector for claude.ai (needs a public HTTPS host + OAuth). A skill alone can't do it: it has no network or tools.
3. **Website:** static site in `site/`, deployed to GitHub Pages, calling the same RPCs with the publishable key. Keeps the settled rate-card design. Honest empty state when no nodes are online.

## Repo layout
```
spareflops/
  README.md  LICENSE (MIT)  DECISIONS.md  docs/ (round files, monetisation)
  supabase/migrations/0001_init.sql
  node/       (python package: spareflops CLI + daemon + backends + sandbox)
  connector/  (python MCP server)
  plugin/     (.claude-plugin/plugin.json, .mcp.json, skills/, commands/)
  site/       (index.html for GitHub Pages)
  tests/      (local Postgres or pglite + PostgREST-style shim; e2e test)
```

## Definition of done for this build
End-to-end test, run locally against the same SQL migration: create buyer + seller accounts → seller registers a node with the mock backend and sets an offer → connector `find_offers` sees it → `quote_job` → `run_job` → node daemon claims, runs, completes → buyer charged 100%, seller pending +90%, platform +10%, ledger sums to zero, prompt deleted, receipt HMAC verifies. Negative tests: wrong key, low balance, cap below minimum, self-trade blocked, remote backend refused, stale job refunded, test grant given only once.
