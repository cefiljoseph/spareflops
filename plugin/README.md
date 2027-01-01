# SpareFlops plugin for Claude Code

SpareFlops is a free, open-source network where volunteers share spare GPUs to run open-weight models. This plugin lets Claude send bulk, low-stakes text work (summaries, tagging, extraction, eval runs) to models such as Llama, Qwen, Mistral and DeepSeek on those machines. Nothing costs money; fair-use limits apply (200 jobs and 1,000,000 prompt characters per account per day).

Before the first job, Claude tells you that the volunteer's machine and SpareFlops' server can read the prompt. Claude won't send secrets, and labels every reply with the model and the machine that produced it.

## Setup
1. Install [uv](https://docs.astral.sh/uv/). The plugin starts its MCP server with `uv run`.
2. Install the plugin: `/plugin marketplace add cefiljoseph/spareflops`, then `/plugin install spareflops@spareflops`.
3. Leave the key empty. An account is created the first time Claude uses SpareFlops and saved in `~/.spareflops/config.json`. Or paste an existing key (`sfb_...`) from the website's Account page.

## What it adds
- MCP tools: `find_offers`, `run_job`, `get_job`, `get_usage`, `report_job`
- Skill: when to offload, the one-time prompt warning, how to name the model, when to report a reply
- Commands: `/spareflops:offers [model] [gpu|ram]`, `/spareflops:usage`
