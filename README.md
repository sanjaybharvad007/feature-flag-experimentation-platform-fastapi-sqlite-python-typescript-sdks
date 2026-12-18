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

### Bucketing (`flagd/hashing.py`, `sdk/typescript/src/hash.ts`)

A user is placed in one of 10,000 buckets by hashing `"<salt>:<user id>"`: 32-bit FNV-1a over the UTF-8
bytes, then the MurmurHash3 finaliser, modulo 10,000. Both are a few lines in any language and need only
32-bit integer arithmetic, which matters in JavaScript, where numbers are doubles (the TypeScript uses
`Math.imul` and `>>> 0`).

Two separate hashes are taken per decision: `"<salt>:rollout:<user>"` decides whether the user is inside
the rollout and `"<salt>:variant:<user>"` decides which variant. With one hash for both, the first 10% of
buckets would all fall on the same side of a 50/50 split. With two, a rollout can be raised from 10% to
20% without moving anyone already in, and without touching anyone's variant.

The salt defaults to the flag key, so two experiments split the same users independently. Giving two flags
the same salt makes them move together, which is occasionally what is wanted.

### Rules (`flagd/rules.py`, `sdk/typescript/src/rules.ts`)

First match wins: disabled, then per-user override, then the first rule whose conditions all hold, then
the default rollout. Every result carries a reason (`rule:0`, `default:not_in_rollout`, ...), which is what
makes "why did this user get that?" answerable. Eleven operators: `eq`, `neq`, `in`, `not_in`, `gt`, `gte`,
`lt`, `lte`, `contains`, `starts_with`, `exists`.

Cross-language details that had to be pinned down, each of which was a real difference between Python and
JavaScript:

| Case | Python by default | JavaScript by default | Rule here |
|---|---|---|---|
| `True == 1` | true | `true === 1` is false | booleans equal only booleans |
| rounding 0.5 | `round(2.5)` is 2 | `Math.round(2.5)` is 3 | `floor(x + 0.5)` in both |
| `"10" > 9` | error | true (coerced) | ordering compares numbers only |
| attribute missing or null | `KeyError` / `None` | `undefined` / `null` | both mean "absent" |
| attribute named `toString` | no such key | inherited from `Object` | own properties only |

### Service and store (`flagd/api.py`, `flagd/store.py`)

Flags are versioned. `PATCH` with `If-Match: "<version>"` fails with 409 if someone else changed the flag
since it was read, so two people editing the same flag cannot silently overwrite each other. Every change
writes the flag, an audit entry (who, what, before, after) and a new ruleset version in one transaction.
Three roles: `admin` changes flags, `reader` sees flags and results, `sdk` fetches rules and reports data.

SDKs poll `GET /v1/sdk/ruleset` with `If-None-Match`; when nothing changed the answer is `304` with no body.
`POST /v1/flags/{key}/kill` is the emergency switch: it disables the flag, and the off variant is served
from the next evaluation (server side) or the next poll (SDKs).

### SDK behaviour under failure (`flagd/client.py`, `sdk/typescript/src/client.ts`)

A flag service that is down must not take the product down. `refresh` never raises; an SDK keeps answering
from the last ruleset it has, and returns the caller's default if it never had one. Exposures and events
are buffered, sent in batches, and kept for the next attempt when sending fails. Exposures are sent before
events, because an event only counts for a user after that user's exposure.

### Statistics (`flagd/stats.py`)

Written with the standard library only and tested against SciPy: a pooled z-test for conversion rates with
an unpooled interval for the difference, Welch's test for numeric metrics such as revenue per user, a
chi-square sample-ratio-mismatch check, and a sample-size calculator. An exposure is counted once per user;
metric events before a user's exposure are excluded.

## Findings

1. **The two SDKs agree on every case tried.** 100,000 evaluations across five independently generated
   sets, covering every outcome (disabled, override, rule matched, rule matched but outside rollout,
   default, default outside rollout), with Unicode ids, wrong-typed attributes and fractional percentages.
   The test suite repeats this with 20,000 fresh cases, seeded by the clock, on every run.
2. **A hash that looks fine on its own can still be wrong for this job.** FNV-1a alone gives the right
   rollout share (no flag of 200 was more than 2.2 standard errors off). But the variant split inside the
   rollout was wrong for 4.5% of flags, up to 52.7% against 47.3%. The rollout hash and the variant hash of
   the same sequential id are not independent. An experiment on such a flag would start biased, and the
   sample-ratio check would be the only thing to notice.
