# SpareFlops plugin for Claude Code

Lets Claude send bulk, low-stakes text work (summaries, tagging, extraction, eval runs) to open-weight models such as Llama, Qwen, Mistral and DeepSeek running on other people's spare GPUs through SpareFlops. Claude always quotes first, shows you the maximum cost and a warning that the seller's machine and SpareFlops' relay can read the prompt, and only runs the job after you say yes.

**v1 is a test phase:** balances are test credit ($5 per account), nothing can be withdrawn, and seller earnings are never paid out.

## Setup
1. Install [uv](https://docs.astral.sh/uv/) (the plugin starts its MCP server with `uv run`).
2. Get an account key (`sfb_...`) from the SpareFlops website, or run `spareflops init --new-account "Your name"` from the seller CLI.
3. Install the plugin: `/plugin marketplace add cefiljoseph/spareflops` then `/plugin install spareflops@spareflops`. Claude Code asks for the key and stores it in its credential store.

## What it adds
- MCP tools: `find_offers`, `quote_job`, `run_job`, `get_job`, `get_wallet`
- Skill: when to offload, quote first, repeat the warning, credit the model in answers
- Commands: `/spareflops:offers [model] [gpu|ram]`, `/spareflops:wallet`
