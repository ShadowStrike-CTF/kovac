# © 2026 Strategos Pty Ltd. All rights reserved.
# Aut Viam Inveniam Aut Faciam
"""The read-only PyPI check, against a fake HTTP client."""

from __future__ import annotations

from fakes import FakeHttp, response

from kovac.core.http import TransportError
from kovac.core.models import Owner, PyPIState
from kovac.core.pypi import AVAILABLE_CAVEAT, PyPIClient

URL = "https://pypi.org/pypi/demo-tool/json"

# Shape of a real 200 response, with made-up values.
TAKEN = {
    "info": {"version": "0.0.3", "author": "Someone", "author_email": "a@example.invalid"},
    "ownership": {"organization": None, "roles": [{"role": "Owner", "user": "demo-owner"}, {"role": "Maintainer", "user": "helper"}]},
    "releases": {
        "0.0.1": [{"upload_time_iso_8601": "2026-01-02T03:04:05.000000Z"}],
        "0.0.3": [
            {"upload_time_iso_8601": "2026-03-01T00:00:00.000000Z"},
            {"upload_time_iso_8601": "2026-03-01T00:00:09.000000Z"},
        ],
        "0.0.2": [],
    },
}


def _check(*answers):
    http = FakeHttp().add("GET", URL, *answers)
    return PyPIClient(http, "kovac/1.0.0").check("demo-tool"), http


def test_404_is_available_unconfirmed():
    status, http = _check(response(404, {"message": "Not Found"}))
    assert status.state == PyPIState.AVAILABLE_UNCONFIRMED
    call = http.calls[0]
    assert call.headers == {"Accept": "application/json", "User-Agent": "kovac/1.0.0"}
    assert call.follow_redirects is True


def test_200_is_taken_with_owners_version_and_last_upload():
    status, _ = _check(response(200, TAKEN))
    assert status.state == PyPIState.TAKEN
    assert status.owners == (Owner("demo-owner", "Owner"), Owner("helper", "Maintainer"))
    assert status.owners_from_metadata is False
    assert status.organization is None
    assert status.latest_version == "0.0.3"
    assert status.last_upload == "2026-03-01T00:00:09.000000Z"


def test_organization_is_reported():
    data = {**TAKEN, "ownership": {"organization": "demo-org", "roles": []}}
    assert _check(response(200, data))[0].organization == "demo-org"


def test_without_ownership_falls_back_to_package_metadata():
    data = {key: value for key, value in TAKEN.items() if key != "ownership"}
    status, _ = _check(response(200, data))
    assert status.owners == (Owner("Someone", "author"), Owner("a@example.invalid", "author_email"))
    assert status.owners_from_metadata is True


def test_missing_fields_stay_unknown():
    status, _ = _check(response(200, {"info": {}}))
    assert status.state == PyPIState.TAKEN
    assert (status.latest_version, status.last_upload, status.owners) == (None, None, ())


def test_other_status_is_unknown():
    status, _ = _check(response(503))
    assert status.state == PyPIState.UNKNOWN
    assert status.reason == "HTTP 503"


def test_network_failure_is_unknown():
    status, _ = _check(TransportError("timed out"))
    assert status.state == PyPIState.UNKNOWN
    assert status.reason == "timed out"


def test_caveat_text():
    assert AVAILABLE_CAVEAT == (
        "(PyPI may still refuse a name that is too similar to an existing project; "
        "final confirmation happens at first publish.)"
    )