3. **Adding the finaliser brings this to the level of MurmurHash3, not quite to SHA-256.** With it, 0.5%
   of flags (1 of 200) were beyond 3 standard errors, the same as MurmurHash3 and against 0 of 200 for
   SHA-256. The one outlier, a flag named `checkout`, was 4.3 standard errors off (47.8% treatment among
   10,156 users). Over 300 flags in an earlier run the picture was the same: spread 1.00, one outlier. That
   outlier is more than chance should give in a sample this size, so the hash is good, not perfect.
4. **The statistics do what they say when used as intended.** 5.1% false positives, 94.9% coverage, 78.9%
   power against a design of 80%. Welch's test on revenue with 90% zeros also gave 5.2%.
5. **Peeking breaks the guarantee, and the service does nothing to stop it.** The results endpoint
   can be called at any time. Looking ten times turns 5% into 19%.
6. **The sample-ratio check needs volume.** At 10,000 users it catches a 52/48 split 78% of the time but a
   51/49 split only 10% of the time. At 100,000 it catches 51/49 almost always and 50.5/49.5 in 44% of runs.
7. **Local evaluation is about 250 times cheaper than asking the server.** 5 microseconds against 1.3
   milliseconds. The price is staleness: a change reaches an SDK after up to one polling interval.
8. **Kill-switch delay is the polling interval, exactly.** The slowest of 12 trials was 0.10 s at 0.1 s
   polling and 0.50 s at 0.5 s. Nothing else adds delay worth measuring.

## Results

### Cross-language agreement

| Set | Evaluations | Disagreements | Hash values | Disagreements | Python | TypeScript |
|---|---|---|---|---|---|---|
| 1 | 20,000 | 0 | 63 | 0 | 5.0 µs | 2.3 µs |
| 2 | 20,000 | 0 | 63 | 0 | 5.0 µs | 1.9 µs |
| 3 | 20,000 | 0 | 63 | 0 | 4.8 µs | 2.2 µs |
| 4 | 20,000 | 0 | 63 | 0 | 4.8 µs | 2.3 µs |
| 5 | 20,000 | 0 | 63 | 0 | 4.9 µs | 2.0 µs |

In each set roughly half of the cases end outside the default rollout, a quarter inside it, a tenth are
disabled flags, and the rest are rule and override outcomes; all six outcomes occur at least 650 times.

### Bucketing quality

200 flag names, 100,000 sequential ids (`u0` to `u99999`) each, a 10% rollout and a 50/50 split. For each
flag: how many standard errors is the treatment share inside the rollout away from 50%?

| Hash | Spread of z (ideal 1.0) | Flags beyond 3 (chance: 0.3%) | Worst flag |
|---|---|---|---|
| FNV-1a alone | 1.50 | 4.5% | 5.3 (52.7% treatment) |
| FNV-1a + finaliser (used) | 0.98 | 0.5% | 4.3 (47.8% treatment) |
| MurmurHash3 | 0.98 | 0.5% | 3.4 (48.3% treatment) |
| SHA-256, first 4 bytes | 0.98 | 0.0% | 2.6 (48.7% treatment) |

The rollout share itself (10% asked) was fine for all four: spread 0.87 to 1.09, at most 1% of flags beyond 3.

![Bucketing](results/figures/bucketing.png)

| Rollout asked | Achieved (300,000 users) | Users removed when raised to this |
|---|---|---|
| 0.1% | 0.097% | 0 |
| 1% | 1.016% | 0 |
| 5% | 5.044% | 0 |
| 10% | 10.073% | 0 |
| 25% | 25.058% | 0 |
| 50% | 50.120% | 0 |
| 100% | 100.000% | 0 |

### Statistical validity

| Property | Promised | Measured |
|---|---|---|
| False positives, conversion rate, A/A | 5% | 5.1% (10,000 simulations) |
| False positives, revenue per user, A/A | 5% | 5.2% (2,000 simulations) |
| Interval coverage | 95% | 94.9% (10,000) |
| Power at 14,751 users per variant (10% to 11%) | 80% | 78.9% (10,000) |

| Looks at the data | False positives in A/A tests |
|---|---|
| 1 | 4.7% |
| 2 | 8.4% |
| 5 | 14.5% |
| 10 | 19.2% |
| 20 | 26.0% |

