"""Run every measurement reported in the README and write results/*.json.

    python experiments/run_all.py             # everything (about 6 minutes on two cores; bucketing is most of it)
    python experiments/run_all.py statistics  # one experiment

The cross-language experiment needs Node.js 22.18 or newer.
"""
import hashlib
import json
import pathlib
import shutil
import statistics as pystats
import subprocess
import sys
import tempfile
import time

import httpx
import numpy as np

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from flagd import api, hashing, rules, stats, vectors      # noqa: E402
from flagd.client import Client                             # noqa: E402
from flagd.store import Store                               # noqa: E402
from tests.conftest import LiveServer, ab_flag              # noqa: E402

RESULTS = ROOT / "results"
ADMIN = {"x-api-key": "admin-key"}


def save(name, obj):
    RESULTS.mkdir(exist_ok=True)
    (RESULTS / f"{name}.json").write_text(json.dumps(obj, indent=1))
    print(f"wrote results/{name}.json", flush=True)


def murmur3_32(data: bytes, seed: int = 0) -> int:
    """MurmurHash3 x86 32-bit, for comparison only."""
    m, h, n = 0xFFFFFFFF, seed, len(data)
    for i in range(0, n - n % 4, 4):
        k = int.from_bytes(data[i:i + 4], "little")
        k = (k * 0xCC9E2D51) & m
        k = ((k << 15) | (k >> 17)) & m
        k = (k * 0x1B873593) & m
        h ^= k
        h = ((h << 13) | (h >> 19)) & m
        h = (h * 5 + 0xE6546B64) & m
    tail = data[n - n % 4:]
    if tail:
        k = int.from_bytes(tail, "little")
        k = (k * 0xCC9E2D51) & m
        k = ((k << 15) | (k >> 17)) & m
        k = (k * 0x1B873593) & m
        h ^= k
    return hashing.fmix32(h ^ n)


def bucketing():
    """Is 10% really 10%, and is the variant split inside a rollout really 50/50, for sequential user ids?

    For each of 200 flag names: 100,000 ids u0..u99999, a 10% rollout, a 50/50 split. Two z-scores per flag:
    the rollout share against 10%, and the treatment share inside the rollout against 50%. A sound hash gives
    z-scores with standard deviation 1 and about 0.3% of them beyond 3.
    """
    words = ["checkout", "search", "pricing", "onboarding", "new-ui", "reco", "exp", "flag", "cart", "signup"]
    salts = [words[k] if k < 10 else f"{words[k % 10]}-{k // 10}" for k in range(200)]
    ids = [f"u{i}" for i in range(100_000)]
    functions = {
        "fnv1a_only": lambda s: hashing.fnv1a32(s.encode()),
        "fnv1a_fmix (used)": hashing.hash32,
        "murmur3_32": lambda s: murmur3_32(s.encode()),
        "sha256_first_4_bytes": lambda s: int.from_bytes(hashlib.sha256(s.encode()).digest()[:4], "big"),
    }
    out = {"flags": len(salts), "ids_per_flag": len(ids), "functions": {}}
    for name, fn in functions.items():
        t0 = time.perf_counter()
        z_roll, z_split, worst = [], [], None
        for salt in salts:
            r = np.fromiter((fn(f"{salt}:rollout:{u}") % 10_000 for u in ids), dtype=np.int64, count=len(ids))
            v = np.fromiter((fn(f"{salt}:variant:{u}") % 10_000 for u in ids), dtype=np.int64, count=len(ids))
            inside = r < 1000
            z_roll.append(float((inside.mean() - 0.1) / np.sqrt(0.09 / len(ids))))
            z_split.append(float(((v[inside] < 5000).mean() - 0.5) / (0.5 / np.sqrt(inside.sum()))))
            if worst is None or abs(z_split[-1]) > abs(worst[1]):
                worst = (salt, z_split[-1], float((v[inside] < 5000).mean()))
        summary = lambda z: {"sd": float(np.std(z)), "max_abs": float(np.max(np.abs(z))), "share_beyond_3": float(np.mean(np.abs(z) > 3))}
        out["functions"][name] = {"rollout_share": summary(z_roll), "split_inside_rollout": summary(z_split),
                                  "worst_flag": {"name": worst[0], "z": worst[1], "treatment_share": worst[2]}, "seconds": time.perf_counter() - t0}
        print(name, out["functions"][name], flush=True)

    # the engine itself: achieved rollout at several settings, and monotonic growth
    f = lambda percent: rules.validate(ab_flag("rollout-check", default_rollout=percent))
    n = 300_000
    out["rollout_accuracy"] = []
    previous = set()
    for percent in (0.1, 1, 5, 10, 25, 50, 100):
        inside = {i for i in range(n) if rules.in_rollout(f(percent), f"user-{i}", percent)}
        out["rollout_accuracy"].append({"asked_percent": percent, "achieved_percent": 100 * len(inside) / n, "units_removed_when_raised": len(previous - inside)})
        previous = inside
    print(out["rollout_accuracy"], flush=True)
    save("bucketing", out)


