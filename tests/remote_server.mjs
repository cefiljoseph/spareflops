// Serves the remote connector (remote/supabase/functions/mcp/index.ts) on Node for tests.
// Usage: SPAREFLOPS_URL=... SPAREFLOPS_ANON_KEY=... node tests/remote_server.mjs <port>
import http from "node:http";
import { handle } from "../remote/supabase/functions/mcp/index.ts";

const port = Number(process.argv[2] || 8787);
http.createServer(async (req, res) => {
  const chunks = [];
  for await (const c of req) chunks.push(c);
  const body = chunks.length ? Buffer.concat(chunks) : undefined;
  const r = await handle(new Request(`http://127.0.0.1:${port}${req.url}`, {
    method: req.method, headers: req.headers, body: ["GET", "HEAD"].includes(req.method) ? undefined : body,
  }));
  res.writeHead(r.status, Object.fromEntries(r.headers));
  res.end(Buffer.from(await r.arrayBuffer()));
}).listen(port, "127.0.0.1", () => console.log(`listening ${port}`));
