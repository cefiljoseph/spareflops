# SpareFlops

A free, open-source network for spare compute. People with an idle GPU (or a high-RAM machine) run a small node that serves one open-weight model. Anyone can send it prompts, from Claude or from the website. Nobody pays and nobody is paid: contributors get credit on a public leaderboard, and everyone gets fair-use limits.

- **GPU list:** Llama, Qwen, Mistral and DeepSeek models on volunteers' graphics cards.
- **RAM list (beta):** big models on high-memory CPU machines. This covers prompt jobs only, never arbitrary code.
- **Only hardware people own.** Nodes may only serve a model running on their own machine. Remote backend URLs are refused, so nobody can share out an AI subscription or API account.

## Share your GPU in one command (Linux)

```bash
pip install "git+https://github.com/cefiljoseph/spareflops#subdirectory=node"
spareflops start --model llama-3.1-8b
```

On a fresh machine, `start` does the setup itself and prints each step:
1. creates a contributor account (the key is saved in `~/.spareflops/config.json`, mode 0600);
2. runs the sandbox self-test and a speed test, then registers the node;
3. publishes the model;
4. goes online.

Ctrl-C pauses. Later runs skip straight to serving.

Out of the box the node uses the **mock** backend, which echoes and runs no model, and says so everywhere. To serve a real model running on this machine:

```bash
spareflops init --backend ollama   --backend-url http://127.0.0.1:11434 --backend-model llama3.1:8b
spareflops init --backend llamacpp --backend-url http://127.0.0.1:8080
spareflops check --reregister && spareflops start
```

The ollama and llama.cpp backends are implemented but **untested in CI** (no GPU there). If you can, run the model server in a container with no outbound network.

Other verbs:
- `init`, `check`
- `offer --model M [--market ram]`
- `status`, `pause`
- `stats` (jobs and tokens you served)
- `logs` (job ids and token counts, never prompt text)
- `uninstall`

Models:
- GPU: `llama-3.1-8b`, `qwen-2.5-14b`, `mistral-small-24b`, `deepseek-r1-32b`, `llama-3.3-70b`
- RAM beta: `llama-3.3-70b`, `qwen-2.5-72b`, `deepseek-r1-70b`

## What this is, honestly

| | |
|---|---|
| Cost | **Free.** No wallets, no prices, no payouts. The `ledger`/`reservations` tables from the earlier test phase stay in the database, unused. |
| Fair use | Per account per UTC day: **200 jobs** and **1,000,000 prompt characters**. One prompt can be up to 20,000 characters and one reply up to 2,048 tokens. Each address can create at most **20 new accounts per hour**; only a salted hash of the address is stored. Each node can have at most 20 queued jobs. All of these are rows in `app_config`, tunable without a deploy. |
| Who sees prompts | **Two parties can read a prompt:** the volunteer's machine that runs it, and SpareFlops' server that passes it along. Prompts are deleted once the job is finished (tested). Don't send passwords, keys or private data. |
| Abuse handling | Whoever ran a job can report its reply (`harmful`, `wrong_model`, `spam`, `other`; one report per job). A node with reports from **3 different people**, or **5 token-count strikes**, is hidden from listings and routing until the owner reviews it. The owner watches `public.security_overview` (30 days: new accounts, jobs, prompt characters, top accounts, accounts at a limit, addresses at the signup limit, flagged and hidden nodes). It has no grants to `anon`/`authenticated`; read it in the Supabase dashboard. |
| Token counts | Estimated by the coordinator as **characters ÷ 4**, not with real tokenizers. A node's self-reported count is only a fraud signal: more than 25% off is a strike. |
| Sandbox | Verified on **Linux only**. Jobs run in a fresh user, mount and network namespace (`unshare`): no network, and your home folder is hidden behind an empty tmpfs. `spareflops check` proves both by trying. With `ollama`/`llamacpp` the model server runs outside that sandbox, so those nodes are listed as "sandbox not verified". macOS/Windows nodes can run, labelled the same way. On Ubuntu 24.04 and later, AppArmor blocks unprivileged namespaces by default, so `check` reports "not verified" until you run `sudo sysctl -w kernel.apparmor_restrict_unprivileged_userns=0` (or add an AppArmor profile for `unshare`). |
| Not built yet | Canary prompts (counts stay 0/0). A review screen for hidden nodes: the owner clears `nodes.hidden` in the dashboard. |
| Decentralisation | Volunteers' machines do the compute. Matching and job relay run on one coordinator, a Supabase Postgres database. Node and offer identities are keyed so a direct peer-to-peer transport can come later. |
| Streaming | None. A reply arrives once the job finishes. |

