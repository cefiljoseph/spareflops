# Round 2 — Product Designer

## 1. Agree
- **Engineering:** outbound-only nodes, the coordinator serves the real site, a job is a prompt and never code, `status` comes only from heartbeats under 60 s old, speed is measured by us. These are the facts the UI needs to stay honest.
- **Business:** never say "cheapest", and show sellers their break-even before they list. Per-token 8B on one card loses money, so the Sell page must say that rather than hide it.
- **PM:** auto-route by default, `offer_id` as an override. Bill on our own token count, with the seller's count kept only as a fraud signal; a 1.25× tolerance would be a published inflation allowance. Repeat buyers in week 2 as the north-star metric.

## 2. Disagree
- **Engineering, command names.** `spareflops-node init|run` should be one command, `spareflops`, with verbs (`init`, `check`, `offer`, `start`, `status`, `pause`, `earnings`, `logs`). Sellers type it more than any other part of the product, and `check` is the trust moment because it shows the sandbox proving itself.
- **Engineering, a "verified" badge.** No badge in v1. A badge claims more than probabilistic canaries can prove. Show the count instead: "Canary checks: 14 of 14 passed", or "None yet" before any run.
- **Business, "drop small models".** Keep 8B. Connector bulk tasks need it. Business is right that it doesn't pay sellers, so the estimator says that in plain words instead of us removing the tier.
- **PM / Engineering, auto-route wording.** Auto-routing is fine, but `quote_job` must name the offer it picked (model, card, region, price) before `run_job`. "Cheapest online" is never a hidden choice.

## 3. What I concede and change
- **Consent (PM was right).** The site asks once per account. The connector restates the warning in every quote, because agents run where the user never saw the site.
- **Disclosure wording.** In v1 the relay means two parties can read the prompt, so my Round 1 line ("the seller's machine reads it") was incomplete. New copy, used everywhere:
  > **Two parties can read this prompt: the seller's machine that runs it, and SpareFlops' server that passes it along. Neither keeps it after the job is paid. Don't send passwords, keys or private data.**
  "Neither keeps it" stands only if Engineering ships the delete-after-settlement behaviour and tests it. If not, we cut that sentence.
- **Copy for "peer-to-peer".** On the site: "Peers supply the compute. One server matches jobs and keeps the ledger." Every "torrent" or "decentralised" claim comes off v1 pages.
- **Break-even in the estimator (Business).** Add a power-price field (₹/kWh, default 8) and a utilisation slider, and print a line such as "At 20% busy, this card earns about $30 a month after power." Every figure is labelled "estimate".
- **RAM.** I move from waitlist to CPU inference per hour, labelled beta, on the same node and the same job flow. The RAM tab lists hourly offers. Whole-machine rental stays a waitlist line.
- **Minimum charge.** Each quote shows "Minimum $0.001 per job" on its own line, and the meter shows "Charged the $0.001 minimum" when it applies.
- **Tests.** Break-ui cases are added to the website tests: 1 offer, $0.0001 prices, a 30-character seller name, zero nodes online, and an INR figure with Indian digit grouping (₹1,23,456).

## 4. Votes
a) RAM in v1: **CPU inference per hour only**, beta label; whole-machine rental stays a waitlist line.
b) Sell page: **offers only from measured nodes**; install-first page, with the estimator kept and its assumptions printed.
c) Routing: **through the coordinator**, with the two-parties disclosure wording above.
d) GPU lead: **24B–70B on the rate card**; 8B stays listed and is the connector's default for bulk tasks.
e) Website: **served by the coordinator**; the artifact stays a demo labelled "Sample data".
f) INR: **yes, beside USD** for India-region viewers, shown as "≈ ₹" with the rate's date; the ledger stays in USD.
g) Minimum charge: **yes, $0.001 per job**, shown in every quote and in the meter.
