# © 2026 Strategos Pty Ltd. All rights reserved.
# Aut Viam Inveniam Aut Faciam
"""GitHub calls: owner type, repository and whether it is empty; and, in a
``--full`` run only, creating the repository and its "pypi" environment.

The token is held in memory only and never logged.
"""

from __future__ import annotations

import datetime
import json
import time
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass

from kovac.core.errors import KovacError, error
from kovac.core.http import HttpClient, HttpResponse, TransportError
from kovac.core.models import GitHubState, GitHubStatus

API = "https://api.github.com"
API_VERSION = "2022-11-28"
RETRY_DELAY = 2.0
ENVIRONMENT = "pypi"


@dataclass(frozen=True)
class CreatedRepo:
    html_url: str
    clone_url: str
    existed_empty: bool = False
    """True when the name was already taken by an empty repository (left as it was)."""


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

    def _send(
        self, method: str, path: str, owner: str, action: str, body: object | None = None
    ) -> HttpResponse:
        """One call with the shared error mapping; returns any other status to the caller."""
        url = API + path
        headers = self._headers()
        data = None
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json; charset=utf-8"
        for attempt in (1, 2):
            try:
                response = self.http.request(method, url, headers, data, follow_redirects=False)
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

    def _get(self, path: str, owner: str, action: str) -> HttpResponse:
        return self._send("GET", path, owner, action)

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

    # --- writing (used only in a --full run) ---------------------------------------------

    def token_login(self) -> str:
        """The login of the token's own user."""
        action = "token identity lookup"
        response = self._get("/user", "", action)
        if response.status != 200:
            raise self._unexpected(response, action)
        try:
            login = response.json().get("login")
        except (ValueError, AttributeError, UnicodeDecodeError):
            login = None
        if not isinstance(login, str) or not login:
            raise self._unexpected(response, action)
        return login

    def create_repo(self, owner: str, repo: str, description: str) -> CreatedRepo:
        """Create a public, empty repository. Never deletes or changes an existing one.

        For a user account, the token must belong to that user. If the name is
        taken, an empty repository is reported back; a non-empty one is exit 5.
        """
        action = "repository creation"
        if self.owner_type(owner) == "User":
            login = self.token_login()
            if login.casefold() != owner.casefold():
                raise error("cannot_create_for_other_user", org=owner, login=login)
            path = "/user/repos"
        else:
            path = f"/orgs/{_q(owner)}/repos"
        body = {
            "name": repo,
            "description": description,
            "private": False,
            "has_issues": True,
            "has_projects": False,
            "has_wiki": False,
            "auto_init": False,
        }
        response = self._send("POST", path, owner, action, body)
        fallback = CreatedRepo(f"https://github.com/{owner}/{repo}", clone_url(owner, repo))
        if response.status == 201:
            try:
                data = response.json()
            except (ValueError, UnicodeDecodeError):
                data = {}
            if not isinstance(data, dict):
                data = {}
            return CreatedRepo(
                str(data.get("html_url") or fallback.html_url),
                str(data.get("clone_url") or fallback.clone_url),
            )
        if response.status == 422:
            exists, url, renamed = self.repo_exists(owner, repo)
            if renamed:
                raise error("github_repo_renamed", org=owner, repo=repo)
            if exists and self.repo_is_empty(owner, repo):
                return CreatedRepo(url or fallback.html_url, fallback.clone_url, existed_empty=True)
            if exists:
                raise error("github_repo_exists", org=owner, repo=repo)
        if response.status == 404:
            raise error("github_forbidden", action=action, org=owner, gh_message=_gh_message(response))
        raise self._unexpected(response, action)

    def has_environment(self, owner: str, repo: str, name: str = ENVIRONMENT) -> bool:
        action = "environment lookup"
        response = self._get(f"/repos/{_q(owner)}/{_q(repo)}/environments/{_q(name)}", owner, action)
        if response.status == 200:
            return True
        if response.status == 404:
            return False
        raise self._unexpected(response, action)

    def ensure_environment(self, owner: str, repo: str, name: str = ENVIRONMENT) -> str | None:
        """Create (or keep) the environment. Returns None, or why it could not be made.

        Never fatal: the caller warns and lists it for the person to do by hand.
        """
        action = "environment creation"
        try:
            response = self._send(
                "PUT", f"/repos/{_q(owner)}/{_q(repo)}/environments/{_q(name)}", owner, action, {}
            )
        except KovacError as exc:
            return exc.message
        if response.status == 200:
            return None
        message = _gh_message(response)
        return f"HTTP {response.status}" + (f": {message}" if message else "")


def clone_url(owner: str, repo: str) -> str:
    return f"https://github.com/{owner}/{repo}.git"