## How it fits together

```
 claude.ai ──(remote MCP + OAuth: remote/)──┐
 Claude Code ──(stdio MCP: plugin/)─────────┤
 Website (site/) ───────────────────────────┼──► Supabase REST  /rest/v1/rpc/<fn>  ──► Postgres functions
 Volunteer node `spareflops` (node/) ───────┘                                           (supabase/migrations/)
```

The coordinator is **only SQL**: tables with row-level security on and no client policies, plus `SECURITY DEFINER` functions granted to the `anon` role. Clients use the publishable key, which only reaches those functions. Account keys (`sfb_…`), node keys (`sfn_…`) and OAuth tokens (`sfo_…`) are stored as SHA-256 hashes. Each finished job gets a receipt signed with HMAC-SHA256, using a secret generated inside the database. Routing picks the fastest online machine for the model with the shortest queue, and never your own node.

Public RPCs:
- Accounts and usage: `create_account`, `get_usage`, `report_job`
- Running jobs: `run_job`, `get_job`
- Nodes: `register_node`, `set_offer`, `heartbeat`, `claim_job`, `complete_job`, `fail_job`
- Public listings and stats: `list_offers`, `market_stats`, `contributors`
- OAuth: `oauth_register`, `oauth_check_client`, `oauth_approve`, `oauth_exchange`, `oauth_refresh`

## Use it from Claude

Every way in has the same five tools: `find_offers`, `run_job`, `get_job`, `get_usage`, `report_job`. The rules are the same too. Before the first job Claude says once who can read the prompt, never sends secrets, labels replies with the model and the machine, and reports clearly bad replies.

| Where you use Claude | What to install | Account |
|---|---|---|
| claude.ai: web, desktop app, phone | Remote connector with OAuth sign-in | Press **Connect**; the page reuses or creates your account |
| Claude Code | Plugin: connector + skill + slash commands | Created on first use, saved in `~/.spareflops/config.json` |
| Any other MCP client | Remote URL, or the local `spareflops-mcp` server | Bearer key, or auto-created |

### claude.ai (web, desktop, mobile): remote connector

1. In Claude: **Settings → Connectors → Add custom connector**, name it SpareFlops, and paste
   `https://mxmcqczkvciotfknrpab.supabase.co/functions/v1/mcp`
2. Claude opens the SpareFlops connect page. Press **Connect**: it reuses the account in this browser or creates one. "Use a different account" takes a key instead.
3. That's it. To disconnect, remove the connector in Claude.

How it works: the connector is a Supabase Edge Function (`remote/supabase/functions/mcp/index.ts`) speaking MCP over Streamable HTTP, with OAuth 2.1: dynamic client registration, authorization code with PKCE (S256), 24-hour access tokens and rotating 90-day refresh tokens. Discovery starts from the `401` challenge's `resource_metadata`; authorization-server metadata is served at `https://mxmcqczkvciotfknrpab.supabase.co/functions/v1/mcp/.well-known/oauth-authorization-server` and `/.well-known/openid-configuration`. The approval page is `site/connect.html`. Codes and tokens are stored only as SHA-256 hashes (`supabase/migrations/0003_oauth.sql`). Other MCP clients can skip OAuth and send `Authorization: Bearer sfb_…` with an account key.

