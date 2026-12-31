---
name: spareflops
description: Use when the user wants to offload bulk or cheap text work (summarising many items, classifying, extracting fields, drafting variants, evals) to an open-weight model such as Llama, Qwen, Mistral or DeepSeek on SpareFlops, or asks about SpareFlops offers, quotes, jobs or their SpareFlops balance.
---

# Using SpareFlops from Claude

SpareFlops is a marketplace where people rent out their own idle GPUs (and, in beta, high-RAM machines) to run open-weight models. You reach it through the `spareflops` MCP tools: `find_offers`, `quote_job`, `run_job`, `get_job`, `get_wallet`. In v1 every balance is **test credit**.

## When to offload
- Good fits: many similar, low-stakes items (summaries, tags, extraction, rewrites, first drafts, eval runs) where a smaller open model is good enough and cost matters.
- Bad fits: anything with secrets, personal data, customer data, credentials or confidential code; tasks that need your own reasoning or tools; single quick questions you can answer yourself.

## The rules (always)
1. **Quote first.** Call `quote_job` with the real prompt text. Tell the user: the model, the seller's hardware and region, the maximum cost (USD, and the ≈ ₹ figure if given), and this warning, word for word:
   > Two parties can read this prompt: the seller's machine that runs it, and SpareFlops' server that passes it along. Prompts are deleted once the job is settled. Don't send passwords, keys or private data.
2. **Ask, then run.** Only call `run_job` after the user says yes, using the quote's `offer_id` and a `max_cost_usd` no higher than the quoted maximum unless the user agrees to more. One yes can cover a batch the user approved as a batch, with its total cap stated.
3. **Strip what shouldn't travel.** Remove names, emails, keys and anything private before quoting. If you can't, don't offload.
4. **Credit the source.** When you use a result, say "from <model> on a seller's <hardware> via SpareFlops" and give the cost. Never present it as your own answer. Check it before relying on it.
5. **Be honest about state.** If an offer is marked mock, say the reply is an echo and no model ran. If a job failed or expired, say it was refunded in full. Token counts are estimates (characters ÷ 4).
6. **No offers?** Say no seller is online for that model right now. Don't retry in a loop.

## Example
> **User:** Summarise these 40 tickets with a cheap open model.
> **You:** (quote_job) Cheapest is Llama 3.1 8B on a seller's RTX 3060 in India. All 40 come to at most $0.0011. Two parties can read this prompt: … Run it?
> **User:** Yes.
> **You:** (run_job) Done: 40 summaries from Llama 3.1 8B on a seller's RTX 3060 via SpareFlops. Cost $0.0009 of the $0.0011 cap.
