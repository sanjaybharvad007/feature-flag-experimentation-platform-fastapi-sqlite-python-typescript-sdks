import pathlib
import shutil
import socket
import sys
import threading
import time

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
TS = ROOT / "sdk" / "typescript"

ADMIN, READER, SDK = {"x-api-key": "admin-key"}, {"x-api-key": "reader-key"}, {"x-api-key": "sdk-key"}


def ab_flag(key="checkout", **changes):
    flag = {"key": key, "enabled": True, "variants": [{"name": "control", "weight": 50}, {"name": "treatment", "weight": 50}], "default_rollout": 100}
    flag.update(changes)
    return flag


@pytest.fixture()
def node():
    """Path of a Node.js that can run TypeScript files directly (22.18 or newer); otherwise the test is skipped."""
    import subprocess
    binary = shutil.which("node")
    if binary is None:
        pytest.skip("node is not installed")
    major, minor = (int(x) for x in subprocess.run([binary, "--version"], capture_output=True, text=True).stdout.strip().lstrip("v").split(".")[:2])
    if (major, minor) < (22, 18):
        pytest.skip("node 22.18+ is needed to run .ts files directly")
    return binary