### Claude Code: plugin

1. Install [uv](https://docs.astral.sh/uv/). The plugin starts its MCP server with `uv run`.
2. In Claude Code:
   ```
   /plugin marketplace add cefiljoseph/spareflops
   /plugin install spareflops@spareflops
   ```
   Leave the key empty. The connector creates an account the first time Claude uses SpareFlops and saves it in `~/.spareflops/config.json`, which is the same file the node CLI uses. To use an existing account, paste its key (`sfb_…`) instead.

This adds the five tools, a skill (when to offload, the one-time warning, naming the model, reporting bad replies) and the commands `/spareflops:offers` and `/spareflops:usage`.

Other MCP clients (Claude Desktop, etc.): `pip install "git+https://github.com/cefiljoseph/spareflops#subdirectory=connector"`, then run `spareflops-mcp`. Set `SPAREFLOPS_API_KEY` to use an existing account; otherwise one is created. Or point the client at the remote connector URL above.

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

## Apply the database migrations

Apply `supabase/migrations/0001_init.sql` through `0004_free.sql` in order. Choose one:
- **Dashboard:** SQL Editor → paste each file → Run.
- **CLI:** `supabase link --project-ref <ref>` then `supabase db push`.

The migrations create pgcrypto in the `extensions` schema if it's missing. They also generate the HMAC secret and the address-hash salt inside the database. No secret is in this repo, and none should ever be. Re-running `0004_free.sql` is safe: secrets and tuned limits are kept.

## Run the tests locally

You need Postgres 16+ server binaries (`initdb`, `pg_ctl`), Node 22 (for the remote connector tests), Python 3.10+, `pip install pytest psycopg[binary] "mcp>=2.3,<3"` and `pip install -e node`.

```bash
python3 -m pytest -q tests
```

`tests/localstack.py` starts a throwaway Postgres, creates the Supabase `anon`/`authenticated` roles, and applies every migration. It then serves `POST /rest/v1/rpc/<fn>` like PostgREST: every call runs as `anon`, with `request.headers` set, so the CLI and connectors use the same HTTP path as against Supabase. Run `python3 tests/localstack.py` to get a local coordinator for manual testing.

The end-to-end test runs `spareflops start --model …` on a fresh machine (the quickstart). It then drives the stdio connector, with no key configured, through the official MCP client: `find_offers → run_job → get_usage → get_job`. It checks:
- the account was auto-created and saved with mode 0600
- the prompt was deleted
- the HMAC receipt verifies
- no money field appears anywhere
- stats and contributors show the work

The remote connector tests run the full OAuth 2.1 flow with the official MCP client.

The negative tests cover:
- wrong keys, and the old priced RPCs being gone
- fair-use limits: daily jobs and characters, prompt and reply size
- the per-address account limit, including a forged `x-forwarded-for`
- routing: fastest first, then least busy, never your own node
- report and strike hiding
- stale and failed jobs
- a remote backend being refused
- RLS and the exact grant list, and that `security_overview` can't be read by clients
- the real sandbox probe
- no money words in user-facing files

## Layout

```
supabase/migrations/               coordinator: tables, RLS, RPCs (0004_free.sql = the free model)
node/                               volunteer CLI + daemon (stdlib only): spareflops
connector/                          Claude connector, MCP over stdio: spareflops-mcp
remote/                             Claude connector, MCP over HTTP + OAuth (Supabase Edge Function)
plugin/                             Claude Code plugin (server copy, skill, commands)
.claude-plugin/marketplace.json     lets `/plugin marketplace add` find the plugin
site/                               website (GitHub Pages)
tests/                              local Postgres + PostgREST-style shim, e2e + negative tests
docs/                               history: DECISIONS, MONETISATION, team debate rounds (FREE.md supersedes them)
```

`plugin/server/spareflops_mcp.py` is a copy of `connector/spareflops_mcp.py`, because a plugin can only ship files inside its own folder. A test fails if the two differ.

## License

MIT
