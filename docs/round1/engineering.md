# Engineering Lead: Round 1 proposal

Environment checked: Python 3.13, Node 22, `cryptography` 50, `mcp` 2.3 (v2 API: `from mcp.server.mcpserver import MCPServer`, not FastMCP), uvicorn/starlette present. Docker CLI exists but **no daemon**; `unshare -rn` **works** (user + network namespaces), so we can prove "job has no network" in tests here.

## 1. Architecture: "decentralised like a torrent"

| | A. Central coordinator | B. Hybrid: tracker+ledger central, P2P transport | C. Full P2P (libp2p DHT) |
|---|---|---|---|
| Complexity | Low | Medium (signed tickets/receipts, direct connections) | High (DHT, gossip, no Python libp2p of quality) |
| Trust / metering | Coordinator sees traffic, counts tokens itself | Needs signed seller receipts + buyer countersign + spot checks | Needs on-chain or federated settlement |
| Payments | Simple ledger | Same central ledger | Hard; pushes toward crypto (out of scope) |
| NAT | Solved: sellers only dial **out** | Needs hole-punching or relay fallback | Same, plus bootstrap nodes |

**Recommend for v1: A in practice, B in the interfaces.** The coordinator is tracker + ledger + relay. Sellers make only outbound HTTPS calls (long-poll), so home machines behind NAT/CGNAT (normal in India) just work. Payments need a central ledger anyway, and relaying lets the coordinator count tokens itself, which is our main anti-fraud lever.
Path: **v2 (B)**: the coordinator issues a signed *job ticket* (escrow already held). The buyer's connector sends the prompt straight to a reachable seller. The seller returns an Ed25519-signed receipt, the buyer countersigns, and the coordinator settles. Relay stays as the fallback. **v3 (C-lite)**: offers are signed by node keys, so they can be gossiped/DHT-published for discovery while settlement stays central or federated. Honest copy: in v1 "peer-to-peer" means peers supply the compute, not that there's no server.

## 2. Components and interfaces
Money is stored as **integer micro-USD**. Prices are micro-USD per 1M tokens. SQLite (stdlib). Coordinator is stdlib `ThreadingHTTPServer`.

**Coordinator API** (`/v1`, JSON)
- `POST /nodes/register` (seller bearer key) `{pubkey, market:"gpu"|"ram", model, hw:{gpu,vram_gb,ram_gb,cpu}, region, price:{in_per_m, out_per_m}|{per_hour}}` → `{node_id}`
- `POST /nodes/{id}/heartbeat` (node-signed) `{busy, backend_ok}` → `{ok}`
- `GET /nodes/{id}/jobs/next?wait=25` (node-signed, long-poll) → `{job_id, model, messages, max_tokens, temperature, seed, deadline}` or 204
- `POST /jobs/{id}/result` (node-signed) `{output, finish_reason, usage_reported:{in,out}}`
- `GET /offers?market=gpu&model=` → `[{offer_id, model, hw, region, price, status:"online"|"offline", last_seen, tps_measured|null, jobs_done}]`. `status` comes only from heartbeats under 60s old. `tps` is measured by the coordinator, never self-reported.
- `POST /jobs` (buyer bearer) `{offer_id?|model, messages, max_tokens, max_spend_micro}` → `{job_id}`. Escrow hold = worst-case cost.
- `GET /jobs/{id}?wait=60` → `{status, output, usage:{in,out}, cost_micro}`
- `GET /wallet` → `{balance_micro, held_micro, ledger:[…]}`. `POST /wallet/topup` exists **only in test mode** (flag). Real top-ups come later via a payment webhook.

**Settlement** (one SQLite transaction, double-entry): buyer −cost, seller +⌊0.9·cost⌋, platform +remainder, escrow released. Invariant test: every job's entries sum to 0.

**Seller node** (`spareflops-node init|run`): generates an Ed25519 key into `~/.spareflops/node.key` (0600), registers, heartbeats every 15s, long-polls for jobs, sends each job to the backend, posts the result. One job at a time by default.

**Buyer connector**: an MCP server (official `mcp` SDK). **stdio** transport, packaged as a Claude Code plugin (`.claude-plugin/plugin.json` + `.mcp.json`). Streamable-HTTP for a claude.ai remote connector comes later. Tools: `list_offers(market, model?, max_price_out?)`, `run_job(prompt|messages, model?, offer_id?, max_tokens, max_spend_usd)`, `job_status(job_id)`, `wallet()`. The buyer key comes from the env `SPAREFLOPS_KEY`, never from a tool argument.

**Website**: the artifact can probably not call an arbitrary host (sandbox/CSP), so the coordinator also **serves the site at `/`**. The JS gets a data-source switch: same-origin `/v1` when served by the coordinator, the artifact DB or sample data otherwise, labelled "Sample data" as today.

