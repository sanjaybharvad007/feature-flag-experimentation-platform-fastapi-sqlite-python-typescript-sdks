import { test } from "node:test";
import assert from "node:assert/strict";
import { Client } from "../src/index.ts";
import type { Flag } from "../src/index.ts";

const flag: Flag = {
  key: "f",
  enabled: true,
  salt: "f",
  variants: [
    { name: "control", weight: 50 },
    { name: "treatment", weight: 50 },
  ],
  off_variant: "control",
  overrides: {},
  rules: [],
  default_rollout: 100,
};

// A stand-in for the service that records what the client sends.
function fakeService() {
  const state = { version: 1, down: false, calls: [] as { url: string; headers: Record<string, string>; body?: string }[], flags: { f: flag } as Record<string, Flag> };
  const fetch = async (url: string, init: { method?: string; headers?: Record<string, string>; body?: string } = {}) => {
    state.calls.push({ url, headers: init.headers ?? {}, body: init.body });
    if (state.down) throw new Error("connection refused");
    const etag = `"${state.version}"`;
    const reply = (status: number, body: unknown) => ({ status, ok: status >= 200 && status < 300, headers: { get: (n: string) => (n === "ETag" ? etag : null) }, json: async () => body });
    if (url.endsWith("/v1/sdk/ruleset")) {
      if ((init.headers ?? {})["If-None-Match"] === etag) return reply(304, null);
      return reply(200, { version: state.version, flags: state.flags });
    }
    return reply(200, { received: JSON.parse(init.body ?? "[]").length });
  };
  return { state, fetch };
}

test("refresh loads flags, then costs a 304 while nothing changes", async () => {
  const { state, fetch } = fakeService();
  const client = new Client({ baseUrl: "http://flags", apiKey: "k", fetch });
  assert.equal(client.variant("f", "u1", {}, "fallback"), "fallback");
  assert.equal(await client.refresh(), true);
  assert.equal(await client.refresh(), false);
  assert.equal(state.calls[1]!.headers["If-None-Match"], '"1"');
  assert.equal(state.calls[0]!.headers["x-api-key"], "k");
  state.version = 2;
  state.flags = { f: { ...flag, enabled: false } };
  assert.equal(await client.refresh(), true);
  assert.equal(client.evaluate("f", "u1")!.reason, "disabled");
  assert.deepEqual({ ...client.stats }, { refreshes: 2, notModified: 1, refreshErrors: 0, flushErrors: 0, defaultsServed: 1 });
});

test("an outage keeps the last ruleset", async () => {
  const { state, fetch } = fakeService();
  const client = new Client({ baseUrl: "http://flags", apiKey: "k", fetch });
  await client.refresh();
  const before = client.variant("f", "u1");
  state.down = true;
  assert.equal(await client.refresh(), false);
  assert.equal(client.variant("f", "u1"), before);
  assert.equal(client.stats.refreshErrors, 1);
});

test("one exposure per unit, sent before events, kept when sending fails", async () => {
  const { state, fetch } = fakeService();
  const client = new Client({ baseUrl: "http://flags", apiKey: "k", fetch });
  await client.refresh();
  client.variant("f", "u1");
  client.variant("f", "u1");
  client.variant("f", "u2");
  client.track("u1", "purchase", 5);
  state.down = true;
  assert.equal(await client.flush(), false);
  state.down = false;
  state.calls.length = 0;
  assert.equal(await client.flush(), true);
  assert.deepEqual(state.calls.map((c) => c.url.replace("http://flags", "")), ["/v1/exposures", "/v1/events"]);
  assert.equal(JSON.parse(state.calls[0]!.body!).length, 2);
  assert.deepEqual(JSON.parse(state.calls[1]!.body!), [{ unit: "u1", metric: "purchase", value: 5 }]);
  state.calls.length = 0;
  await client.flush();
  assert.equal(state.calls.length, 0);
});
