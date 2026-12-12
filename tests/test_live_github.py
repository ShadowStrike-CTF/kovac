# © 2026 Strategos Pty Ltd. All rights reserved.
# Aut Viam Inveniam Aut Faciam
"""Contract tests for kovac's GitHub calls, against one sandbox repository.

Skipped unless KOVAC_LIVE_GITHUB=1. They then need GITHUB_TOKEN: a token for
the sandbox repository only. The token is read from the environment inside the
helpers below and never passed to a function, so a failing test cannot show it.
Every call is made through kovac's own client; responses are checked field by
field and nothing is stored.

Writes: the environment PUT on the sandbox only. The create request names the
sandbox repository itself, so GitHub can refuse it (403) or say the name is
taken (422); it can never create a repository.
"""

from __future__ import annotations

import os

import pytest

from kovac import __version__
from kovac.core.errors import GitHubApiError, GitHubAuthError
from kovac.core.github import API, API_VERSION, GitHubClient
from kovac.core.http import UrllibClient

pytestmark = pytest.mark.skipif(os.environ.get("KOVAC_LIVE_GITHUB") != "1", reason="KOVAC_LIVE_GITHUB=1 not set")

OWNER = "ShadowStrike-CTF"
REPO = "kovac-sandbox"
#: Made up: no GitHub account has this name.
MADE_UP_OWNER = "no-such-owner-for-kovac-tests-0412"
#: Made up: not a token, and not derived from one.
WRONG_TOKEN = "made-up-not-a-token-0000"
USER_AGENT = f"kovac/{__version__}"


def _live(call, *args):
    """Make one call; on any failure, raise it again without the frames below
    (they hold the request headers)."""
    try:
        return call(*args)
    except Exception as exc:  # noqa: BLE001
        raise exc.with_traceback(None) from None


def _sandbox_client() -> GitHubClient:
    if not os.environ.get("GITHUB_TOKEN"):
        pytest.fail("GITHUB_TOKEN is not set")
    return GitHubClient(UrllibClient(), os.environ["GITHUB_TOKEN"], USER_AGENT)


@pytest.fixture
def client() -> GitHubClient:
    return _sandbox_client()


def _raw_get(path: str):
    """GET with the sandbox token: (status, decoded JSON or None)."""
    try:
        response = UrllibClient().request("GET", API + path, {
            "Accept": "application/vnd.github+json",
            "Authorization": "Bearer " + os.environ["GITHUB_TOKEN"],
            "X-GitHub-Api-Version": API_VERSION,
            "User-Agent": USER_AGENT,
        }, follow_redirects=False)
        try:
            data = response.json()
        except ValueError:
            data = None
        return response.status, data
    except Exception as exc:  # noqa: BLE001
        raise exc.with_traceback(None) from None


def test_owner_type_of_the_sandbox_owner(client):
    assert _live(client.owner_type, OWNER) == "User"


def test_who_am_i_is_the_sandbox_owner(client):
    assert _live(client.token_login).casefold() == OWNER.casefold()


def test_repository_exists_with_the_fields_kovac_uses(client):
    assert _live(client.repo_exists, OWNER, REPO) == (True, f"https://github.com/{OWNER}/{REPO}", False)
    status, data = _raw_get(f"/repos/{OWNER}/{REPO}")
    assert status == 200
    assert data["html_url"] == f"https://github.com/{OWNER}/{REPO}"
    assert data["clone_url"] == f"https://github.com/{OWNER}/{REPO}.git"
    assert data["default_branch"] == "main"
    assert isinstance(data["size"], int)


def test_empty_check_matches_what_github_answers(client):
    status, _ = _raw_get(f"/repos/{OWNER}/{REPO}/commits?per_page=1")
    assert status in (200, 409)
    assert _live(client.repo_is_empty, OWNER, REPO) is (status == 409)


def test_environment_put_then_found(client):
    assert _live(client.ensure_environment, OWNER, REPO) is None
    assert _live(client.has_environment, OWNER, REPO) is True


def test_create_is_refused_for_a_token_limited_to_one_repository(client):
    with pytest.raises(GitHubAuthError) as info:
        _live(client.create_repo, OWNER, REPO, "Made-up description for a contract test.")
    assert info.value.exit_code == 6
    assert info.value.message.startswith(f"GitHub refused repository creation on {OWNER} (")
    assert info.value.hint == "Check token permissions and, for an organisation, SSO authorisation of the token."


def test_a_wrong_token_is_rejected_exit_6():
    wrong = GitHubClient(UrllibClient(), WRONG_TOKEN, USER_AGENT)
    with pytest.raises(GitHubAuthError) as info:
        _live(wrong.owner_type, OWNER)
    assert info.value.exit_code == 6
    assert info.value.message == "GitHub rejected the token (401)."


def test_an_unknown_owner_is_exit_8(client):
    with pytest.raises(GitHubApiError) as info:
        _live(client.owner_type, MADE_UP_OWNER)
    assert info.value.exit_code == 8
    assert info.value.message == f'GitHub owner "{MADE_UP_OWNER}" not found.'
