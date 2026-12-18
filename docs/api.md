# API reference

Authentication: header `x-api-key`. Roles: `admin` (everything), `reader` (flags, audit, results), `sdk`
(ruleset, evaluate, exposures, events). Errors: 401 unknown key, 403 wrong role, 404 unknown flag, 409
version conflict or duplicate key, 413 batch too large, 422 invalid body.

## Flag definition

```json
{"key": "new-checkout", "description": "One-page checkout", "enabled": true, "salt": "new-checkout",
 "variants": [{"name": "control", "weight": 50}, {"name": "treatment", "weight": 50}],
 "off_variant": "control",
 "overrides": {"qa-tester": "treatment"},
 "rules": [{"conditions": [{"attribute": "country", "op": "in", "value": ["US", "CA"]},
                           {"attribute": "age", "op": "gte", "value": 18}],
            "rollout": 20}],
 "default_rollout": 0}
```

| Field | Rule | Default |
|---|---|---|
| `key` | 1 to 64 letters, digits, `-`, `_`, `.` | required |
| `variants` | at least one; names distinct; weights whole numbers, not all zero | required |
| `enabled` | when false, everyone gets `off_variant` | false |
| `salt` | input to the hash together with the user id | the key |
| `off_variant` | served when disabled or outside a rollout | the first variant |
| `overrides` | user id to variant | none |
| `rules[].conditions` | all must hold; at least one | |
| `rules[].rollout` | percent, 0 to 100, fractions allowed | 100 |
| `default_rollout` | percent for users no rule matched | 0 |

Operators: `eq`, `neq`, `in`, `not_in` (strict about type: `1` is not `"1"` or `true`); `gt`, `gte`, `lt`,
`lte` (numbers only); `contains`, `starts_with` (strings only); `exists` (true or false). A missing or null
attribute fails every operator except `neq`, `not_in` and `exists: false`.

## Management

| Request | Role | Notes |
|---|---|---|
| `GET /v1/flags?include_archived=false` | reader | list of `{flag, version, archived, updated_at}` |
| `POST /v1/flags` | admin | 201; `ETag` is the version |
| `GET /v1/flags/{key}` | reader | |
| `PATCH /v1/flags/{key}` | admin | body: fields to change; with `If-Match: "<version>"` a stale edit gets 409 |
| `POST /v1/flags/{key}/kill` | admin | sets `enabled` to false; recorded as `kill` in the audit log |
| `DELETE /v1/flags/{key}` | admin | archives: disabled, hidden from SDKs and lists |
| `GET /v1/audit?key=&limit=100` | reader | newest first: `{at, actor, action, key, version, before, after}` |

## SDK endpoints

| Request | Notes |
|---|---|
| `GET /v1/sdk/ruleset` | `{version, flags: {key: definition}}`; send `If-None-Match` with the last `ETag` to get 304 |
| `POST /v1/evaluate` | `{flag, unit, context, log_exposure}` returns `{variant, reason, in_experiment, flag, version}` |
| `POST /v1/exposures` | array of `{flag, unit, variant}`, at most 5,000; returns `{received, new}` |
| `POST /v1/events` | array of `{unit, metric, value}`, at most 5,000 |

Reasons: `disabled`, `override`, `rule:<i>`, `rule:<i>:not_in_rollout`, `default`, `default:not_in_rollout`.

## Analysis

`GET /v1/experiments/{key}/results?metric=purchase&control=control&binary=true`

```json
{"flag": "new-checkout", "metric": "purchase", "binary": true, "control": "control",
 "units": {"control": 3820, "treatment": 3862},
 "means": {"control": 0.0963, "treatment": 0.1251},
 "srm": {"chi2": 0.23, "p_value": 0.63, "mismatch": false, "expected": {"control": 3841.0, "treatment": 3841.0}},
 "comparisons": {"treatment": {"rate_a": 0.0963, "rate_b": 0.1251, "difference": 0.0287, "ci_low": 0.0147,
                               "ci_high": 0.0427, "relative_lift": 0.298, "z": 4.01, "p_value": 0.0001, "significant": true}}}
```

With `binary=true` a user counts as converted if they have any event of the metric after exposure. With
`binary=false` the user's value is the sum of their event values, and the comparison reports `mean_a`,
`mean_b` instead of rates.

`GET /v1/experiments/sample-size?base_rate=0.1&relative_lift=0.05&alpha=0.05&power=0.8` returns `{per_variant}`.

## Operations

`GET /health`, `GET /metrics` (counters for evaluations by flag and variant, ruleset requests by result,
kills; gauge for the ruleset version), `GET /dashboard`.

Environment: `FLAGD_DB` (SQLite path; default in memory), `FLAGD_KEYS` (`key=role,key=role`; default the
three development keys).
