import importlib.util
import os
import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parent.parent / "src"

os.environ.setdefault("HOSTS_TABLE", "uptime-hosts")
os.environ.setdefault("CHECKS_TABLE", "uptime-checks")
os.environ.setdefault("HOME_REGION", "us-east-1")
os.environ.setdefault("AWS_DEFAULT_REGION", "us-east-1")
sys.path.insert(0, str(SRC / "management"))


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="session")
def mgmt():
    return _load("management_handler", SRC / "management" / "handler.py")


@pytest.fixture(scope="session")
def monitor():
    return _load("monitor_handler", SRC / "monitor" / "handler.py")
