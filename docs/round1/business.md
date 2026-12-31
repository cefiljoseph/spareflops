# Round 1 — Business Lead

Bottom line first: the GPU per-token market has almost no room on price. Our openings are India-first payments, distribution through Claude/agents, and the RAM market. v1 should move **no real money**.

## 1. Competitive landscape
| Who | What | Price signal |
|---|---|---|
| Vast.ai | P2P GPU rental by the hour | RTX 4090 median **$0.45/hr**, cheapest $0.07 ([markaicode, Dec 2026](https://markaicode.com/pricing/vast-ai-pricing/)). Vast says consumer GPUs earn hosts $0.30–0.60/GPU-hr ([Vast](https://vast.ai/article/how-much-money-can-you-earn-renting-out-your-gpu-on-vast-ai)) |
| SaladCloud | Consumer GPUs, managed containers | 4090 **$0.16–0.33/hr** ([Spheron, Sep 2026 prices](https://www.spheron.network/blog/saladcloud-pricing-2026-gpu-cost-vs-spheron/)) |
| OpenRouter / DeepInfra / Groq | Hosted open models, per token | Llama 3.1 8B: DeepInfra **$0.02 in / $0.04 out per 1M**, Groq $0.05/$0.08 ([OpenRouter](https://openrouter.ai/meta-llama/llama-3.1-8b-instruct)) |
| io.net, Akash | Crypto-token GPU networks | Token-denominated; enterprise-leaning |
| Petals, exo | Free, volunteer/home-cluster inference | No payments at all |

**Where we can win (it's a narrow gap):**
- **Buyers who can't easily pay in USD.** Indian students and indie devs without international cards. UPI in rupees is a real gap; tech is not.
- **Distribution.** A Claude connector/plugin that sends cheap bulk work (classification, summaries, extraction) to open models. No competitor lives inside the agent.
- **RAM market.** Hourly rental of 128–512 GB machines for CPU inference of big quantised models and data jobs is underserved by GPU-first players.
We will **not** beat DeepInfra on price per token for small models. Don't market "cheapest".

## 2. Unit economics
**Seller: RTX 4090 in India, Llama 8B.** Assumptions, not measurements: the system draws 0.45 kW under load; power costs ₹8/kWh (≈$0.093); ₹86 to the dollar.
- Electricity: 0.45 × ₹8 = **₹3.6/hr ≈ $0.042/hr**.
- Single-stream llama.cpp at ~120 output tok/s ≈ 0.43M tok/hr. At a competitive $0.05/M blended that is **$0.02/hr, which is below the power bill.**
- Batched serving (vLLM, ~8 concurrent) at ~1,500 tok/s ≈ 5.4M tok/hr ≈ **$0.27/hr gross**. The seller keeps 90% = $0.24, so **≈$0.20/hr net** after power. That needs *steady concurrent demand*, which a new marketplace won't have.
- At a realistic 20% utilisation, the seller nets **≈$30/month**. Selling hourly on Vast does better.
→ **Per-token selling only pays for 24B–70B models** (market price ~$0.2–0.9/M), and only on multi-GPU or high-VRAM sellers. Design must let sellers see this break-even honestly, before they list.

**Platform at 10%.** Out of 10%: payment gateway ~2%, GST 18% on our commission (≈1.8 pts if we absorb it), refunds and fraud ~0.5%. We net **~6%**. One engineer plus infra at ~$2.5k/month needs **~$42k GMV/month**. That is ~150k seller-hours at $0.27. We won't get there in year one. This is a side project until demand exists.

**Is 10% right?** Keep 10% as the headline. It's simple and it beats incumbents for sellers. Charge the gateway fee to the buyer at top-up, shown as a separate line, so our 10% isn't eaten. Revisit at 15% once we offer escrow guarantees and dispute handling.

## 3. Payments
- **The RBI constraint is real.** The PA Master Direction says a payment aggregator "shall not carry out marketplace business". Escrow must sit with a licensed PA, and non-bank PAs need ₹15 cr net worth ([RBI](https://rbi.org.in/Scripts/BS_ViewMasDirections.aspx?Id=12896)). We cannot hold a pooled wallet ourselves. A rupee wallet that pays third-party sellers looks like a semi-closed PPI, which needs a licence.
- **The right tool:** a PA's marketplace split product. Razorpay Route does split, deferred and delayed transfers to linked seller accounts, plus refund reversals. **But its eligibility needs >₹40 lakh domestic turnover** ([Razorpay Route](https://razorpay.com/docs/payments/route.md)). Day-one founders don't qualify. Check whether Cashfree Easy Split has a lower bar.
- **Escrow model (v2):** the buyer pre-authorises a top-up → Route holds it → we release per job on a signed usage receipt → payout to the seller's UPI/bank weekly, with a minimum ₹500.
- **Stripe Connect** covers non-Indian buyers. Engineering must confirm whether Stripe is onboarding new Indian accounts (I couldn't verify).
- **Crypto/tokens hurt.** India taxes VDA transfers (TDS + 30%). Tokens attract speculators, not buyers. Some payment rails and app stores penalise them, and "torrent model" plus token reads as a scam. No tokens. Decentralise the *compute and discovery*, not the money.
- **v1 recommendation:** **no real money.** Clearly labelled test credits with a fixed grant per account. Measure demand, then incorporate and apply for Route/Cashfree.

## 4. Legal / compliance
| Risk | v1 must | Can defer |
|---|---|---|
| Marketplace liability (IT Act s.79 safe harbour) | ToS, Acceptable Use Policy, named grievance contact, takedown/ban flow | Formal IT Rules compliance officer set-up once we have real users |
| Buyer abuse (CSAM, malware, spam generation) | Sandbox; model allow-list; blocked-content filter on prompts; seller can refuse; logs of job metadata (not content) | Classifier-based moderation |
| Seller sees buyer prompts | Say it plainly at checkout: "a stranger's machine processes this — don't send secrets." No privacy claims we can't keep | Confidential computing / TEEs |
| Seller KYC | None while no money moves; email plus device attestation | PAN/Aadhaar via the PA's linked-account KYC before first payout |
| Seller hardware ownership | Self-declaration: own hardware only, no employer/university machines; residential ISP and power terms are the seller's problem (said in ToS) | Audits |
| DPDP Act | Minimal data, consent notice, deletion on request, breach-notice plan. Rules roll out over 12–18 months ([YourStory](https://yourstory.com/2025/11/digital-personal-data-protection-dpdp-rules-2025-rollout-over-18-months)); penalties up to ₹250 cr | Consent-manager integration |
| Export controls / sanctions | Block sanctioned countries at signup | Screening through the PA's KYC |
| Model licences | Only models whose licences allow commercial serving (check Llama's acceptable-use and attribution terms) | — |
| Tax | — (no money) | Deduct TDS 194-O at 0.1% (5% without PAN; ₹5 lakh exemption for individuals) ([TaxAJ](https://www.taxaj.com/learn/tds-on-ecommerce-payments-194o/)); GST on commission; GST TCS as an e-commerce operator (verify rate with a CA) |

## 5. Go-to-market
**First 100 sellers:** r/LocalLLaMA and Ollama/llama.cpp Discords (people already running models at home); Indian PC-gaming and ex-crypto-mining groups with 3090/4090s; the Mac Studio/high-RAM crowd for the RAM market. The pitch is "list in one command, see your break-even honestly". Not "get rich".
**First 100 buyers (the hard side):** Indian students and hackathon teams paying by UPI (later); Claude Code / agent users via the connector for bulk cheap tasks; researchers needing 256 GB+ RAM for a few hours. The founder should seed demand by running their own batch jobs. Demand is the bottleneck, not supply.

## 6. Questions
- **PM:** Is v1 a demand test (test credits only) or a revenue product? I say test. What is the single metric: buyer jobs repeated in week 2?
- **PM:** Do we drop small models from the GPU market and lead with 24B+ and RAM?
- **Design:** Can the Sell flow show a live break-even calculator (power cost, utilisation) before listing? Can checkout carry the "a stranger's machine sees this" warning without killing conversion?
- **Engineering:** Can you produce a signed, tamper-evident usage receipt per job (tokens in/out, seller ID)? It is the basis for any future escrow release and dispute. How does the connector authenticate and cap spend? What stops a seller faking token counts or swapping in a smaller model?
- **Engineering:** "Torrent-like" discovery is fine, but payments and disputes need a central ledger. Agree?
