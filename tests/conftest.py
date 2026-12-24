from __future__ import annotations

import logging
import os

import pytest


@pytest.fixture(scope="session", autouse=True)
def quiet_logging(tmp_path_factory):
    """Keep test runs out of the user's state directory and stderr."""
    os.environ.setdefault("KOMPONIST_LOG_DIR", str(tmp_path_factory.mktemp("logs")))
    root = logging.getLogger()
    root.addHandler(logging.NullHandler())
    root.setLevel(logging.INFO)
    yield