| True treatment share (configured 50%) | Flagged at 10,000 users | Flagged at 100,000 users |
|---|---|---|
| 50.0% | 0.05% | 0.1% |
| 50.5% | 1.6% | 43.8% |
| 51.0% | 10.2% | 99.9% |
| 52.0% | 77.6% | 100% |

![Statistics](results/figures/statistics.png)

### Performance

| Operation | Time |
|---|---|
| Evaluate locally, Python (two-condition rule, then default rollout) | 5.2 µs |
| Evaluate through the Python SDK, including the exposure buffer | 5.8 µs |
| Evaluate locally, TypeScript | 1.9 to 2.3 µs |
| `POST /v1/evaluate` on the server, one connection | median 1.3 ms, 99th percentile 2.5 ms |
| Ruleset poll, 200 flags, changed | 8.3 ms, 70,295 bytes |
| Ruleset poll, unchanged (304) | 1.0 ms, no body |
| Deliver 100,186 buffered exposures | 0.33 s |

### Kill switch

| SDK polling interval | Mean delay | Slowest |
|---|---|---|
| 0.1 s | 0.06 s | 0.10 s |
| 0.5 s | 0.31 s | 0.50 s |
| 2.0 s | 1.42 s | 2.00 s |

Server-side evaluation served the off variant on the next request, 13 ms after the switch.

![Kill switch](results/figures/kill_switch.png)

### One experiment through the whole system

Planted: control converts at 10%, treatment at 12%. Sample size planned for a 20% relative lift: 3,841 per variant.

| | Control | Treatment |
|---|---|---|
| Users | 3,820 | 3,862 |
| Conversion | 9.6% | 12.5% |

Difference 2.9 points, 95% interval 1.5 to 4.3 (true value 2.0), p = 0.0001. Sample-ratio check p = 0.63.
The estimate is high, as single experiments often are; the interval contains the truth.

## What did not work

* **The first independence test failed on the first flag name tried.** It checked that the variant split
  inside a 10% rollout was within 2 points of 50/50 for a flag called `checkout`, and got 52.2%. That led to
  the bucketing experiment and to finding 3: this one name is an outlier at 4.3 standard errors, and the
  hash is otherwise indistinguishable from MurmurHash3. The test now covers 30 flags and bounds the spread.
  The hash was kept. Replacing it with SHA-256 would remove the outlier at several times the cost in
  Python and with an asynchronous API in browsers.
* **The store returned garbage under concurrent updates.** One SQLite connection was shared between
  threads, writes took a lock, and reads did not. Two threads stepping cursors on the same connection got
  each other's rows; a test with five writer threads failed with a JSON parse error on the first run. Every
  read now goes through the same lock.
* **An API test asserted the wrong conversion rate.** It marked every user whose index was a multiple of 5
  as a converter in treatment, forgetting that treatment users had odd indices. The service's answer (10%)
  was right and the test's expectation (20%) was wrong.
* **`node --test test/` ran nothing.** Node treated the directory as one file and reported a single failed
  test. The command needs a file pattern.
* **Equality had to be redefined.** The first version used each language's own `==`. Python says `True == 1`;
  JavaScript's `===` does not. The random cases include wrong-typed attributes on purpose, which is how
  this would have been found; it was fixed before the first cross-language run.
* **Sequential testing is not implemented.** Finding 5 shows the problem; the usual answers (group
  sequential boundaries, or always-valid p-values) are not here. The dashboard shows a p-value that is only
  valid if looked at once.

## Limitations

* The results endpoint has no protection against peeking and no correction for testing several variants or
  several metrics at once.
* One SQLite file on one machine. Exposures and events for a large product belong in an event pipeline and
  a warehouse, with the analysis run there; this design is for understanding the method, and for small traffic.
* SDKs poll. There is no streaming connection, so a kill switch takes up to one polling interval to arrive.
* The TypeScript client was tested under Node with the global `fetch`, not in a browser. In a browser the
  SDK key is visible to users; a real deployment would evaluate on a server or use a client-side key that
  can only read flags meant for clients.
* API keys are static strings compared in plain text, with no TLS in the service itself, no rotation, and
  coarse roles.
* The z-test treats users as independent. Metrics counted per page view or per session, where one user
  contributes many correlated observations, need a different variance estimate (the delta method).
