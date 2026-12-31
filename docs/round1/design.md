# Round 1 — Product Designer: one experience across site, node and Claude

**Position in one line:** the product is a *promise kept three times* — the node does only what it says, Claude never spends without a quote, the site shows only what was measured. Every surface uses the same nouns: **offer, job, quote, spend cap, node, earnings**.

## 1. Key flows (T = trust moment, F = failure moment)

**Seller: install → first earnings**
1. Site "Sell" page leads with one install command, not a form. (T: the page says exactly what the node can touch.)
2. `spareflops init` detects GPU/VRAM, links the account with a short device code. (F: no supported GPU → says so and offers mock mode; no sandbox runtime → names the one command to fix it.)
3. `spareflops check` runs a sandbox self-test and a 30-second benchmark. (T: prints "job could not read ~/ ✓" — the proof, not the claim.)
4. `spareflops offer` sets model and prices; prints only models that fit VRAM, shows market median beside the price prompt.
5. `spareflops start` → offer appears on the site as **New** within a minute. (F: coordinator unreachable → "Offline, retrying every 30 s", never a fake "Live".)
6. First job served → a single line in the terminal and on the Account page: tokens, gross, fee, net. (T, and the one delight moment: plain text, no confetti.)
7. Earnings clear after the holdback; payout schedule shown with date. (F: canary check failed → offer paused, reason given, how to appeal.)

**Buyer: website**
1. Rate sheet → pick offer → **Get a quote** (input estimate, max cost). (T: prompt-exposure notice shown once, before the first job, with a checkbox.)
2. **Run job** with spend cap prefilled to the quote. Reply streams; meter shows tokens and cost. (F: node drops → "Retried on another node" or "Not charged. $0.0031 released." in the meter itself.)
3. Account → Activity row matches the ledger to the cent. API key and connector setup live here.

