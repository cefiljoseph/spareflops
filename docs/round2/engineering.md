# Round 2: Engineering Lead

## 1. Agree
- **PM**: auto-route to the cheapest online offer for the model (`offer_id` optional override); retry once on another node, else release the hold in full.
- **Business**: fixed, capped test grant ($5 per account, once), no per-call top-up; `real_money=false` flag that only a signed go-live checklist flips; 7-day holdback; no tokens or crypto.
- **Design**: one vocabulary; node CLI over a form; "New" until 7 days measured; offline status never shown as live; the reply is attributed to model and hardware.

## 2. Disagree
- **Design (`check` says "job could not read ~/")**: a network namespace alone does not stop reads. The claim is only true if the backend runs with a mount namespace (tmpfs over `$HOME`, read-only model dir) or in a Docker container. I tested `unshare -rmn` + tmpfs here: home hidden, network unreachable. `check` must run those real probes and print what it observed. On macOS/Windows v1 runs **mock only, labelled "sandbox not verified"**. Linux is the only verified seller platform in v1.
- **Business (webhook interface + refund-to-source in v1)**: I'll build `kyc_status`, holdback clearing and the payout CSV behind the flag. A webhook or refund path with no real provider behind it is untestable fiction, so it waits for v2.
- **Design (streaming in the meter)**: no streaming in v1. The relay returns the final result; the meter updates once at the end. The connector can't stream to Claude anyway.

## 3. Concessions and changes
- **Billing (PM is right)**: we relay every byte, so **we bill our own count**. The seller's figure becomes a fraud signal only: more than 2% divergence counts as a strike. This needs the model's real tokenizer plus chat template. `tokenizers` is pip-installable, so the model allow-list ships a `tokenizer.json` per model. **A model with no bundled tokenizer can't be listed.** The echo backend uses an exact whitespace tokenizer.
- **Signed usage receipt (Business)**: adopted. At settlement the coordinator signs `{job_id, node_id, model, tokens_in, tokens_out, cost_micro, seller_micro, fee_micro, ts}` with a platform Ed25519 key, and the receipt includes the node's own signed usage report. It is returned by `get_job`, shown on Account, and verifiable offline.
- **Design's names**: adopted. CLI `spareflops init|check|offer|start|status|pause|resume|earnings|logs|uninstall`; tools `find_offers`, `quote_job`, `run_job`, `get_job`, `get_wallet`. Device-code linking adopted (`POST /link/start` → code, `POST /link/confirm`), with API-key paste as the headless fallback.
- **Minimum charge**: `cost = max(metered, 1000 micro)`, hold = max(min, worst case), and `run_job` rejects `max_cost_usd` below the minimum.
- **House nodes**: an `operator:"spareflops"` field that always renders "Run by SpareFlops".

## 4. Votes
a) RAM in v1: **CPU inference per hour only, beta.** It reuses the same job pipeline and adds a reservation entity (min 1 h, hold per hour). It is built after the GPU end-to-end test passes, and is the first thing cut if it slips; the fallback is a waitlist.
b) Sell page: **offers only from measured nodes** (`check` benchmark sets measured speed).
c) Routing: **through the coordinator.**
d) GPU lead: **24B–70B leads**; 8B is allowed (the test and house nodes use it).
e) Website: **served by the coordinator**; the artifact is a labelled demo.
f) INR: **display only**, from a dated rate in config (no live FX fetch); the ledger stays in micro-USD.
g) Minimum charge: **$0.001 per GPU job; 1 h for RAM.**

## 5. Packaging the buyer side
| Form | Can | Can't |
|---|---|---|
| **Local stdio MCP server** | Works in Claude Code and Claude Desktop; key from env; **fully testable here** with the `mcp` 2.3 client | Not reachable from claude.ai web or mobile |
| **Remote HTTP MCP** (streamable HTTP at coordinator `/mcp`) | Works from claude.ai web and mobile as a custom connector; same tool code, different transport | Needs a public HTTPS host and OAuth. Here we can only test it on localhost, not as a real claude.ai connector |
| **Claude Code plugin** | One install bundles the stdio server (`.mcp.json`), a skill and slash commands (`/spareflops:quote`) | Claude Code only; wrong vehicle for the seller daemon |
| **Skill** | Teaches Claude *when* to offload, quote first, restate exposure, attribute replies, respect caps | Has no network or tools of its own: useless without the connector |

**Recommendation: a combination around one codebase.** v1 ships one MCP server with stdio transport, inside a **Claude Code plugin** that also bundles a **skill** (usage policy) and two slash commands. **v1.1** mounts the same server over streamable HTTP with OAuth on the coordinator for claude.ai, once a public host exists. The **seller side is not a plugin**: it is a pip-installable `spareflops` CLI and daemon.
