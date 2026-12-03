# © 2026 Strategos Pty Ltd. All rights reserved.
# Aut Viam Inveniam Aut Faciam
"""GitHub lookups, repository and environment creation, and the shared error
mapping, all against a fake: no test reaches GitHub."""

from __future__ import annotations

import pytest
from fakes import FakeHttp, response

from kovac.core.errors import GitHubApiError, GitHubAuthError, NetworkError
from kovac.core.github import GitHubClient
from kovac.core.http import TransportError
from kovac.core.models import GitHubState

TOKEN = "test-token-7d1e5c"
OWNER_URL = "https://api.github.com/users/Example-Org"
REPO_URL = "https://api.github.com/repos/Example-Org/demo-tool"
COMMITS_URL = REPO_URL + "/commits?per_page=1"


def _client(http, sleeps=None):
    return GitHubClient(http, TOKEN, "kovac/1.0.0", sleep=(sleeps.append if sleeps is not None else lambda s: None))


def _org_ok(http):
    return http.add("GET", OWNER_URL, response(200, {"type": "Organization"}))


def test_headers_and_no_redirect_following():
    http = _org_ok(FakeHttp())
    assert _client(http).owner_type("Example-Org") == "Organization"
    call = http.calls[0]
    assert call.headers == {
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {TOKEN}",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "kovac/1.0.0",
    }
    assert call.follow_redirects is False


def test_token_is_not_in_the_repr():
    assert TOKEN not in repr(_client(FakeHttp()))


def test_owner_user_type():
    http = FakeHttp().add("GET", OWNER_URL, response(200, {"type": "User"}))
    assert _client(http).owner_type("Example-Org") == "User"


def test_owner_not_found_exit_8():
    http = FakeHttp().add("GET", OWNER_URL, response(404, {"message": "Not Found"}))
    with pytest.raises(GitHubApiError) as info:
        _client(http).owner_type("Example-Org")
    assert info.value.exit_code == 8
    assert info.value.message == 'GitHub owner "Example-Org" not found.'


def test_path_parts_are_encoded():
    http = FakeHttp().add("GET", "https://api.github.com/users/a%2Fb%3Fx", response(200, {"type": "User"}))
    assert _client(http).owner_type("a/b?x") == "User"


@pytest.mark.parametrize(
    ("answers", "state"),
    [
        ((response(404),), GitHubState.ABSENT),
        ((response(200, {"html_url": "https://github.com/Example-Org/demo-tool"}),), "commits"),
    ],
)
def test_repo_status_absent_or_exists(answers, state):
    http = _org_ok(FakeHttp()).add("GET", REPO_URL, *answers)
    if state == "commits":
        http.add("GET", COMMITS_URL, response(200, [{"sha": "x"}]))
        state = GitHubState.EXISTS
    status = _client(http).repo_status("Example-Org", "demo-tool")
    assert status.state == state


def test_repo_status_exists_empty():
    http = _org_ok(FakeHttp())
    http.add("GET", REPO_URL, response(200, {"html_url": "https://github.com/Example-Org/demo-tool"}))
    http.add("GET", COMMITS_URL, response(409, {"message": "Git Repository is empty."}))
    status = _client(http).repo_status("Example-Org", "demo-tool")
    assert status.state == GitHubState.EXISTS_EMPTY
    assert status.url == "https://github.com/Example-Org/demo-tool"


def test_repo_status_renamed_counts_as_exists():
    http = _org_ok(FakeHttp()).add("GET", REPO_URL, response(301, {"message": "Moved Permanently"}))
    status = _client(http).repo_status("Example-Org", "demo-tool")
    assert status.state == GitHubState.EXISTS
    assert status.reason == "redirects to another name"
    assert [c.url for c in http.calls] == [OWNER_URL, REPO_URL]


# --- the error table, every row ----------------------------------------------------

