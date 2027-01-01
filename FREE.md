# SpareFlops goes free and open source

Decision by the founder, 1 January 2027: SpareFlops launches as a **completely free, open-source platform** to get adoption and engagement first. Nobody pays, nobody earns. People donate spare GPU and RAM time; anyone can run open models on it. Security stays watched closely.

This file supersedes every pricing, fee, wallet and payout decision in DECISIONS.md and MONETISATION.md (kept in docs/ for history).

## What is removed (product and code)
- Wallets, balances, test credit, top-ups, spend caps, quotes with costs, minimum charges, prices on offers, the 10% fee, the 90/10 split, seller earnings, holdbacks, payouts, KYC, INR conversion, RAM reservations and hourly prices.
- RPCs dropped: `quote_job`, `reserve_ram`, `get_wallet`, `set_offer` price arguments. The ledger and reservations tables stay in the database, unused (history of the test phase); nothing reads or writes them.
- Any "$", "₹", "credit", "earn", "pay", "fee", "price" wording in the website, connect page, connectors, skill, CLI and README.

## The new core loop
1. **Someone shares hardware:** `pip install …` then `spareflops start --model llama-3.1-8b`. If the machine isn't set up yet, `start` creates a contributor account, runs the check, registers the node and publishes an offer by itself, printing what it did. Existing verbs (`init`, `check`, `offer`, `status`, `pause`, `logs`, `uninstall`) still work; `earnings` becomes `stats` (jobs and tokens served).
2. **Someone uses it:**
   - Website: a **"Try it now"** box on the home page, above the fold. Type a prompt, press Run. If the browser has no account, one is created silently and kept in the browser. The reply appears with the model, the machine and the time it took.
   - Claude (claude.ai): add the connector, press **Connect** on the SpareFlops page. No key to copy: the page reuses the browser's account or creates one silently. "Use a different account" reveals a key field.
   - Claude Code: install the plugin; if no key is set, the connector creates an account on first use and stores it in `~/.spareflops/config.json`.
3. **Recognition instead of money:** public stats (jobs served, tokens served, machines online) and a contributors list (node name, hardware, jobs served). Opt-in display name only; no personal data.

## Security: what we keep and add
Kept: sandboxed jobs (prompts, never code), loopback-only model backends, prompt deletion after a job, hashed keys and tokens, RLS with no client table access, OAuth 2.1 for claude.ai, no credit reselling (only hardware people own).

New fair-use limits (in `app_config`, tunable without a deploy):
| Key | Value | What it limits |
|---|---|---|
| `jobs_per_account_day` | 200 | jobs an account can run per UTC day |
| `chars_per_account_day` | 1,000,000 | prompt characters per account per UTC day |
| `max_prompt_chars` | 20,000 | one prompt |
| `max_output_tokens` | 2,048 | one reply |
| `accounts_per_ip_hour` | 20 | new accounts from one address per hour (best-effort, from request headers; stored only as a salted hash) |
| `max_queued_per_node` | 20 | queued jobs per node; beyond it, route to another node or refuse |
| `report_hide_threshold` | 3 | distinct reports that hide a node until reviewed |

New RPC `report_job(p_api_key, p_job_id, p_reason)`: the person who ran a job can report its reply (harmful, wrong model, spam, other). One report per job. A node with `report_hide_threshold` distinct reporters, or 5 strikes, is hidden from `list_offers` and routing (`nodes.hidden = true`) until the owner reviews it.

Owner monitoring: a view `public.security_overview` (no grants to anon/authenticated; readable in the Supabase dashboard and by Claude through the Supabase connector) with, per day: new accounts, jobs, prompt characters, top 10 accounts by jobs, nodes with strikes or reports, hidden nodes, and accounts that hit a limit.

## RPC surface after this change
| RPC | Change |
|---|---|
| `create_account(p_display_name)` | no credit; per-address rate limit; display name optional (default "Guest") |
| `register_node(...)` | unchanged |
| `set_offer(p_node_key, p_market, p_model)` | no prices |
| `heartbeat`, `claim_job`, `fail_job` | unchanged |
| `list_offers(p_market, p_model)` | no price fields; hides `hidden` nodes; adds `queued` count; sorted by measured speed, then fewest queued |
| `market_stats()` | no money fields; adds `jobs_today`, `tokens_served_total`, `contributors` |
| `run_job(p_api_key, p_prompt, p_model default null, p_offer_id default null, p_max_output_tokens default 512)` | no cap; picks the best online offer for the model (fastest, least busy, never your own node) unless an offer is given; enforces fair-use limits; returns `job_id`, the chosen offer and the prompt warning |
| `complete_job(...)` | no billing; still counts estimated tokens, records strikes, signs a receipt without money fields, deletes the prompt |
| `get_job(p_api_key, p_job_id)` | no cost fields; adds `seconds` (claimed→finished) |
| `get_usage(p_api_key)` | replaces `get_wallet`: today's jobs and characters vs limits, recent jobs, your nodes and what they served |
| `report_job(...)` | new |
| `contributors()` | new, public: top nodes by jobs served (node name, hardware, region, jobs, tokens) |
| OAuth RPCs | unchanged |

## Connector tools (remote and stdio, same names)
`find_offers`, `run_job` (required: `prompt`; optional `model`, `offer_id`, `max_output_tokens`, `wait_seconds`), `get_job`, `get_usage`, `report_job`. Rules in the instructions: before the first job in a conversation, tell the user once that the volunteer's machine and SpareFlops' server can read the prompt, and don't send secrets; label results with model and machine; say when a node is mock; report clearly harmful replies with `report_job`.

## Website
Home leads with "Try it now" (prompt box, model picker defaulting to the best online model, Run). Pages: Home, Use it (GPU and RAM beta lists, no prices), Share your GPU (the one command first), Contributors (leaderboard + stats), Account (usage vs limits, your nodes, your key with show/copy, connect Claude). Same rate-card visual system.
