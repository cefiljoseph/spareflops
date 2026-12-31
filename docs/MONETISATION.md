# Monetisation & Pricing — SpareFlops

**Summary**
1. Keep one flat **10% commission taken from the seller side** (seller nets 90%). Buyers see a single all-in price, and every quote shows gross / fee / seller net.
2. When real money arrives, buyers pay **payment-gateway costs** as a separate line at top-up, never per job. GST is inside our 10%, so our net take is about 7%.
3. Units: GPU in micro-USD per 1M tokens (input and output priced separately), **$0.001 minimum per job**. RAM in micro-USD per hour, **1-hour minimum**.
4. Break-even at $2.5k/month needs about **$36k GMV/month**. A realistic base case for month 12 is about $13k, so this stays a side project unless the connector brings in demand.
5. Extra revenue: house nodes now (labelled); referrals as fee credit in v2; enterprise pools in v3. Never: paid "verified" badges, or interest on float (RBI rules forbid it).
6. Abuse rules: test earnings are never payable, buyers are never routed to their own node, refunds go only to the original payment method and only for failures we measured, and a 7-day holdback covers clawbacks.

## 1. Commission design

| Option | For | Against |
|---|---|---|
| **Flat 10%, seller side** | One number. Buyer prices compare directly with OpenRouter list prices. Easy to explain to sellers. | We earn 10% even on large sellers |
| Tiered (lower % at volume) | Keeps big sellers | Complex. Not needed before we have big sellers (v3) |
| Buyer-side fee | Sellers keep 100% | Buyers see a higher price than the rate card, which hurts us against hosted APIs |
| Split 5% + 5% | Lower-looking numbers on each side | Two fees, two explanations. Airbnb itself moved most hosts to a single host-only fee ([Hostfully](https://www.hostfully.com/blog/airbnb-host-fees/)) |

Benchmarks: [OpenRouter](https://openrouter.ai/blog/announcements/simplifying-our-platform-fee/) charges 5.5% (minimum $0.80) on card credit purchases. [Akash](https://akash.network/roadmap/aep-23/) started with a 20% take on USDC. Vast.ai does not publish its take; one analysis estimates [15–30%](https://chrisgmartin-github-io.pages.dev/neocloud/vast-ai/02-the-marketplace-model). Upwork charges freelancers 0–15% plus a client fee ([Upwork](https://www.upwork.com/resources/is-upwork-free)). At 10% we are at the low end for sellers.

**Recommendation: flat 10%, seller side.** Gateway costs: Razorpay's standard rate is [2% + 18% GST](https://razorpay.com/pricing) (about 2.36%). We pass this through at top-up as "Payment processing", with a $5 minimum top-up, the same way OpenRouter does. Our 10% is GST-inclusive, so the platform keeps 8.47% before refunds.

**Quote display (buyer and seller see the same split):**
```
Job cost (gross)         $0.0420
Platform fee (10%)       $0.0042
Seller receives          $0.0378
Minimum $0.001 per job · charged at our own token count
```
Rounding: seller = floor(cost × 0.9). The fee is the remainder, so the rows always add up exactly.

## 2. Pricing units and minimums
- **GPU:** sellers set separate input and output prices in micro-USD per 1M tokens. Cost = ceil((in × p_in + out × p_out) / 1e6), then max(cost, 1,000 micro). Allowed price band: $0.01–$20 per 1M. The floor and the ceiling both make wash trading and money movement harder.
- **RAM (CPU inference, beta):** micro-USD per hour, sold as reservations in whole hours with a 1-hour minimum. If the node fails, unused minutes are refunded pro rata. Band: $0.05–$5/hour.
- The minimum charge is there to control spam and ledger noise. It is not a revenue line.

## 3. Additional revenue lines

| Line | v1 | v2 | v3 | Why |
|---|---|---|---|---|
| House nodes (labelled "Run by SpareFlops") | **Go** | Go | Shrink | Fixes cold start. They get no routing preference, and we wind them down once peer supply covers demand |
| Developer API | **Go, free** | Free | Free | It is the same API the connector uses. We earn through the commission, and a paywall would choke demand |
| Referral program | No (credit farming) | **Go** | Go | Paid as fee credit (20% of the platform fee on the referee's first $50 GMV), only after the referee pays real money with a payment method of their own |
| Priority routing | No | No | Maybe | There is no queue to jump yet. A paid lane also clashes with the "cheapest online, named in quote" promise |
| Paid "verified node" subscription | **No-go, ever** | — | — | Selling trust corrupts trust (Design rejected badges). The free alternative: v2 shows "identity verified" from payout KYC, plus canary pass counts |
| Enterprise / private pools | No | No | **Go** | A company's own nodes in a private pool: about $199/month plus a lower 3% fee. Needs SSO and audit logs first |
| Claude connector Pro tier | No | No | Maybe | The connector is our demand funnel and should not be taxed. Revisit only for batch or scheduling features |
| Float / interest on balances | **Never** | Never | Never | See below |

**Why float is out:** RBI's PPI Master Direction says outright that a "PPI issuer shall not pay any interest on PPI balances" (para 7.4). Non-bank issuers need ₹5 cr net worth to apply and ₹15 cr by year 3 ([RBI](https://rbi.org.in/Scripts/BS_ViewMasDirections.aspx?id=12156)). A licensed payment aggregator also "shall not carry out marketplace business" ([RBI PA directions](https://rbi.org.in/Scripts/BS_ViewMasDirections.aspx?Id=12896)). Buyer funds must stay with the payment partner's split or escrow product. If we hold pooled balances ourselves and earn on them, we would be running an unlicensed payment system, whatever we call it.

## 4. Model

**Net take per $1 GMV:** 10% fee → 8.47% after GST → minus about 0.5% refunds and fraud → minus about 0.5% payouts and canary compute → **about 7%**.
**Break-even:** $2,500 / 0.07 = **about $36k GMV/month**. That is about 1,450 buyers spending $25/month, or about 120B tokens at a blended $0.30/1M on 24B–70B models.

**Month-12 scenarios.** Assumptions: real money goes live around month 6, and RAM averages about $0.50/hour.

| | Conservative | Base | Optimistic |
|---|---|---|---|
| Paying buyers × avg spend/month | 100 × $10 | 600 × $20 | 2,500 × $25 |
| RAM hours × price | 200 × $0.40 | 2,000 × $0.50 | 10,000 × $0.60 |
| GMV/month | $1.1k | $13k | $68.5k |
| Net take (7%) | $77 | $910 | $4.8k |
| Other (referral cost, enterprise) | 0 | −$50 | +$1k (2 pools + overage) |
| **Result vs $2.5k cost** | −$2.4k | −$1.6k | **+$3.3k** |

What moves the outcome: connector adoption (it drives buyer count) and 24B+ supply (it drives price per token). The fee rate matters much less. Raising to 15% only shifts break-even to about $24k.

## 5. Anti-abuse rules
- **Credit farming:** one $5 test grant per verified account, with a device-key and IP-rate limit and a global cap. Test credit can never be withdrawn or converted. Seller earnings from test jobs are labelled "test earnings" and are **never payable**, so farming pays nothing. Test balances expire when real money goes live.
- **Wash trading** (own buyer → own seller, to fake GMV or reputation, farm referrals, or move money): auto-route never matches a buyer to a node that shares an account, PAN, payment method, device key or /24 subnet. An explicit `offer_id` to your own node is rejected. Self-trades are excluded from reputation and metrics. Any buyer–seller pair above 50% of a seller's earnings is flagged for review. Price bands cap how much can move per job.
- **Refund abuse:** automatic refunds only for failures we measured (node dropped, empty output, canary failure, timeout). "Bad quality" disputes are reviewed manually, limited to 3 per buyer per month, and the seller isn't debited if the output matched the spec. Refunds go to the original payment method only. A chargeback freezes the account, and we claw back the seller's credit while it is still in the 7-day holdback. In v2, new buyers are capped at $50 of top-ups in their first 30 days, with UPI preferred over cards (lower chargeback risk).
- **Seller token inflation:** already handled, because we bill on our own count and more than 2% divergence counts as a strike.

## 6. Config values for Engineering (implement now)

| Key | Value |
|---|---|
| `platform_fee_bps` | 1000 (seller = floor(cost×9000/10000); fee = remainder) |
| `min_charge_gpu_micro` | 1,000 |
| `ram_min_hours` / billing unit | 1 / whole reserved hours, pro-rata refund on failure |
| `gpu_price_band_micro_per_1m` | 10,000 – 20,000,000 |
| `ram_price_band_micro_per_hour` | 50,000 – 5,000,000 |
| `holdback_days` | 7 |
| `test_grant_micro` | 5,000,000, once per account |
| `test_grant_global_cap_micro` | 5,000,000,000 ($5k ≈ 1,000 accounts, raised manually) |
| `test_earnings_payable` | false |
| `self_trade_block` | true |
| `default_job_spend_cap_micro` / `daily_key_cap_micro` | 1,000,000 / 5,000,000 |
| `real_money` | false (v2: `min_topup_micro` 5,000,000; min payout ₹500) |