**Buyer: Claude connector**
1. User asks Claude for bulk work. Claude calls `find_offers`, then `quote_job`. (T: Claude states model, hardware, region, max cost, and that a third party's machine reads the prompt — before spending.)
2. User confirms → `run_job` with `max_cost_usd`. (F: insufficient balance → link to top-up, no partial run; cap reached → output so far, labelled truncated.)
3. Result is attributed: "Reply from Qwen 2.5 14B on a seller's RTX 4090 (India). 1,240 tokens, $0.0002." Claude never presents it as its own answer.

## 2. Seller node interface

CLI only in v1. One binary/script, verbs not flags, every output line answers "what happened, what next".

```
$ spareflops init
Found NVIDIA RTX 3060, 12 GB. Docker 27.1 found (used as the sandbox).
Link this machine: open spareflops.app/link and enter  KQ7-M2D
Linked to arjun@… as node "rig-in-pune".

$ spareflops check
Sandbox  job could not read your home folder        ok
Sandbox  job could not reach your local network     ok
Speed    llama-3.1-8b Q4: 57 tok/s (30 s benchmark) ok

$ spareflops offer
Models that fit 12 GB: llama-3.1-8b, qwen-2.5-7b
Model: llama-3.1-8b
Input price per 1M tokens  [market median $0.04]: 0.03
Output price per 1M tokens [market median $0.09]: 0.07
Hours open (local time) [00:00-24:00]: 23:00-09:00
Saved. You keep 90%: $0.063 per 1M output tokens.

$ spareflops start
Online. Listed as New. Serving 23:00-09:00 IST. Ctrl-C or `spareflops pause` to stop.
23:41  job 7f3a  412 in / 980 out  earned $0.000061
```

Other verbs: `status` (online/offline, last heartbeat, jobs today, earnings), `pause` / `resume`, `earnings` (table that matches the site), `logs` (job ids and token counts only, never prompt text), `uninstall` (removes sandbox images and the key). `--backend mock` is a visible flag and the status line says "Mock backend: replies are echoes" so test nodes can't masquerade.

**Local dashboard: not in v1.** The site's Account page already shows node status and earnings; a second UI doubles the honesty surface to keep correct. Revisit for S2 (multi-card owners) with a read-only localhost page.

## 3. Connector UX

Tool names are verb_noun, descriptions say cost and consequence:

| Tool | Description |
|---|---|
| `find_offers` | List live GPU offers for an open model, cheapest first. Free, no job created. |
| `quote_job` | Estimate the maximum cost of a prompt on one offer. Free, no job created. |
| `run_job` | Run a prompt on a seller's machine and charge up to `max_cost_usd`. The seller's hardware processes the prompt: never send secrets. Ask the user before calling. |
| `get_job` | Status, output and final cost of a job. |
| `get_wallet` | Balance, spend cap and recent jobs. |

I align with PM's set but rename `list_offers`→`find_offers`, `quote`→`quote_job`, `balance`→`get_wallet` so each name reads as an action on a noun the site also uses.

> **User:** Summarise these 40 support tickets with a cheap open model.
> **Claude:** Cheapest fit is Llama 3.1 8B on an RTX 3060 in India, $0.03 in / $0.07 out per 1M. All 40 tickets come to at most **$0.0011**. That seller's machine will read the tickets, so skip any with customer data you can't share. Run it?
> **User:** Yes.
> **Claude:** Done. 40 summaries below, from Llama 3.1 8B on the seller's RTX 3060. Cost $0.0009 of your $0.0011 cap; wallet $4.21.

## 4. Website changes (visual direction kept)

1. **Sell becomes "Run a node"**: install command and the four CLI steps first; the listing form is removed. Offers are created by the node from measured hardware, so nobody can list a 4090 they don't own. Keep the earnings estimator, with its assumptions printed under it.
2. **Playground becomes a real job**: "Try a prompt" → **Get a quote / Run job**, spend cap field, prompt-exposure notice once, failure and refund states in the meter.
3. **Account gains**: Nodes (status from heartbeat, "last seen 4 min ago"), API keys, "Use from Claude" setup, spend cap, earnings with gross/fee/net, payout method (UPI field disabled, labelled "after launch").
4. **Status line** reads "Live, 31 nodes online, updated 14:02" from heartbeats; "Sample data" if not. Drop middle-dot joins.
5. **Uptime** shown only after 7 days of measurement; before that "New". Speed labelled "measured".
6. **RAM tab stays but reads "Coming after the GPU market"** with a waitlist, if PM keeps RAM out of v1. No fake RAM listings in live mode.
7. **Hosted-API comparison**: cite dated sources or remove. "Rough illustrative figures" undermines the honesty promise.
8. **New home section "Use it from Claude"** with the connector install, beside the existing How it works.
9. Logo glow already gone; keep the 2×2 mark flat. No new colour except state colours.

## 5. Skill rules applied / rejected

**Applied**
- *frontend-design / taste-copywriting:* one name per action through the flow (Quote → Run job → "Job finished"); errors say what happened and the fix, never apologise; never invent outcomes — earnings say "estimate" with inputs; no middle-dot meta strings.
- *impeccable modes:* Home = Persuade; markets, Account and CLI = Operate (standard controls, density, no costume). *onboard:* time-to-value — seller aha is the first earned line, buyer aha is a reply costing under a cent; empty states point to the next command. *harden:* offline, timeout, insufficient balance, cap hit, 0 offers, INR formatting via locale.
- *break-ui:* test rate sheet with "1 offer", $0.0001 prices, 30-char seller names, "2× RTX 3090 48GB", zero nodes online.
- *emil-design-eng:* frequency gate — rate sheet refresh and CLI get zero motion; dialog open/close keeps its existing 200–250 ms ease-out.
- *ui-ux-pro-max:* 44 px targets, 4.5:1 contrast, visible focus, labels not placeholders — already met; keep as a checklist.

**Rejected**
- *impeccable operate "commit a coloured shell, grey + one accent is default":* the black/white rate card is settled and is the brand's honesty signal.
- *ui-ux-pro-max design-system generator and palette search:* direction settled; its scripts are not to be run here.
- *onboard guided tours and tooltips:* four CLI verbs and a three-step buyer flow don't need a tour.
- *impeccable's two-agent critique ceremony:* our debate rounds play that role.

## 6. Questions and challenges

**PM:** RAM is out of v1 — but the founder asked for it explicitly. Is a waitlist enough, or do we ship RAM listings as read-only "reserve interest"? Is the prompt-exposure checkbox per account or per job?
**Business:** Show INR alongside USD for Indian buyers? What is the holdback period (it's a number the seller sees on day one)? Should house nodes be labelled "Run by SpareFlops" — I say yes, always.
**Engineering:** Can the node prove the sandbox (`check`) without root on Windows/macOS, or is v1 Linux-only? Is pairing a device code (my preference) or an API key paste? Do jobs relay through the coordinator or go peer-to-peer — it changes what we can truthfully say about who sees the prompt. Can `run_job` stream to the site while the connector waits for a final result?
