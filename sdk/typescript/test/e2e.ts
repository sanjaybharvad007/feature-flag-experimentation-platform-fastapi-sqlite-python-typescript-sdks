// Run the TypeScript client against a live service (started by the Python test suite).
//   node test/e2e.ts http://127.0.0.1:PORT sdk-key flag-key
import { Client } from "../src/index.ts";

const [baseUrl, apiKey, flagKey] = process.argv.slice(2);
if (!baseUrl || !apiKey || !flagKey) throw new Error("usage: node test/e2e.ts <url> <key> <flag>");
const client = new Client({ baseUrl, apiKey });
const loaded = await client.refresh();
const again = await client.refresh();
const assignments: Record<string, string | null> = {};
for (let i = 0; i < 2000; i++) {
  const unit = `ts-user-${i}`;
  assignments[unit] = client.variant(flagKey, unit, { country: i % 2 ? "US" : "DE" });
  if (i % 10 === 0) client.track(unit, "purchase", 1);
}
const flushed = await client.flush();
process.stdout.write(JSON.stringify({ loaded, again, flushed, version: client.version, stats: client.stats, assignments }));