## 3. Security
- **Auth**: buyer/seller API keys are random 32 bytes, stored as SHA-256. Nodes sign `method|path|ts|sha256(body)` with Ed25519 (headers `X-SF-Node/Ts/Sig`). Requests are rejected on skew over 60s, and a nonce cache blocks replays.
- **Faked token counts**: the coordinator relays the text, so it counts tokens itself. Billed = min(reported, 1.25 × coordinator estimate). Nodes that keep over-reporting get flagged. Later we ship each model's `tokenizer.json` and count exactly.
- **Faked outputs / model swap**: canary jobs at temperature 0 with a fixed seed and known reference outputs per model, sent at random and indistinguishable from real jobs. Seller earnings are held for N days for disputes. Reputation = canary pass rate. Detection is probabilistic; we say so.
- **No credit reselling (hard constraint)**: backend `base_url` must be loopback or a unix socket. Remote hosts (api.openai.com, anthropic, etc.) are refused in config. A determined seller could still proxy locally, so we back this with ToS, canary fingerprinting and latency checks. We can't fully prove it technically.
- **Buyers abusing sellers**: in v1 a job is *a prompt*, never code. The model server runs in a container/namespace with **no network** (Docker `--network none` + unix socket, or `unshare -n`), plus caps on max_tokens, wall-clock deadline, memory, and one concurrent job. Only the agent process talks outbound, and only to the coordinator.
- **Privacy (must be disclosed in UI)**: the seller's machine and the v1 relay both see prompts in plaintext. No E2E encryption is possible when a stranger's GPU runs the model.
- **Secrets**: keys live in 0600 files/env, are never logged, and prompts are not stored after settlement (only hashes + usage).

## 4. Model backends
Interface: `generate(messages, max_tokens, temperature, seed) -> {text, usage:{in,out}}`.
- `echo` (tests): deterministic. It returns the last user message truncated to max_tokens. Tokens = whitespace split. Runs as a subprocess under `unshare -rn` to prove it has no network.
- `ollama` (`POST 127.0.0.1:11434/api/chat`), `llamacpp` (OpenAI-compatible `/v1/chat/completions`): behind config, untested here, labelled as such.

## 5. Build plan (next step)
```
repo/
  pyproject.toml            # deps: cryptography, mcp (both already installed)
  spareflops/common/        # crypto.py (ed25519 sign/verify), money.py, schema.py
  spareflops/coordinator/   # server.py (http.server), db.py (sqlite), ledger.py, offers.py, static/ (site)
  spareflops/node/          # agent.py, sandbox.py, backends/{echo,ollama,llamacpp}.py
  spareflops/connector/     # mcp_server.py (stdio)
  plugin/                   # .claude-plugin/plugin.json, .mcp.json
  tests/                    # test_ledger.py, test_auth.py, test_e2e.py (unittest, stdlib)
```
**E2E test (`test_e2e.py`)**: start the coordinator on a random port with a temp DB in test mode. Create seller + buyer keys and top up the buyer $5. Start a node (echo backend, $0.20 in / $0.60 out per M), then poll `/offers` until it shows online. Spawn the MCP connector via `mcp` `stdio_client` + `ClientSession`, call `list_offers` (offer is present), then `run_job` (expected echo text). Assert: usage equals the known token counts; `cost = ceil(in·pin + out·pout)/1e6`; buyer balance −cost exactly; seller +⌊0.9·cost⌋; platform +rest; ledger sums to 0.
**Negative tests**: bad or replayed signature → 401; inflated usage is capped; insufficient balance → 402 and no job; a node that misses heartbeats becomes "offline"; a remote `base_url` is refused; the sandboxed backend can't open a socket.

## 6. Questions and challenges
**PM**: (1) Is the RAM market "rent a whole machine to run arbitrary code"? That needs microVMs (Firecracker/gVisor) plus egress abuse control and is not safe for v1. I propose v1 RAM = **CPU inference of big models / long context jobs only**, priced per hour of exclusive use. (2) Do we need streaming in v1? (3) Does "any seller for model X" auto-route by price, or does the buyer always choose?
**Business**: (1) v1 runs only on **test credits**. Real money needs KYC, GST, payout rails (UPI via Razorpay/Cashfree), an earnings hold period and a fraud reserve. Who owns that? (2) Liability for what buyers generate on sellers' machines. (3) A minimum job charge, since 10% of 30 micro-USD is nothing.
**Design**: (1) Show "online" only from real heartbeats, and show "tps measured by us" vs "—". (2) Add the plaintext-prompt disclosure at the run-job step. (3) Add a canary/verified badge with no fake numbers. (4) The site moves to coordinator hosting, so the artifact version stays an explicitly labelled demo.
