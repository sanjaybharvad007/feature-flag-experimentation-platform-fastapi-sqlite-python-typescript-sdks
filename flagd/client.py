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
