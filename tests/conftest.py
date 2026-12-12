"""Shared fixtures: fake clock / transports wired into StrataVac."""

from __future__ import annotations

import os
import sys

# Make ``src`` importable even when pytest is invoked without PYTHONPATH.
_SRC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src")
if os.path.isdir(_SRC) and _SRC not in sys.path:
    sys.path.insert(0, _SRC)

import pytest  # noqa: E402

from fakes import FakeClock  # noqa: E402


@pytest.fixture()
def clock() -> FakeClock:
    return FakeClock()
