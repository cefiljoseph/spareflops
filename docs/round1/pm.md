# Round 1 — Product Manager: what ships first, and why

**Position in one line:** v1 is a *GPU-token market with one central coordinator*, sold through a Claude connector and supplied by an installable seller node. The website is the storefront and ledger, not the product. RAM-by-the-hour and torrent-style discovery wait.

## 1. Personas

**Buyers**
- **B1 — Riya, indie dev in Bengaluru.** JTBD: push 2M tokens of evals/summaries through Qwen or Llama far cheaper than a hosted API. Trust trigger: a quote before the job, a hard spend cap, automatic refund on failure, and a per-node track record we measured, not the seller's claim.
- **B2 — Claude power user / agent builder.** JTBD: from inside Claude, offload cheap bulk work to an open-weight model and get results back in the chat. Trust trigger: exact model and quantisation shown, and a plain warning that a stranger's machine sees the prompt.

**Sellers**
- **S1 — Arjun, gamer with an RTX 4070/4090.** JTBD: earn from a card idle 16 h/day without babysitting it. Trust trigger: sandbox with no access to his files, his own hours and power limits, payouts (UPI) on a known schedule.
- **S2 — Small lab / cafe owner with 2–8 cards.** JTBD: monetise sunk hardware predictably. Trust trigger: earnings that reconcile with the ledger to the cent, and a clear abuse policy for what they serve.

## 2. MVP surfaces — ranked

1. **(b) Installable seller node** — no supply, no market. A single CLI/daemon (`spareflops node`) that registers, advertises one model, pulls jobs, runs them sandboxed, reports tokens. Mock/echo backend by default; llama.cpp/Ollama behind a flag.
2. **(c) Claude connector (MCP server) for buyers** — our differentiated demand channel and the founder's "installable" ask on the buyer side. Tools: `list_offers`, `quote`, `run_job`, `job_status`, `balance`. This is how B2 buys without visiting a site.
3. **(a) Website** — keep the existing prototype; repoint it at the real coordinator for rates, listings, account, seller onboarding and the ledger. It is where trust is *shown* (honest rate sheet, node stats, fees).
4. **(d) Decentralised peer discovery** — **OUT of v1.** A DHT solves problems we don't have yet and removes the one place we can enforce sandbox versions, ban fraud, settle money and answer abuse reports. Give nodes keypairs and sign offers now so a coordinator can later be one of many; run one coordinator.

**Explicitly OUT of v1:** RAM-by-the-hour market (interactive sessions, much harder sandboxing — v2, its own listing type); real money and UPI payouts (ledger is real, balances are test credit until legal clears); multi-model nodes; fine-tuning; streaming; buyer–seller chat; human-written reviews; any resale of AI subscriptions or API credits (permanent no).

## 3. User stories (MVP)

1. **Seller installs node.** Given Python 3, when Arjun runs install + `node start --backend mock`, then within 2 minutes it registers, appears in `list_offers` and on the website marked with its real last-heartbeat time.
2. **Seller sets price & hours.** Price per 1M input/output tokens and availability window are set in config; offers outside the window are not served and not listed as available.
3. **Sandboxed execution.** A job runs in a process with no network except to the coordinator and no read access to the seller's home dir; a test proves a job cannot read a file outside its workdir.
4. **Buyer quotes from Claude.** `quote(model, est_tokens)` returns cheapest live offer, price, and a max-cost figure; no job is created.
5. **Buyer runs a job from Claude.** `run_job` with a spend cap returns output, model id, node id, tokens in/out and cost; cost never exceeds the cap.
6. **Failure is refunded.** If a node drops or returns empty, the job is retried once on another node or the held amount is released in full; the ledger shows the release.
7. **Fee is correct.** For every completed job, ledger rows show buyer debit = seller credit (90%) + platform (10%), summing exactly.
8. **Honest website.** Rates and node counts come from the coordinator; any sample data carries a "sample" label; no uptime figure is shown that we did not measure.
9. **Prompt-exposure warning.** Connector and site both state that a third-party machine processes the prompt, shown before the first job.
10. **Seller earnings view.** Account page lists jobs served, tokens, gross, fee, net — matching the ledger.

## 4. 90-day success metrics
- **Supply:** 25 nodes that stay online ≥ 6 h/day for 2+ weeks (North-star input).
- **Demand:** 50 buyers who run ≥ 1 paid (test-credit then real) job; 15 who return in a second week.
- **Quality:** job success rate ≥ 97%; p50 time-to-first-token reported honestly; < 1% of jobs disputed.
- **Economics:** median buyer price ≥ 40% below a typical hosted API for the same model; median active seller earns enough to beat their electricity cost (we publish the calculation).
- **Connector share:** ≥ 40% of jobs originate from the MCP connector — validates the bet.

## 5. Top 5 risks
1. **Trust/privacy — prompts visible to strangers.** Mitigate: loud disclosure, "no secrets" guidance, optional "verified nodes" tier later; never market as private.
2. **Fraud — seller fakes the model or tokens** (serves a tiny model, inflates counts). Mitigate: coordinator counts tokens itself, random canary prompts with known-answer checks, per-node reputation from measured results, holdback period before seller credit clears.
3. **Legal — payments, KYC, tax, content liability** (India payment aggregator rules, GST, cross-border). Mitigate: test credit only until counsel signs off; acceptable-use policy; abuse reporting and node ban; seller agreement.
4. **Cold start — no buyers without nodes and vice versa.** Mitigate: we run 2–3 house nodes (clearly labelled as ours) so the connector always works; seed sellers from Indian gamer/LLM communities; buyers from Claude connector users.
5. **Quality — consumer GPUs flake** (sleep, games, home internet). Mitigate: heartbeats, auto-delist on missed beats, retry-once on another node, latency and failure rate published per node.

## 6. Questions for the debate
- **Business:** Does 10% fund refunds, canaries and house nodes? Can we hold buyer balances in India, or must it be pay-per-job? Which UPI payout partner and KYC threshold? Do we need a price floor?
- **Design:** How do we say "a stranger's machine sees your prompt" without killing conversion? How does measured reputation sit on the rate card without fake precision? What do a seller's first 2 terminal minutes feel like?
- **Engineering:** Which sandbox can we honestly promise in v1 (container, subprocess+seccomp, WASM)? Pull-based dispatch through home NATs? How does the coordinator verify token counts? Can offers be signed now so decentralisation is a later swap? Is stdio MCP enough, or do claude.ai users need a remote connector?
