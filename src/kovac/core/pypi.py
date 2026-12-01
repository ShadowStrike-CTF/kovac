# © 2026 Strategos Pty Ltd. All rights reserved.
# Aut Viam Inveniam Aut Faciam
"""Read-only PyPI name check.

200 means taken, 404 means not found (available, unconfirmed), anything else
is unknown. A 404 is not a guarantee: PyPI can still refuse a name at the
first upload.
"""

from __future__ import annotations

import json
import urllib.parse
from typing import Any

from kovac.core.http import HttpClient, TransportError
from kovac.core.models import Owner, PyPIState, PyPIStatus

PYPI_JSON_URL = "https://pypi.org/pypi/{slug}/json"
AVAILABLE_CAVEAT = (
    "(PyPI may still refuse a name that is too similar to an existing project; "
    "final confirmation happens at first publish.)"
)
METADATA_FIELDS = ("author", "author_email", "maintainer", "maintainer_email")


def _owners(data: dict[str, Any]) -> tuple[tuple[Owner, ...], bool, str | None]:
    ownership = data.get("ownership")
    if isinstance(ownership, dict) and isinstance(ownership.get("roles"), list):
        owners = tuple(
            Owner(str(role.get("user")), str(role.get("role")))
            for role in ownership["roles"]
            if isinstance(role, dict) and role.get("user")
        )
        organization = ownership.get("organization")
        return owners, False, str(organization) if organization else None
    info = data.get("info") if isinstance(data.get("info"), dict) else {}
    owners = tuple(Owner(str(info[name]), name) for name in METADATA_FIELDS if info.get(name))
    return owners, True, None


def _last_upload(data: dict[str, Any]) -> str | None:
    releases = data.get("releases")
    if not isinstance(releases, dict):
        return None
    times = [
        item["upload_time_iso_8601"]
        for files in releases.values()
        if isinstance(files, list)
        for item in files
        if isinstance(item, dict) and isinstance(item.get("upload_time_iso_8601"), str)
    ]
    return max(times) if times else None


class PyPIClient:
    def __init__(self, http: HttpClient, user_agent: str) -> None:
        self.http = http
        self.user_agent = user_agent

    def check(self, slug: str) -> PyPIStatus:
        url = PYPI_JSON_URL.format(slug=urllib.parse.quote(slug, safe=""))
        headers = {"Accept": "application/json", "User-Agent": self.user_agent}
        try:
            response = self.http.request("GET", url, headers)
        except TransportError as exc:
            return PyPIStatus(PyPIState.UNKNOWN, reason=exc.reason)
        if response.status == 404:
            return PyPIStatus(PyPIState.AVAILABLE_UNCONFIRMED)
        if response.status != 200:
            return PyPIStatus(PyPIState.UNKNOWN, reason=f"HTTP {response.status}")
        try:
            data = response.json()
        except (ValueError, UnicodeDecodeError, json.JSONDecodeError):
            data = None
        if not isinstance(data, dict):
            return PyPIStatus(PyPIState.TAKEN, reason="the PyPI response could not be read")
        owners, from_metadata, organization = _owners(data)
        info = data.get("info") if isinstance(data.get("info"), dict) else {}
        version = info.get("version")
        return PyPIStatus(
            PyPIState.TAKEN,
            owners=owners,
            owners_from_metadata=from_metadata,
            organization=organization,
            latest_version=str(version) if version else None,
            last_upload=_last_upload(data),
        )