@pytest.mark.parametrize(
    ("answer", "cls", "code", "message"),
    [
        (response(401, {"message": "Bad credentials"}), GitHubAuthError, 6, "GitHub rejected the token (401)."),
        (response(403, {"message": "Resource not accessible"}), GitHubAuthError, 6,
         "GitHub refused owner lookup on Example-Org (403): Resource not accessible"),
        (response(403, {"message": "rate"}, {"x-ratelimit-remaining": "0", "x-ratelimit-reset": "0"}), NetworkError, 7, None),
        (response(429, {"message": "slow down"}), NetworkError, 7, None),
        (TransportError("Name or service not known"), NetworkError, 7, "Could not reach GitHub: Name or service not known."),
        (response(418, {"message": "teapot"}), GitHubApiError, 8, "Unexpected GitHub response 418 during owner lookup: teapot"),
    ],
)
def test_error_mapping(answer, cls, code, message):
    http = FakeHttp().add("GET", OWNER_URL, answer)
    with pytest.raises(cls) as info:
        _client(http).owner_type("Example-Org")
    assert info.value.exit_code == code
    if message:
        assert info.value.message == message
    if code == 7 and "rate" in str(answer):
        assert info.value.message.startswith("GitHub rate limit reached; resets at ")


def test_5xx_retries_once_after_2_seconds_then_exit_8():
    sleeps: list[float] = []
    http = FakeHttp().add("GET", OWNER_URL, response(502), response(503))
    with pytest.raises(GitHubApiError) as info:
        _client(http, sleeps).owner_type("Example-Org")
    assert sleeps == [2.0]
    assert len(http.calls) == 2
    assert info.value.message == "GitHub server error (503) during owner lookup."


def test_5xx_then_success():
    sleeps: list[float] = []
    http = FakeHttp().add("GET", OWNER_URL, response(500), response(200, {"type": "Organization"}))
    assert _client(http, sleeps).owner_type("Example-Org") == "Organization"
    assert sleeps == [2.0]


def test_repo_status_turns_errors_into_unknown_with_the_code():
    http = FakeHttp().add("GET", OWNER_URL, response(401))
    status = _client(http).repo_status("Example-Org", "demo-tool")
    assert status.state == GitHubState.UNKNOWN
    assert status.exit_code == 6
    assert status.reason == "GitHub rejected the token (401)."


def test_token_never_appears_in_any_error_text():
    for answer in (response(401), response(403, {"message": TOKEN[:4]}), response(500), TransportError("x")):
        http = FakeHttp().add("GET", OWNER_URL, answer)
        status = _client(http).repo_status("Example-Org", "demo-tool")
        assert TOKEN not in (status.reason or "")


# --- creation (a --full run only) ----------------------------------------------------

CREATE_ORG = "https://api.github.com/orgs/Example-Org/repos"
CREATE_USER = "https://api.github.com/user/repos"
ENV_URL = REPO_URL + "/environments/pypi"
PUBLIC_LINE = "Strategos tool. Coming soon."


def test_g5a_create_in_org_body_and_result():
    http = _org_ok(FakeHttp()).add(
        "POST", CREATE_ORG,
        response(201, {"html_url": "https://github.com/Example-Org/demo-tool", "clone_url": "https://github.com/Example-Org/demo-tool.git"}),
    )
    created = _client(http).create_repo("Example-Org", "demo-tool", PUBLIC_LINE)
    assert created.html_url == "https://github.com/Example-Org/demo-tool"
    assert created.clone_url == "https://github.com/Example-Org/demo-tool.git"
    assert created.existed_empty is False
    post = http.calls[-1]
    assert post.method == "POST"
    assert post.headers["Content-Type"] == "application/json; charset=utf-8"
    assert post.json() == {
        "name": "demo-tool", "description": PUBLIC_LINE, "private": False, "has_issues": True,
        "has_projects": False, "has_wiki": False, "auto_init": False,
    }


def test_g5b_create_for_the_tokens_own_user():
    http = FakeHttp().add("GET", "https://api.github.com/users/example-user", response(200, {"type": "User"}))
    http.add("GET", "https://api.github.com/user", response(200, {"login": "Example-User"}))
    http.add("POST", CREATE_USER, response(201, {}))
    created = _client(http).create_repo("example-user", "demo-tool", PUBLIC_LINE)
    assert created.clone_url == "https://github.com/example-user/demo-tool.git"
    assert [c.url for c in http.calls][-1] == CREATE_USER