* No variance reduction (CUPED), no stratification, no handling of novelty effects.
* The hash is 32-bit. Above about a hundred thousand users some pairs share a hash value; that does not bias
  a split but it is one more reason to prefer a 64-bit hash at very large scale.
* Bucketing quality was measured on sequential ids with one prefix and 200 flag names. Other id shapes
  were only covered by the smaller unit tests.
* Timings come from a two-core machine with client and server sharing it.

## What was not run

There was no Docker daemon, no GitHub and no browser in the environment where this was built. These were
written carefully but never executed:

* `Dockerfile`, `docker-compose.yml`
* `.github/workflows/ci.yml`
* The dashboard in a browser. A test checks that the page is served and its script was syntax-checked with
  Node; clicking its buttons was not tested.
* `npm install` inside `sdk/typescript`. The type check was run with a TypeScript compiler (7.0) installed
  elsewhere on the machine; the tests need no packages at all.

Everything else was run, including both SDKs against the live service.

## Reproducing

```bash
python experiments/run_all.py     # about 6 minutes on two cores, most of it the bucketing experiment
python scripts/report.py          # figures and results/summary.md
```

Single experiments: `python experiments/run_all.py cross_language|statistics|performance|experiment|bucketing`.
The statistics and bucketing results are deterministic; timings depend on the machine.

## Repository layout

```
flagd/
  hashing.py       FNV-1a + finaliser, buckets
  rules.py         validation and evaluation of a flag
  store.py         SQLite: versioned flags, audit log, exposures, events
  stats.py         z-test, Welch, sample ratio mismatch, sample size (standard library only)
  api.py           the FastAPI service
  client.py        the Python SDK
  vectors.py       random flags and contexts with expected results, for cross-language tests
  dashboard/       flags, results and audit log in one page
sdk/typescript/
  src/hash.ts      the same hash
  src/rules.ts     the same rules
  src/client.ts    the TypeScript SDK
  test/            unit tests, shared vectors, cross-check and live end-to-end scripts
experiments/run_all.py   every number in this README
scripts/report.py        figures and summary table
examples/quickstart.py   a flag, a rollout, an experiment, a kill switch
tests/                   145 Python tests
docs/                    design notes, API reference, experiment guide
results/                 JSON results, figures, summary
```

## Testing

`python -m pytest -q` runs 145 tests in about 9 seconds; `node --test test/*.test.ts` runs 14 more.

| File | What it covers |
|---|---|
| `tests/test_hashing.py` | published FNV-1a values, uniformity on sequential ids, independence of salts, avalanche of the finaliser, UTF-8 |
| `tests/test_rules.py` | validation messages, evaluation order, all eleven operators with type edge cases, rollout shares, weights, monotonic rollout (Hypothesis), independence over 30 flags |
| `tests/test_stats.py` | every function against SciPy; false positive rate, coverage and power by simulation |
| `tests/test_store.py` | versions, optimistic locking, audit log, atomic failure, first exposure wins, events before exposure excluded, five concurrent writers |
| `tests/test_api.py` | every endpoint, the role matrix (11 endpoints x 3 roles), If-Match, ETag and 304, kill switch, results, sample ratio mismatch |
| `tests/test_sdks.py` | Python SDK against the live service (polling, kill switch, outage and recovery, a full experiment); TypeScript unit tests; 20,000 fresh random cases Python against TypeScript; TypeScript client against the live Python service |
| `sdk/typescript/test/*.test.ts` | hash vectors, 1,000 shared cases, prototype-pollution names, monotonic rollout, client caching, outage and retry |

## References

* R. Kohavi, D. Tang, Y. Xu, *Trustworthy Online Controlled Experiments*, Cambridge University Press 2020.
  Sample ratio mismatch, peeking, and most of the pitfalls listed under limitations.
* D. Tang et al., "Overlapping Experiment Infrastructure: More, Better, Faster Experimentation", KDD 2010.
  Independent bucketing of concurrent experiments by salting the hash.
* R. Johari et al., "Peeking at A/B Tests: Why it matters, and what to do about it", KDD 2017.
* A. Fabijan et al., "Diagnosing Sample Ratio Mismatch in Online Controlled Experiments", KDD 2019.
* A. Appleby, MurmurHash3 (the finaliser `fmix32`); G. Fowler, L. C. Noll, K.-P. Vo, the FNV hash.

## License

MIT
