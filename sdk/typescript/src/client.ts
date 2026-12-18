// The client: polls the ruleset with If-None-Match, evaluates locally, batches
// exposures and events, and keeps answering from its last ruleset when the
// service is unreachable.

import { evaluate } from "./rules.ts";
import type { Context, Evaluation, Flag } from "./rules.ts";

type Fetch = (url: string, init?: { method?: string; headers?: Record<string, string>; body?: string }) => Promise<{
  status: number;
  ok: boolean;
  headers: { get(name: string): string | null };
  json(): Promise<unknown>;
}>;

export interface ClientOptions {
  baseUrl: string;
  apiKey: string;
  pollSeconds?: number;
  flushAt?: number;
  fetch?: Fetch;
}

export class Client {
  private flags: Record<string, Flag> = {};
  private etag: string | null = null;
  private seen = new Set<string>();
  private exposures: { flag: string; unit: string; variant: string }[] = [];
  private events: { unit: string; metric: string; value: number }[] = [];
  private timer: ReturnType<typeof setInterval> | null = null;
  private readonly options: ClientOptions;
  private readonly doFetch: Fetch;
  version: number | null = null;
  readonly stats = { refreshes: 0, notModified: 0, refreshErrors: 0, flushErrors: 0, defaultsServed: 0 };

  constructor(options: ClientOptions) {
    this.options = options;
    this.doFetch = options.fetch ?? (globalThis.fetch as unknown as Fetch);
  }

  /** Fetch the ruleset if it changed. Resolves to true when new rules were loaded. Never rejects. */
  async refresh(): Promise<boolean> {
    try {
      const headers: Record<string, string> = { "x-api-key": this.options.apiKey };
      if (this.etag) headers["If-None-Match"] = this.etag;
      const response = await this.doFetch(`${this.options.baseUrl}/v1/sdk/ruleset`, { headers });
      if (response.status === 304) {
        this.stats.notModified++;
        return false;
      }
      if (!response.ok) throw new Error(`status ${response.status}`);
      const body = (await response.json()) as { version: number; flags: Record<string, Flag> };
      this.flags = body.flags;
      this.version = body.version;
      this.etag = response.headers.get("ETag");
      this.stats.refreshes++;
      return true;
    } catch {
      this.stats.refreshErrors++;
      return false;
    }
  }

  async start(): Promise<this> {
    await this.refresh();
    this.timer = setInterval(() => {
      void this.refresh();
      void this.flush();
    }, (this.options.pollSeconds ?? 10) * 1000);
    return this;
  }

  evaluate(flagKey: string, unit: string, context: Context = {}): Evaluation | null {
    const flag = Object.prototype.hasOwnProperty.call(this.flags, flagKey) ? this.flags[flagKey] : undefined;
    if (!flag) return null;
    const result = evaluate(flag, unit, context);
    if (result.in_experiment) {
      const key = `${flagKey}\u0000${unit}`;
      if (!this.seen.has(key)) {
        this.seen.add(key);
        this.exposures.push({ flag: flagKey, unit, variant: result.variant });
        if (this.exposures.length >= (this.options.flushAt ?? 500)) void this.flush();
      }
    }
    return result;
  }

  variant(flagKey: string, unit: string, context: Context = {}, fallback: string | null = null): string | null {
    const result = this.evaluate(flagKey, unit, context);
    if (result === null) {
      this.stats.defaultsServed++;
      return fallback;
    }
    return result.variant;
  }

  track(unit: string, metric: string, value = 1): void {
    this.events.push({ unit, metric, value });
    if (this.events.length >= (this.options.flushAt ?? 500)) void this.flush();
  }

  /** Send buffered exposures, then events. What cannot be sent is kept for the next attempt. */
  async flush(): Promise<boolean> {
    const exposures = this.exposures;
    const events = this.events;
    this.exposures = [];
    this.events = [];
    let ok = true;
    const send = async (path: string, rows: unknown[], keep: (rows: never[]) => void) => {
      if (rows.length === 0) return;
      try {
        const response = await this.doFetch(`${this.options.baseUrl}${path}`, {
          method: "POST",
          headers: { "x-api-key": this.options.apiKey, "content-type": "application/json" },
          body: JSON.stringify(rows),
        });
        if (!response.ok) throw new Error(`status ${response.status}`);
      } catch {
        ok = false;
        this.stats.flushErrors++;
        keep(rows as never[]);
      }
    };
    await send("/v1/exposures", exposures, (rows) => this.exposures.unshift(...rows));
    await send("/v1/events", events, (rows) => this.events.unshift(...rows));
    return ok;
  }

  async close(): Promise<void> {
    if (this.timer) clearInterval(this.timer);
    await this.flush();
  }
}
