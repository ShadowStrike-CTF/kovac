# © 2026 Strategos Pty Ltd. All rights reserved.
# Aut Viam Inveniam Aut Faciam
"""Read-only GitHub lookups: owner type, repository, and whether it is empty.

Not built yet: the calls that create a repository or an environment.
The token is held in memory only and never logged.
"""

from __future__ import annotations

import datetime
import time
import urllib.parse
from collections.abc import Callable

from kovac.core.errors import KovacError, error
from kovac.core.http import HttpClient, HttpResponse, TransportError
from kovac.core.models import GitHubState, GitHubStatus

API = "https://api.github.com"
API_VERSION = "2022-11-28"
RETRY_DELAY = 2.0


def _q(part: str) -> str:
    return urllib.parse.quote(part, safe="")


def _gh_message(response: HttpResponse) -> str:
    try:
        data = response.json()
    except (ValueError, UnicodeDecodeError):
        return ""
    return str(data.get("message", "")) if isinstance(data, dict) else ""


def _reset_time(raw: str | None) -> str:
    try:
        moment = datetime.datetime.fromtimestamp(int(raw or ""), tz=datetime.timezone.utc)
    except (ValueError, OverflowError, OSError):
        return "an unknown time"
    return moment.astimezone().strftime("%Y-%m-%d %H:%M %Z")


class GitHubClient:
    def __init__(
        self,
        http: HttpClient,
        token: str,
        user_agent: str,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.http = http
        self._token = token
        self.user_agent = user_agent
        self.sleep = sleep

    def __repr__(self) -> str:  # never show the token
        return "GitHubClient(token=<hidden>)"

    def _headers(self) -> dict[str, str]:
        return {
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {self._token}",
            "X-GitHub-Api-Version": API_VERSION,
            "User-Agent": self.user_agent,
        }

    def _get(self, path: str, owner: str, action: str) -> HttpResponse:
        """GET with the shared error mapping; returns any other status to the caller."""
        url = API + path
        for attempt in (1, 2):
            try:
                response = self.http.request("GET", url, self._headers(), follow_redirects=False)
            except TransportError as exc:
                raise error("github_network", reason=exc.reason) from exc
            status = response.status
            if status == 401:
                raise error("github_auth")
            if status == 429 or (status == 403 and response.headers.get("x-ratelimit-remaining") == "0"):
                raise error("github_rate_limited", local_time=_reset_time(response.headers.get("x-ratelimit-reset")))
            if status == 403:
                raise error("github_forbidden", action=action, org=owner, gh_message=_gh_message(response))
            if 500 <= status <= 599:
                if attempt == 1:
                    self.sleep(RETRY_DELAY)
                    continue
                raise error("github_server", status=status, action=action)
            return response
        raise AssertionError("unreachable")

    def _unexpected(self, response: HttpResponse, action: str) -> KovacError:
        return error("github_unexpected", status=response.status, action=action, gh_message=_gh_message(response))

    def owner_type(self, owner: str) -> str:
        """``"Organization"`` or ``"User"``. An unknown owner is exit 8."""
        action = "owner lookup"
        response = self._get(f"/users/{_q(owner)}", owner, action)
        if response.status == 404:
            raise error("github_owner_not_found", org=owner)
        if response.status != 200:
            raise self._unexpected(response, action)
        try:
            kind = response.json().get("type")
        except (ValueError, AttributeError, UnicodeDecodeError):
            kind = None
        if kind not in ("Organization", "User"):
            raise self._unexpected(response, action)
        return kind

    def repo_exists(self, owner: str, repo: str) -> tuple[bool, str | None, bool]:
        """``(exists, html_url, renamed)``. A redirect means the repository was renamed."""
        action = "repository lookup"
        response = self._get(f"/repos/{_q(owner)}/{_q(repo)}", owner, action)
        if response.status == 404:
            return False, None, False
        if response.status in (301, 302, 307, 308):
            return True, f"https://github.com/{owner}/{repo}", True
        if response.status != 200:
            raise self._unexpected(response, action)
        try:
            url = response.json().get("html_url")
        except (ValueError, AttributeError, UnicodeDecodeError):
            url = None
        return True, url or f"https://github.com/{owner}/{repo}", False

    def repo_is_empty(self, owner: str, repo: str) -> bool:
        action = "empty-repository check"
        response = self._get(f"/repos/{_q(owner)}/{_q(repo)}/commits?per_page=1", owner, action)
        if response.status == 409:
            return True
        if response.status == 200:
            return False
        raise self._unexpected(response, action)

    def repo_status(self, owner: str, repo: str) -> GitHubStatus:
        """Owner check, then repository, then emptiness. Errors become ``unknown``."""
        try:
            self.owner_type(owner)
            exists, url, renamed = self.repo_exists(owner, repo)
            if not exists:
                return GitHubStatus(GitHubState.ABSENT)
            if renamed:
                return GitHubStatus(GitHubState.EXISTS, url, reason="redirects to another name")
            empty = self.repo_is_empty(owner, repo)
            return GitHubStatus(GitHubState.EXISTS_EMPTY if empty else GitHubState.EXISTS, url)
        except KovacError as exc:
            return GitHubStatus(GitHubState.UNKNOWN, reason=exc.message, exit_code=int(exc.exit_code))
