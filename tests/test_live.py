# © 2026 Strategos Pty Ltd. All rights reserved.
# Aut Viam Inveniam Aut Faciam
"""Live read-only PyPI checks. Run only with KOVAC_LIVE=1. No GitHub call."""

from __future__ import annotations

import os

import pytest

from kovac.core.http import UrllibClient
from kovac.core.models import PyPIState
from kovac.core.pypi import PyPIClient

pytestmark = pytest.mark.skipif(os.environ.get("KOVAC_LIVE") != "1", reason="KOVAC_LIVE=1 not set")

TAKEN_NAME = "requests"
FREE_NAME = "zzqx-free-name-check-0412"


def _client() -> PyPIClient:
    return PyPIClient(UrllibClient(), "kovac/1.0.0")


def _skip_if_unreachable(status):
    if status.state == PyPIState.UNKNOWN:
        pytest.skip(f"PyPI not reachable from here: {status.reason}")


def test_live_known_taken_name():
    status = _client().check(TAKEN_NAME)
    _skip_if_unreachable(status)
    assert status.state == PyPIState.TAKEN
    assert status.latest_version
    assert status.last_upload


def test_live_known_free_name():
    status = _client().check(FREE_NAME)
    _skip_if_unreachable(status)
    assert status.state == PyPIState.AVAILABLE_UNCONFIRMED
