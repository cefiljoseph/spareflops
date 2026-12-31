# SpareFlops

A marketplace for spare compute. People with an idle GPU (or a high-RAM machine) run a small node that serves one open-weight model; people who need cheap bulk inference send it prompts, from Claude or from the website. Sellers keep 90% of each job, and the platform takes 10%.

- **GPU market:** pay per estimated token for Llama, Qwen, Mistral and DeepSeek models on someone's graphics card.
- **RAM market (beta):** reserve a high-memory machine by the hour for CPU inference of big models. This covers prompt jobs only, not arbitrary code.
- **No reselling of AI subscriptions or API credits.** Nodes may only serve a model running on the seller's own machine. Remote backend URLs are refused.

## What v1 is, honestly

| | |
|---|---|
| Money | **Test credit only.** Every account gets $5 once (up to a global cap). Nothing can be withdrawn, and seller earnings are never paid out. Real-money hooks (KYC status, 7-day holdback) exist behind `real_money=false`. |
| Who sees prompts | **Two parties can read a prompt:** the seller's machine that runs it, and SpareFlops' server that passes it along. Prompts are deleted once the job is settled (tested). Don't send passwords, keys or private data. |
| Token counts | Billing uses the coordinator's own estimate, **characters ÷ 4**, not real tokenizer counts (real tokenizers are v2). A node's self-reported count is only a fraud signal: more than 25% off is a strike. |
| Sandbox | Verified on **Linux only**. Jobs run in a fresh user, mount and network namespace (`unshare`): no network, and your home folder is hidden behind an empty tmpfs. `spareflops check` proves both by trying. With `ollama`/`llamacpp` the model server runs outside that sandbox, so those nodes are listed as "sandbox not verified". macOS/Windows nodes can run, labelled the same way. On Ubuntu 24.04 and later, AppArmor blocks unprivileged namespaces by default, so `check` reports "not verified" until you run `sudo sysctl -w kernel.apparmor_restrict_unprivileged_userns=0` (or add an AppArmor profile for `unshare`). |
| Fraud checks | Canary pass counts are shown, but the canary prompts themselves are not built yet (counts stay 0/0). Strikes are recorded but don't yet delist a node automatically. |
| Decentralisation | Sellers' machines do the compute. Matching, the ledger and job relay run on one coordinator, a Supabase Postgres database. Node and offer identities are keyed so a direct peer-to-peer transport can come later. |
| Streaming | None. The cost meter updates once, when the job finishes. |
| Spend limits | Minimum charge $0.001 per GPU job; at most $1.00 per job and $5.00 per key per day during the test phase. A spend cap below the minimum is rejected, and the output budget shrinks so a job never costs more than its cap. |

## How it fits together

```
 Claude Code ──(stdio MCP: plugin/)──┐
 Website (site/) ────────────────────┼──► Supabase REST  /rest/v1/rpc/<fn>  ──► Postgres functions
 Seller node `spareflops` (node/) ───┘                                           (supabase/migrations/0001_init.sql)
```

The coordinator is **only SQL**: tables with row-level security on and no client policies, plus `SECURITY DEFINER` functions granted to the `anon` role. Clients use the publishable key, which only reaches those functions. Account keys (`sfb_…`) and node keys (`sfn_…`) are stored as SHA-256 hashes. Each settled job gets a receipt signed with HMAC-SHA256, using a secret generated inside the database. Money is integer micro-USD, and each job's ledger rows sum to zero.

RPCs: `create_account`, `get_wallet`, `register_node`, `set_offer`, `heartbeat`, `list_offers`, `market_stats`, `quote_job`, `run_job`, `claim_job`, `complete_job`, `fail_job`, `get_job`, `reserve_ram`, `expire_stale`.

## Sell your spare GPU (Linux)

```bash
pip install "git+https://github.com/cefiljoseph/spareflops#subdirectory=node"

spareflops init --new-account "Your name"        # or: spareflops init --key sfb_...
spareflops check                                  # sandbox self-test + speed test, registers the node
spareflops offer --model llama-3.1-8b --in 0.03 --out 0.07     # USD per 1M tokens
spareflops start                                  # online; Ctrl-C pauses
```

Out of the box the node uses the **mock** backend, which echoes and runs no model, and it says so everywhere. To serve a real model that runs on this machine:

```bash
spareflops init --backend ollama   --backend-url http://127.0.0.1:11434 --backend-model llama3.1:8b
spareflops init --backend llamacpp --backend-url http://127.0.0.1:8080
spareflops check --reregister
```

The ollama and llama.cpp backends are implemented but **untested in CI** (no GPU there). Run the model server in a container with no outbound network if you can.

Other verbs: `status`, `pause`, `earnings`, `logs` (job ids and token counts, never prompt text), `uninstall`. Settings and keys live in `~/.spareflops/` (mode 0600).

RAM beta: `spareflops offer --market ram --model qwen-2.5-72b --hour 0.40`.

## Use it from Claude

There are three ways in, all with the same five tools (`find_offers`, `quote_job`, `run_job`, `get_job`, `get_wallet`) and the same rules: Claude quotes first, shows who can read the prompt, and asks before `run_job` spends anything.

| Where you use Claude | What to install | Status |
|---|---|---|
| claude.ai: web, desktop app, phone | Remote connector with OAuth sign-in | Live |
| Claude Code | Plugin: connector + skill + slash commands | Live |
| Any other MCP client | Remote URL, or the local `spareflops-mcp` server | Live |

