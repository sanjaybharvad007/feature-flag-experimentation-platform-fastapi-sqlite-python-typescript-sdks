# Feature Flag and Experimentation Platform: FastAPI Service, SQLite Store, Python and TypeScript SDKs with Identical Bucketing, A/B Test Statistics

The system a product team uses to ship safely and to learn from what it ships: turn a feature on for 5% of
users, then 20%, then everyone; switch it off in a second when it breaks; and run a controlled experiment
on it with statistics that can be trusted.

Three things here are harder than they look, and each is tested rather than assumed:

1. **Two SDKs in two languages must make the same decision for the same user.** If the Python backend
   thinks a user is in treatment and the TypeScript front end thinks control, the experiment is
   corrupted and nothing reports an error. The two SDKs here are run against each other on 100,000 random
   cases.
2. **"10%" has to mean 10%, and the split has to be independent of the rollout.** That is a property of
   the hash function, and a plausible-looking one fails it.
3. **The statistics have to keep their promises.** A 5% significance level should give 5% false positives.
   It does, unless someone looks at the results every day and stops at the first good one.

Everything below was measured by running the code in this repository. What could **not** be run where
this was built (Docker, Docker Compose, GitHub Actions, a browser) is listed under
[What was not run](#what-was-not-run).

## Results in one table

| Question | Measured answer |
|---|---|
| Do the Python and TypeScript SDKs ever disagree? | 0 disagreements in 100,000 evaluations of random flags, users and contexts (five independent sets), and 0 of 315 hash values. |
| Does a rollout give the share asked for? | Asked 0.1%, 1%, 5%, 10%, 25%, 50%: got 0.097%, 1.016%, 5.044%, 10.073%, 25.058%, 50.120% of 300,000 users. |
| Does raising a rollout ever remove someone who was in? | No: 0 users removed across six increases. |
| Does the choice of hash matter? | Yes. With FNV-1a alone, 4.5% of 200 flags had a variant split more than 3 standard errors off (0.3% expected); the worst gave 52.7% treatment. With the finaliser added: 0.5%. |
| Is the false positive rate what it claims? | 5.1% in 10,000 A/A tests at a 5% level. Interval coverage 94.9%. Power 78.9% at the sample size planned for 80%. |
| What does peeking do? | Checking 10 times and stopping at the first significant result gives 19% false positives; 20 times, 26%. |
| Is a broken traffic split caught? | A 51/49 split on a 50/50 flag is flagged 99.9% of the time at 100,000 users and 10% of the time at 10,000. A fair split is flagged 0.1% of the time. |
| How fast is a decision? | 5 microseconds in Python and 2 microseconds in TypeScript, evaluated locally with no network call. |
| How fast does a kill switch take effect? | On the next request for server-side evaluation (13 ms). For SDKs, within one polling interval: mean 0.06 s at 0.1 s polling, 1.4 s at 2 s polling. |
| What does an idle poll cost? | 1.0 ms and no body (HTTP 304), against 8.3 ms and 70 kB for the full set of 200 flags. |
| Does the whole system recover a planted effect? | Planted 10% to 12% conversion; measured 9.6% to 12.5% on 7,682 users, interval for the difference 1.5 to 4.3 points, containing the true 2.0. |

## Contents

1. [What it does](#what-it-does)
2. [Technologies](#technologies)
3. [Quick start](#quick-start)
4. [Design](#design)
5. [Findings](#findings)
6. [Results](#results)
7. [What did not work](#what-did-not-work)
8. [Limitations](#limitations)
9. [What was not run](#what-was-not-run)
10. [Reproducing](#reproducing)
11. [Repository layout](#repository-layout)
12. [Testing](#testing)
13. [References](#references)

## What it does

```
  admin / dashboard ──► FastAPI service ──► SQLite: flags (versioned), audit log, exposures, events
                          │   ▲    ▲
        GET ruleset       │   │    │  POST exposures, events (batched)
        (ETag, 304)       ▼   │    │
                  ┌───────────────────────┐        ┌───────────────────────────┐
                  │ Python SDK            │        │ TypeScript SDK            │
                  │ rules.py + hashing.py │  ══    │ rules.ts + hash.ts        │   same decision,
                  │ evaluates locally     │        │ evaluates locally         │   bit for bit
                  └───────────────────────┘        └───────────────────────────┘

  GET /v1/experiments/{flag}/results ──► stats.py: difference, interval, p-value, sample ratio check
```

A flag has variants with weights, an off variant, optional per-user overrides, ordered targeting rules
(each with conditions and a rollout percentage) and a default rollout. Evaluation is a pure function of
the flag, the user id and the user's attributes; no state, no network.

## Technologies

Run and tested here:

| Technology | What it does in this project |
|---|---|
| Python 3 | service, rules engine, statistics, Python SDK |
| FastAPI | the HTTP API and its OpenAPI schema |
| Pydantic | request validation |
| Uvicorn | the server (tests and experiments run it for real, on a local port) |
| SQLite | flags, versions, audit log, exposures, events; WAL mode, transactions |
| TypeScript | the second SDK: hashing, rules engine, client |
| Node.js 22 | runs the TypeScript directly (type stripping) and its tests (`node:test`) |
| TypeScript compiler (`tsc`) | strict type check of the SDK |
| httpx | the Python SDK's HTTP client |
| HTTP caching (ETag, If-None-Match, If-Match) | cheap polling for SDKs; optimistic locking for edits |
| NumPy, SciPy | simulation in experiments; SciPy as the reference the statistics are tested against |
| HTML, CSS, JavaScript | the dashboard |
| Prometheus text format | `/metrics` |
| pytest | 145 Python tests |
| Hypothesis | property tests of bucketing |
| Matplotlib | figures |
| Make | task shortcuts |

Written but not run (see [What was not run](#what-was-not-run)): Docker, Docker Compose, GitHub Actions.

## Quick start

```bash
pip install -r requirements.txt
python -m pytest -q                                   # 145 tests; the ones that need Node are skipped without it
cd sdk/typescript && node --test test/*.test.ts       # 14 TypeScript tests (Node 22.18 or newer)
python examples/quickstart.py                         # a flag, a rollout, an experiment, a kill switch
```

Run the service:

```bash
FLAGD_DB=flags.sqlite uvicorn flagd.api:app_from_env --factory --port 8000
# dashboard: http://localhost:8000/dashboard    API docs: http://localhost:8000/docs
```

```bash
curl -s localhost:8000/v1/flags -H 'x-api-key: admin-key' -H 'content-type: application/json' -d '{
  "key": "new-checkout", "enabled": true,
  "variants": [{"name": "control", "weight": 50}, {"name": "treatment", "weight": 50}],
  "rules": [{"conditions": [{"attribute": "country", "op": "in", "value": ["US", "CA"]}], "rollout": 20}],
  "default_rollout": 0}'
```

Python:

```python
from flagd.client import Client
flags = Client("http://localhost:8000", "sdk-key").start()         # loads rules, polls in the background
if flags.variant("new-checkout", user_id, {"country": "US"}, default="control") == "treatment":
    ...
flags.track(user_id, "purchase", 39.0)
```

TypeScript:

```ts
import { Client } from "./sdk/typescript/src/index.ts";
const flags = await new Client({ baseUrl: "http://localhost:8000", apiKey: "sdk-key" }).start();
if (flags.variant("new-checkout", userId, { country: "US" }, "control") === "treatment") { /* ... */ }
flags.track(userId, "purchase", 39.0);
```

## Design