def test_g5b_other_users_account_exit_6():
    http = FakeHttp().add("GET", "https://api.github.com/users/someone-else", response(200, {"type": "User"}))
    http.add("GET", "https://api.github.com/user", response(200, {"login": "example-user"}))
    with pytest.raises(GitHubAuthError) as info:
        _client(http).create_repo("someone-else", "demo-tool", PUBLIC_LINE)
    assert info.value.exit_code == 6 and info.value.key == "cannot_create_for_other_user"
    assert not [c for c in http.calls if c.method == "POST"]


def test_g5_name_taken_by_empty_repo_is_reported_not_changed():
    http = _org_ok(FakeHttp()).add("POST", CREATE_ORG, response(422, {"message": "name already exists"}))
    http.add("GET", REPO_URL, response(200, {"html_url": "https://github.com/Example-Org/demo-tool"}))
    http.add("GET", COMMITS_URL, response(409))
    created = _client(http).create_repo("Example-Org", "demo-tool", PUBLIC_LINE)
    assert created.existed_empty is True
    assert [c.method for c in http.calls].count("POST") == 1


def test_g5_name_taken_by_non_empty_repo_exit_5():
    http = _org_ok(FakeHttp()).add("POST", CREATE_ORG, response(422, {}))
    http.add("GET", REPO_URL, response(200, {})).add("GET", COMMITS_URL, response(200, [{}]))
    with pytest.raises(Exception) as info:
        _client(http).create_repo("Example-Org", "demo-tool", PUBLIC_LINE)
    assert info.value.exit_code == 5
    assert info.value.message == "Repository Example-Org/demo-tool already exists and is not empty."


@pytest.mark.parametrize(("status", "code"), [(403, 6), (404, 6), (401, 6), (418, 8)])
def test_g5_refusals(status, code):
    http = _org_ok(FakeHttp()).add("POST", CREATE_ORG, response(status, {"message": "no"}))
    with pytest.raises(Exception) as info:
        _client(http).create_repo("Example-Org", "demo-tool", PUBLIC_LINE)
    assert info.value.exit_code == code


def test_g5_server_error_retried_once_then_exit_8():
    sleeps = []
    http = _org_ok(FakeHttp()).add("POST", CREATE_ORG, response(502), response(502))
    with pytest.raises(GitHubApiError):
        _client(http, sleeps).create_repo("Example-Org", "demo-tool", PUBLIC_LINE)
    assert sleeps == [2.0]
    assert [c.method for c in http.calls].count("POST") == 2


def test_g6_environment_created():
    http = FakeHttp().add("PUT", ENV_URL, response(200, {"name": "pypi"}))
    assert _client(http).ensure_environment("Example-Org", "demo-tool") is None
    assert http.calls[0].json() == {}


@pytest.mark.parametrize(
    ("answer", "reason"),
    [(response(422, {"message": "bad"}), "HTTP 422: bad"),
     (response(403, {"message": "denied"}), "GitHub refused environment creation on Example-Org (403): denied"),
     (TransportError("refused"), "Could not reach GitHub: refused.")],
)
def test_g6_any_error_is_a_reason_not_a_stop(answer, reason):
    http = FakeHttp().add("PUT", ENV_URL, answer)
    assert _client(http).ensure_environment("Example-Org", "demo-tool") == reason


@pytest.mark.parametrize(("status", "expected"), [(200, True), (404, False)])
def test_g6_environment_lookup(status, expected):
    http = FakeHttp().add("GET", ENV_URL, response(status, {}))
    assert _client(http).has_environment("Example-Org", "demo-tool") is expected


def test_create_calls_never_show_the_token():
    http = _org_ok(FakeHttp()).add("POST", CREATE_ORG, response(418, {"message": "teapot"}))
    with pytest.raises(GitHubApiError) as info:
        _client(http).create_repo("Example-Org", "demo-tool", PUBLIC_LINE)
    assert TOKEN not in str(info.value) and TOKEN not in (info.value.hint or "")
    assert TOKEN not in repr(_client(http))
