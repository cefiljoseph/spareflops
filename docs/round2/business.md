# Round 2 — Business Lead

## 1. Agree
- **PM, Engineering:** v1 runs on test credits only, with a real double-entry ledger. A single coordinator, and nodes that sign offers so decentralising later is a swap.
- **Engineering:** relaying jobs through the coordinator, so we count tokens ourselves; canaries; an earnings holdback. This is the receipt I asked for, done better.
- **Design:** remove the listing form ("Run a node"); show uptime only after 7 days; cite the hosted-API comparison with dated sources or remove it; disclose prompt exposure before the first job.
- **Design:** label house nodes "Run by SpareFlops", always. Otherwise the cold-start nodes are a liveness lie.

## 2. Disagree
- **PM, the metric "median buyer price ≥40% below a hosted API":** this cannot be met for 8B. DeepInfra sells Llama 3.1 8B at $0.02/$0.04 per 1M ([OpenRouter](https://openrouter.ai/meta-llama/llama-3.1-8b-instruct)). Replace it with: *median price at or below the OpenRouter median for the same model, measured for 24B+ models*. Also: *share of active sellers whose earnings beat our published electricity estimate*.
- **PM, RAM fully out:** the founder asked for it, and it is our least-crowded lane. Engineering's narrowing makes it cheap. A RAM job is still a prompt job, not arbitrary code. It is just billed per reserved hour on a high-RAM CPU node. Same pipeline, same sandbox.
- **Design, a UPI field "disabled, after launch" on Account:** remove it. A dead payment field implies a date we can't promise. Say "Payouts: not available during the test phase".
- **Engineering, `POST /wallet/topup` in test mode:** fine, but grants must be fixed and capped per account (e.g. $5). Otherwise people will farm test credit and our demand numbers lie.

## 3. Concede and change
- **I drop "Razorpay Route escrow" as the v2 default.** Its ₹40 lakh turnover bar ([Razorpay](https://razorpay.com/docs/payments/route.md)) makes it a later option. The v2 order is: incorporate, then Cashfree/Razorpay marketplace split (whichever onboards us first). Stripe Connect only for non-Indian buyers.
- **I accept that 8B stays in the product.** It is what consumer 12 GB cards can serve, and it's what the house/echo nodes test. It just doesn't lead the rate sheet.
- **Holdback: 7 days**, shown to sellers on day one (Design asked).
- **Prompt-exposure notice:** a checkbox once per account, restated in every connector quote (Design's dialogue already does this).

## 4. Votes
a) **RAM market:** CPU inference per hour only. It is listed as its own market on the same job pipeline, with a 1-hour minimum reservation and an allow-listed model set. If Engineering says it delays the GPU end-to-end path, fall back to a waitlist that captures specs and needs. No fake listings either way.
b) **Sell page:** offers only from measured nodes.
c) **Routing:** through the coordinator in v1.
d) **GPU lead:** 24B–70B leads the rate sheet; 8B is listed but not the headline.
e) **Website:** served by the coordinator; the artifact stays as a labelled "Demo / sample data" version.
f) **INR:** yes. Show INR next to USD with the conversion rate and its date. Settlement and ledger stay in micro-USD.
g) **Minimum charge:** yes. $0.001 per GPU job (cost = max(metered, $0.001); spend cap must be ≥ minimum), and a 1-hour minimum for RAM. The point is spam and ledger-noise control, not revenue.

## 5. Who owns real-money compliance
**Business owns it.** That means: incorporation; payment-partner onboarding; counsel sign-off on ToS, the acceptable-use policy and the seller agreement; a chartered accountant on GST, TDS under 194-O and the operator's GST TCS; the seller KYC policy (PAN/Aadhaar via the payment partner before the first payout); a sanctions block; a grievance contact.

**Engineering owns the hooks, built now behind a `real_money=false` flag:**
- per-seller `kyc_status`, with payouts blocked unless it is verified;
- holdback clearing after 7 days;
- a payout export (CSV of net earnings, fee, TDS column);
- a top-up webhook interface;
- refund-to-source.

Real money switches on only when Business signs a go-live checklist. No engineer flips it alone.