def cross_language():
    """Python and TypeScript on the same random flags, units and contexts."""
    node = shutil.which("node")
    if node is None:
        print("node is not installed; skipped")
        return
    out = {"runs": []}
    for seed in (101, 102, 103, 104, 105):
        fresh = vectors.generate(4000, seed=seed)
        t0 = time.perf_counter()
        again = [rules.evaluate(c["flag"], c["unit"], c["context"]) for c in fresh["cases"]]
        python_seconds = time.perf_counter() - t0
        assert again == [c["expected"] for c in fresh["cases"]]
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "cases.json"
            path.write_text(json.dumps(fresh))
            got = json.loads(subprocess.run([node, "test/crosscheck.ts", str(path)], cwd=ROOT / "sdk" / "typescript", capture_output=True, text=True, check=True).stdout)
        mismatches = sum(c["expected"] != g for c, g in zip(fresh["cases"], got["results"]))
        hash_mismatches = sum(h["hash32"] != g["hash32"] or h["bucket"] != g["bucket"] for h, g in zip(fresh["hashes"], got["hashes"]))
        reasons = {}
        for c in fresh["cases"]:
            key = c["expected"]["reason"].split(":")[0] + (":not_in_rollout" if c["expected"]["reason"].endswith("not_in_rollout") else "")
            reasons[key] = reasons.get(key, 0) + 1
        out["runs"].append({"seed": seed, "cases": len(fresh["cases"]), "mismatches": mismatches, "hash_vectors": len(fresh["hashes"]), "hash_mismatches": hash_mismatches,
                            "python_microseconds_per_evaluation": 1e6 * python_seconds / len(fresh["cases"]),
                            "typescript_microseconds_per_evaluation": 1000 * got["milliseconds"] / got["evaluations"], "reasons": reasons})
        print(out["runs"][-1], flush=True)
    save("cross_language", out)