### claude.ai (web, desktop, mobile): remote connector

1. In Claude: **Settings → Connectors → Add custom connector**, name it SpareFlops, and paste
   `https://mxmcqczkvciotfknrpab.supabase.co/functions/v1/mcp`
2. Claude opens the SpareFlops approval page. Paste your account key (or create an account there, with $5 of test credit) and press **Allow**.
3. That's it. To disconnect, remove the connector in Claude.

How it works: the connector is a Supabase Edge Function (`remote/supabase/functions/mcp/index.ts`) speaking MCP over Streamable HTTP, with OAuth 2.1: dynamic client registration, authorization code with PKCE (S256), 24-hour access tokens and rotating 90-day refresh tokens. Discovery starts from the `401` challenge's `resource_metadata`; authorization-server metadata is served at `https://mxmcqczkvciotfknrpab.supabase.co/functions/v1/mcp/.well-known/oauth-authorization-server` and `/.well-known/openid-configuration`. The approval page is `site/connect.html`. Codes and tokens are stored only as SHA-256 hashes (`supabase/migrations/0003_oauth.sql`). Other MCP clients can skip OAuth and send `Authorization: Bearer sfb_…` with an account key.

### Claude Code: plugin

1. Install [uv](https://docs.astral.sh/uv/). The plugin starts its MCP server with `uv run`.
2. Get an account key (`sfb_…`): `spareflops init --new-account "Your name"` prints one, or use the website's Account page, or call `create_account` (see below).
3. In Claude Code:
   ```
   /plugin marketplace add cefiljoseph/spareflops
   /plugin install spareflops@spareflops
   ```
   Claude Code asks for your key and keeps it in its credential store.

This adds the tools `find_offers`, `quote_job`, `run_job`, `get_job` and `get_wallet`. It also adds a skill (quote first, repeat the warning, credit the model, never send secrets) and the commands `/spareflops:offers` and `/spareflops:wallet`. Claude always quotes and asks before `run_job` spends anything.

Other MCP clients (Claude Desktop, etc.): `pip install "git+https://github.com/cefiljoseph/spareflops#subdirectory=connector"`, then run `spareflops-mcp` with `SPAREFLOPS_API_KEY` set. Or point the client at the remote connector URL above.

Create an account without the CLI:
```bash
curl -s https://mxmcqczkvciotfknrpab.supabase.co/rest/v1/rpc/create_account \
  -H "apikey: sb_publishable_Ubl1pFNlUXRsuDtKfiREnw_hM--7gvl" -H "Content-Type: application/json" \
  -d '{"p_display_name":"Your name"}'
```

## Deploy the remote connector

```bash
supabase functions deploy mcp --no-verify-jwt --project-ref mxmcqczkvciotfknrpab
```
(from `remote/`). It does its own OAuth and key checks, so Supabase's JWT verification is off. It uses the `SUPABASE_URL` and `SUPABASE_ANON_KEY` that Supabase provides; no secrets to set.

## Apply the database migration

On a fresh Supabase project (Postgres 17), choose one:
- **Dashboard:** SQL Editor → paste `supabase/migrations/0001_init.sql` → Run.
- **CLI:** `supabase link --project-ref <ref>` then `supabase db push`.

The migration creates pgcrypto in the `extensions` schema if it's missing and generates the HMAC secret in the database. No secret is in this repo, and none should ever be. Re-running it is safe: config rows and the secret are kept.

## Run the tests locally

You need Postgres 16+ server binaries (`initdb`, `pg_ctl`), Python 3.10+, `pip install pytest psycopg[binary] "mcp>=2.3,<3"` and `pip install -e node`.

```bash
python3 -m pytest -q tests
```

`tests/localstack.py` starts a throwaway Postgres, creates the Supabase `anon`/`authenticated` roles, and applies the same migration. It then serves `POST /rest/v1/rpc/<fn>` like PostgREST, running every call as `anon`, so the CLI and connector use the same HTTP path as against Supabase. Run `python3 tests/localstack.py` to get a local coordinator for manual testing.

The end-to-end test runs the real seller CLI (`init → check → offer → start`) and drives the connector through the official MCP client (`find_offers → quote_job → run_job → get_wallet`). It then checks:
- 100% buyer charge, 90% seller pending and 10% platform fee
- ledger sums to zero
- prompt deleted
- HMAC receipt verifies

The negative tests cover:
- wrong keys, low balance, a cap below the minimum
- self-trade, a remote backend, a stale job refunded
- the test grant given once, offline nodes hidden, inflated token counts
- RLS and grants
- the real sandbox probe

## Layout

```
supabase/migrations/0001_init.sql   coordinator: tables, RLS, RPCs
node/                               seller CLI + daemon (stdlib only): spareflops
connector/                          buyer MCP server (stdio): spareflops-mcp
plugin/                             Claude Code plugin (server copy, skill, commands)
.claude-plugin/marketplace.json     lets `/plugin marketplace add` find the plugin
site/                               website (GitHub Pages)
tests/                              local Postgres + PostgREST-style shim, e2e + negative tests
docs/                               DECISIONS, MONETISATION, team debate rounds
```

`plugin/server/spareflops_mcp.py` is a copy of `connector/spareflops_mcp.py`, because a plugin can only ship files inside its own folder. A test fails if the two differ.

## License

MIT
