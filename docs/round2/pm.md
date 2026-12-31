# Round 2 — Product Manager

## 1. Agree
- **Engineering:** central coordinator as tracker + ledger + relay in v1, signed node keys and offers so v2 (direct P2P with signed tickets/receipts) is a swap, not a rewrite. Outbound-only nodes solve Indian CGNAT. Integer micro-USD, double-entry ledger, sum-to-zero invariant test. Job = a prompt, never code.
- **Business:** no real money in v1 (labelled test credits only); no tokens/crypto ever; never market "cheapest"; demand is the bottleneck, not supply.
- **Design:** "a promise kept three times"; one vocabulary (offer, job, quote, spend cap, node, earnings); Sell becomes "Run a node"; "New" instead of uptime until 7 days measured; Claude attributes every reply to the model and hardware.

## 2. Disagree
- **Engineering — billing on `min(reported, 1.25 × estimate)`.** We relay every byte, so we bill *our* count. The seller's reported count is only a fraud signal. A 25% tolerance tells sellers how much they can inflate.
- **Engineering — "buyer always chooses?"** Default is auto-route to the cheapest online offer that meets the model, with `offer_id` as an override. Agents doing bulk work will not hand-pick nodes.
- **Business — "drop small models".** 8B stays as an allowed tier: it is what connector bulk tasks (classify, extract) actually need. We just don't lead with it or promise sellers it pays.
- **Design — consent per account only.** The site checkbox can be once per account, but the connector restates "a third party's machine reads this" in every quote. Agents run in contexts where the user never saw the site.

## 3. What I concede and change
- **RAM.** Business shows per-token 8B on a single card is *below the power bill*, and the founder asked for RAM explicitly. I move from "RAM out" to Engineering's **CPU-inference-per-hour** beta: the same node, the same prompt jobs, priced per hour of exclusive use. It is the first thing cut if v1 slips. "Rent a whole machine for arbitrary code" stays out until microVMs exist.
- **Metric.** I drop "≥40% below hosted APIs" because Business's DeepInfra numbers make it false for small models. New price metric: within 1.2× of the cheapest hosted price for the same model, and the median seller covers electricity at the published assumptions. The north-star metric is Business's: **buyers who repeat a job in week 2**.
- **Tool names.** I adopt Design's set: `find_offers`, `quote_job`, `run_job`, `get_job`, `get_wallet`. I keep Engineering's rule that the key comes from env only.
- **Seller story 2.** Prices are set through `spareflops offer` with the market median shown beside the prompt, not in a config file. Sellers see their break-even before they list (Business's ask).
- **Website hosting.** The coordinator serves the real site. The artifact stays as a demo labelled "Sample data".

## 4. Votes
a) RAM in v1: **CPU inference per hour only**, labelled beta. Waitlist copy stays for whole-machine rental.
b) Sell page: **offers only from measured nodes**. The self-listing form is removed and the earnings estimator kept, with its assumptions printed.
c) Routing: **through the coordinator**. The UI says plainly that the seller and our relay both see the prompt.
d) GPU lead: **24B–70B on the rate card**. 8B is allowed and works through the connector, but is not headlined.
e) Website: **served by the coordinator**. The artifact is a labelled demo with sample data.
f) INR: **yes, shown beside USD**. USD stays the ledger unit; the INR figure uses a dated rate labelled "approx.".
g) Minimum charge: **yes, $0.001 per job** (1,000 micro-USD). It is shown in every quote, so a tiny job's real cost is never a surprise.