def statistics():
    """Do the tests keep their promises? Simulated experiments with a known truth."""
    rng = np.random.default_rng(0)
    out = {}
    sims, n, base = 10_000, 5000, 0.10
    # A/A: no real difference. A 5% test should cry wolf 5% of the time.
    hits = sum(stats.two_proportions(int(rng.binomial(n, base)), n, int(rng.binomial(n, base)), n)["significant"] for _ in range(sims))
    out["aa_false_positive_rate"] = {"simulations": sims, "rate": hits / sims}
    # power: with the sample size the calculator asks for, a real 10% lift should be found 80% of the time
    need = stats.sample_size(base, 0.10)
    hits = sum(stats.two_proportions(int(rng.binomial(need, base)), need, int(rng.binomial(need, base * 1.1)), need)["significant"] for _ in range(sims))
    out["power"] = {"simulations": sims, "per_variant": need, "designed": 0.8, "achieved": hits / sims}
    # coverage of the 95% interval
    covered = 0
    for _ in range(sims):
        r = stats.two_proportions(int(rng.binomial(n, base)), n, int(rng.binomial(n, 0.12)), n)
        covered += r["ci_low"] <= 0.02 <= r["ci_high"]
    out["interval_coverage"] = {"simulations": sims, "nominal": 0.95, "achieved": covered / sims}
    # peeking: look after every tenth of the data and stop at the first "significant". Still an A/A test.
    out["peeking"] = []
    for looks in (1, 2, 5, 10, 20):
        hits = 0
        for _ in range(4000):
            a, b = rng.random(n) < base, rng.random(n) < base
            ca, cb = np.cumsum(a), np.cumsum(b)
            for k in range(1, looks + 1):
                m = n * k // looks
                if stats.two_proportions(int(ca[m - 1]), m, int(cb[m - 1]), m)["significant"]:
                    hits += 1
                    break
        out["peeking"].append({"looks": looks, "false_positive_rate": hits / 4000})
        print(out["peeking"][-1], flush=True)
    # sample ratio mismatch: how often does the check fire on a fair split, and on a slightly broken one?
    out["srm"] = []
    for true_share in (0.50, 0.505, 0.51, 0.52):
        for total in (10_000, 100_000):
            fired = 0
            for _ in range(2000):
                t = int(rng.binomial(total, true_share))
                fired += stats.sample_ratio_mismatch({"control": total - t, "treatment": t}, {"control": 50, "treatment": 50})["mismatch"]
            out["srm"].append({"true_treatment_share": true_share, "units": total, "detected": fired / 2000})
    # revenue (numeric, skewed): Welch test false positive rate on A/A
    hits = sum(stats.welch(list(rng.exponential(20, 2000) * (rng.random(2000) < 0.1)), list(rng.exponential(20, 2000) * (rng.random(2000) < 0.1)))["significant"] for _ in range(2000))
    out["welch_aa_false_positive_rate"] = {"simulations": 2000, "rate": hits / 2000, "note": "revenue per user: 90% zeros, the rest exponential"}
    print({k: v for k, v in out.items() if k not in ("peeking", "srm")}, out["srm"], flush=True)
    save("statistics", out)


