"""The Python SDK: evaluate flags locally, in microseconds, without a network call per decision.

    client = Client("http://localhost:8000", "sdk-key")
    client.refresh()                                   # or client.start() to poll in the background
    if client.variant("new-checkout", user_id, {"country": "US"}, default="control") == "treatment":
        ...
    client.track(user_id, "purchase", 39.0)
    client.flush()

The ruleset is fetched with If-None-Match, so a poll that finds nothing new costs one small request. If the
service cannot be reached, the client keeps answering from the last ruleset it has; with no ruleset at all
it returns the caller's default. A flag service that is down must never take the product down with it.
"""
import threading

import httpx

from . import rules


class Client:
    def __init__(self, base_url: str, api_key: str, poll_seconds: float = 10.0, flush_at: int = 500, transport=None, timeout: float = 2.0):
        self._http = httpx.Client(base_url=base_url, headers={"x-api-key": api_key}, timeout=timeout, transport=transport)
        self.poll_seconds, self.flush_at = poll_seconds, flush_at
        self._flags, self._etag, self.version = {}, None, None
        self._seen, self._exposures, self._events = set(), [], []
        self._lock, self._stop, self._thread = threading.Lock(), threading.Event(), None
        self.stats = {"refreshes": 0, "not_modified": 0, "refresh_errors": 0, "flush_errors": 0, "defaults_served": 0}

    # ruleset -------------------------------------------------------------------------------------------
    def refresh(self) -> bool:
        """Fetch the ruleset if it changed. Returns True when new rules were loaded. Never raises."""
        try:
            response = self._http.get("/v1/sdk/ruleset", headers={"If-None-Match": self._etag} if self._etag else {})
            if response.status_code == 304:
                self.stats["not_modified"] += 1
                return False
            response.raise_for_status()
            body = response.json()
        except (httpx.HTTPError, ValueError):
            self.stats["refresh_errors"] += 1
            return False
        with self._lock:
            self._flags, self._etag, self.version = body["flags"], response.headers.get("ETag"), body["version"]
        self.stats["refreshes"] += 1
        return True

    def start(self):
        """Poll for changes and flush buffers in a background thread until close()."""
        self.refresh()

        def loop():
            while not self._stop.wait(self.poll_seconds):
                self.refresh()
                self.flush()
        self._thread = threading.Thread(target=loop, daemon=True)
        self._thread.start()
        return self

    # decisions -----------------------------------------------------------------------------------------
    def evaluate(self, flag_key: str, unit: str, context: dict = None) -> dict:
        """The full result, or None if the flag is unknown to this client."""
        flag = self._flags.get(flag_key)
        if flag is None:
            return None
        result = rules.evaluate(flag, unit, context)
        if result["in_experiment"]:
            key = (flag_key, unit)
            with self._lock:
                if key not in self._seen:                # one exposure per unit and flag is enough
                    self._seen.add(key)
                    self._exposures.append({"flag": flag_key, "unit": unit, "variant": result["variant"]})
            if len(self._exposures) >= self.flush_at:
                self.flush()
        return result

    def variant(self, flag_key: str, unit: str, context: dict = None, default: str = None) -> str:
        result = self.evaluate(flag_key, unit, context)
        if result is None:
            self.stats["defaults_served"] += 1
            return default
        return result["variant"]

    def track(self, unit: str, metric: str, value: float = 1.0):
        with self._lock:
            self._events.append({"unit": unit, "metric": metric, "value": value})
        if len(self._events) >= self.flush_at:
            self.flush()

    # delivery ------------------------------------------------------------------------------------------
    def flush(self) -> bool:
        """Send buffered exposures and events. On failure they are kept for the next attempt."""
        with self._lock:
            exposures, events, self._exposures, self._events = self._exposures, self._events, [], []
        ok = True
        for path, rows in (("/v1/exposures", exposures), ("/v1/events", events)):   # exposures first: an event counts only after its exposure
            for i in range(0, len(rows), 5000):
                chunk = rows[i:i + 5000]
                try:
                    self._http.post(path, json=chunk).raise_for_status()
                except httpx.HTTPError:
                    ok = False
                    self.stats["flush_errors"] += 1
                    with self._lock:
                        (self._exposures if path == "/v1/exposures" else self._events).extend(rows[i:])
                    break
        return ok

    def close(self):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
        self.flush()
        self._http.close()
