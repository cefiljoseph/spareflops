---
description: Show SpareFlops offers that are online now, cheapest first
argument-hint: "[model] [gpu|ram]"
---

Call the `find_offers` tool from the spareflops MCP server. Arguments from the user: "$ARGUMENTS". If they name a model (for example `llama-3.3-70b`), pass it as `model`; if they say `ram`, pass `market: "ram"`.

Show a compact table: model, hardware, region, price (in/out per 1M tokens, or per hour for RAM), measured tokens/s, sandbox verified, jobs done. Label house nodes "Run by SpareFlops" and mock nodes "mock (echo, no model)". If nothing is online, say so plainly. Do not run any job.