def performance():
    """Local evaluation, the service's endpoints, and how fast a kill switch reaches an SDK."""
    out = {}
    flag = rules.validate(ab_flag(default_rollout=50, rules=[{"conditions": [{"attribute": "country", "op": "in", "value": ["US", "CA"]}, {"attribute": "age", "op": "gte", "value": 18}], "rollout": 20}]))
    units = [f"user-{i}" for i in range(200_000)]
    context = {"country": "DE", "age": 30, "plan": "pro"}
    t0 = time.perf_counter()
    for u in units:
        rules.evaluate(flag, u, context)
    out["python_local_microseconds"] = 1e6 * (time.perf_counter() - t0) / len(units)

    store = Store()
    with LiveServer(api.create_app(store)) as live:
        http = httpx.Client(base_url=live.url, headers=ADMIN)
        for i in range(200):                                        # a realistic ruleset: 200 flags
            http.post("/v1/flags", json=ab_flag(f"flag-{i}", default_rollout=50, rules=flag["rules"])).raise_for_status()
        timed = lambda fn, n: sorted(_time(fn) for _ in range(n))
        full = timed(lambda: http.get("/v1/sdk/ruleset"), 200)
        etag = http.get("/v1/sdk/ruleset").headers["etag"]
        cached = timed(lambda: http.get("/v1/sdk/ruleset", headers={"If-None-Match": etag}), 500)
        evaluate = timed(lambda: http.post("/v1/evaluate", json={"flag": "flag-7", "unit": "u1", "context": context, "log_exposure": False}), 1000)
        out["ruleset"] = {"flags": 200, "bytes_full": len(http.get("/v1/sdk/ruleset").content), "bytes_not_modified": 0,
                          "full_ms_p50": 1000 * full[len(full) // 2], "not_modified_ms_p50": 1000 * cached[len(cached) // 2]}
        out["server_evaluate_ms"] = {"p50": 1000 * evaluate[500], "p99": 1000 * evaluate[990], "requests_per_second_one_connection": 1 / pystats.mean(evaluate)}

        sdk = Client(live.url, "sdk-key", flush_at=10 ** 9)
        sdk.refresh()
        t0 = time.perf_counter()
        for u in units:
            sdk.variant("flag-7", u, context)
        out["python_sdk_microseconds_including_exposure_buffering"] = 1e6 * (time.perf_counter() - t0) / len(units)
        pending = len(sdk._exposures)
        t0 = time.perf_counter()
        sdk.flush()
        out["exposure_delivery"] = {"exposures": pending, "seconds": time.perf_counter() - t0, "per_second": pending / (time.perf_counter() - t0)}
        sdk.close()

        out["kill_switch"] = []
        for poll in (0.1, 0.5, 2.0):
            delays = []
            for trial in range(12 if poll < 2 else 6):
                key = f"kill-{poll}-{trial}"
                http.post("/v1/flags", json=ab_flag(key)).raise_for_status()
                sdk = Client(live.url, "sdk-key", poll_seconds=poll).start()
                time.sleep(poll * (trial % 4) / 4 + 0.01)           # press the button at different points of the polling cycle
                t0 = time.perf_counter()
                http.post(f"/v1/flags/{key}/kill").raise_for_status()
                while sdk.evaluate(key, "u1")["reason"] != "disabled":
                    time.sleep(0.002)
                delays.append(time.perf_counter() - t0)
                sdk.close()
            out["kill_switch"].append({"poll_seconds": poll, "trials": len(delays), "mean_seconds": pystats.mean(delays), "max_seconds": max(delays)})
            print(out["kill_switch"][-1], flush=True)
        http.post("/v1/flags", json=ab_flag("server-side")).raise_for_status()
        t0 = time.perf_counter()
        http.post("/v1/flags/server-side/kill")
        r = httpx.post(live.url + "/v1/evaluate", json={"flag": "server-side", "unit": "u1"}, headers={"x-api-key": "sdk-key"}).json()
        out["kill_switch_server_side"] = {"reason_on_next_request": r["reason"], "seconds": time.perf_counter() - t0}
    print({k: v for k, v in out.items() if k != "kill_switch"}, flush=True)
    save("performance", out)


def _time(fn) -> float:
    t0 = time.perf_counter()
    fn()
    return time.perf_counter() - t0


def experiment():
    """One experiment through the whole system, with a planted effect, read back from the results endpoint."""
    rng = np.random.default_rng(7)
    store = Store()
    with LiveServer(api.create_app(store)) as live:
        http = httpx.Client(base_url=live.url, headers=ADMIN)
        http.post("/v1/flags", json=ab_flag("new-checkout")).raise_for_status()
        need = stats.sample_size(0.10, 0.20)
        sdk = Client(live.url, "sdk-key", flush_at=2000)
        sdk.refresh()
        for i in range(2 * need):
            unit = f"user-{i}"
            variant = sdk.variant("new-checkout", unit)
            if rng.random() < (0.10 if variant == "control" else 0.12):         # the planted truth: 10% -> 12%
                sdk.track(unit, "purchase", float(rng.exponential(30)))
        sdk.close()
        binary = http.get("/v1/experiments/new-checkout/results?metric=purchase").json()
        numeric = http.get("/v1/experiments/new-checkout/results?metric=purchase&binary=false").json()
    out = {"planted": {"control_rate": 0.10, "treatment_rate": 0.12, "difference": 0.02}, "planned_per_variant": need, "units": binary["units"], "srm": binary["srm"],
           "conversion": binary["comparisons"]["treatment"], "revenue_per_user": numeric["comparisons"]["treatment"]}
    print(json.dumps(out, indent=1), flush=True)
    save("experiment", out)


EXPERIMENTS = {"cross_language": cross_language, "statistics": statistics, "performance": performance, "experiment": experiment, "bucketing": bucketing}

if __name__ == "__main__":
    for name in sys.argv[1:] or list(EXPERIMENTS):
        t0 = time.time()
        print(f"== {name}", flush=True)
        EXPERIMENTS[name]()
        print(f"   {time.time() - t0:.0f} s", flush=True)
