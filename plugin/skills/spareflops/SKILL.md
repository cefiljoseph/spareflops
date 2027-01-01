---
name: spareflops
description: Use when the user wants to offload bulk or cheap text work (summarising many items, classifying, extracting fields, drafting variants, evals) to an open-weight model such as Llama, Qwen, Mistral or DeepSeek on SpareFlops, or asks about SpareFlops machines, jobs, usage or reports.
---

# Using SpareFlops from Claude

SpareFlops is a free, open-source network where volunteers share their spare GPUs (and, in beta, high-RAM machines) to run open-weight models. You reach it through the `spareflops` MCP tools: `find_offers`, `run_job`, `get_job`, `get_usage` and `report_job`. Nothing costs money. Fair-use limits apply per account per UTC day: 200 jobs and 1,000,000 prompt characters. One prompt can be up to 20,000 characters and one reply up to 2,048 tokens.

## When to offload
- Good fits: many similar, low-stakes items where a smaller open model is good enough. Examples: summaries, tags, extraction, rewrites, first drafts, eval runs.
- Bad fits: anything with secrets, personal data, customer data, credentials or confidential code; tasks that need your own reasoning or tools; single quick questions you can answer yourself.

## The rules (always)
1. **Warn once.** Before the first job in a conversation, tell the user, word for word:
   > Two parties can read this prompt: the volunteer's machine that runs it, and SpareFlops' server that passes it along. Prompts are deleted once the job is finished. Don't send passwords, keys or private data.
2. **Strip what shouldn't travel.** Remove names, emails, keys and anything private before sending. If you can't, don't offload.
3. **Run.** Call `run_job` with `model` and SpareFlops picks the fastest free machine. Call `find_offers` first if the user wants to see or choose machines.
4. **Name the source.** When you use a result, say "from <model> on a volunteer's <hardware> via SpareFlops". Never present it as your own answer, and check it before relying on it.
5. **Be honest about state.**
   - If a job is marked mock, say the reply is an echo and no model ran.
   - If a job failed or expired, say no reply came back.
   - Token counts are estimates (characters ÷ 4).
6. **Report bad replies.** If a reply is clearly harmful, spam, or plainly from the wrong model, call `report_job` with `harmful`, `spam`, `wrong_model` or `other`, and tell the user you did.
7. **Limits and empty lists.** If a limit is hit, say when it resets (00:00 UTC). If no machine is online for a model, say so. Don't retry in a loop.

## Example
> **User:** Summarise these 40 tickets with a cheap open model.
> **You:** Before I send them: two parties can read this prompt… I'll remove the customer names first. (run_job, model llama-3.1-8b)
> **You:** Done: 40 summaries from Llama 3.1 8B on a volunteer's RTX 3060 via SpareFlops, about 2 seconds each.
