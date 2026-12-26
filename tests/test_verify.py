# © 2026 Strategos Pty Ltd. All rights reserved.
# Aut Viam Inveniam Aut Faciam
"""``kovac verify``: a published stub against its tagged commit.

The stub, its wheel and its sdist are made up and stay in memory; PyPI is the
fake HTTP client and GitHub is a bare repository in the test's own folder.
"""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import subprocess
import tarfile
import tempfile
import tomllib
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from fakes import FakeHttp, response
from test_new import FLAGS, _full_env, _full_http, run
from test_update import LATER, make_stub, registry, update, with_origin

from kovac.cli.main import main
from kovac.core.git import GitRunner
from kovac.core.http import HttpResponse, TransportError
from kovac.core.template import EARLIER_LINES, TemplateSource

REPO = "ShadowStrike-CTF/exampletool"
RELEASE = "https://pypi.org/pypi/exampletool/0.0.1/json"
FILES = "https://files.pythonhosted.org/packages/aa/bb/"
WHEEL, SDIST = "exampletool-0.0.1-py3-none-any.whl", "exampletool-0.0.1.tar.gz"
TOP, INFO = "exampletool-0.0.1", "exampletool-0.0.1.dist-info"
OURS = {"kind": "GitHub", "repository": REPO, "workflow": "publish.yml", "environment": "pypi"}
PROVED = ["pypi_name_check", "pypi_name_choice", "sdist_check", "github_repo", "push", "tag"]
SEEN_AT_PYPI = ["pypi_environment", "trusted_publisher"]
ALL_STEPS = [
    "pypi_name_check", "pypi_name_choice", "sdist_check", "github_repo", "pypi_environment", "push",
    "trusted_publisher", "tag",
]
NOW = "2026-12-03T01:07:03Z"
DIFFERS = (
    "kovac: error: exampletool 0.0.1 on PyPI is not what the tagged commit holds.\n"
    "  hint: Stop, and show these lines to whoever keeps your brand rules.\n"
)
NOTHING = "Nothing was cleared.\n"
NOT_READ = (
    "kovac: error: Could not read the release from PyPI: {}.\n"
    "  hint: Check your connection, then re-run.\n"
)
UNREADABLE = NOT_READ.format("the PyPI response could not be read")
#: What build 1.6.1 with hatchling 1.33.0 wrote for this stub, byte for byte, in both files.
REAL_BUILD = """\
Metadata-Version: 2.5
Name: exampletool
Version: 0.0.1
Summary: Reserved name — Example Tool. by Strategos.
Project-URL: Source, https://github.com/ShadowStrike-CTF/exampletool
Author-email: Strategos <r@strategos.au>
License: Proprietary
License-File: LICENSE
Classifier: Development Status :: 1 - Planning
Classifier: License :: Other/Proprietary License
Classifier: Operating System :: OS Independent
Classifier: Programming Language :: Python :: 3
Classifier: Programming Language :: Python :: 3.11
Classifier: Programming Language :: Python :: 3.12
Requires-Python: >=3.11
Description-Content-Type: text/markdown

# Example Tool

Reserved name — Example Tool. by Strategos.

GitHub: https://github.com/ShadowStrike-CTF/exampletool

---

© 2026 Strategos Pty Ltd. All rights reserved.
Aut Viam Inveniam Aut Faciam
""".encode()
#: Its header lines, one by one.
HEADER = REAL_BUILD.partition(b"\n\n")[0].decode().split("\n")
#: What each hatchling a stub may be built with writes differently: its metadata version, and
#: whether it names the licence file. Seen in real builds; an earlier template names no version.
BUILD_TOOLS = {
    "1.33.0, the version the template names": ("2.5", True),
    "1.27.0 to 1.31.0": ("2.4", True),
    "1.26.3": ("2.3", False),
    "1.22.2 to 1.25.0": ("2.3", True),
    "1.9.0 to 1.21.1": ("2.1", True),
    "1.5.0 to 1.8.1": ("2.1", False),
}
#: The build's metadata: the member's name in each archive, and the line a difference gives.
METADATA = {
    "sdist": (f"{TOP}/PKG-INFO", f"  {SDIST}: PKG-INFO differs from the tagged commit\n"),
    "wheel": (f"{INFO}/METADATA", f"  {WHEEL}: {INFO}/METADATA differs from the tagged commit\n"),
}
PYPROJECT = """\
[project]
name = "exampletool"
version = "0.0.1"
description = "A made-up sentence."
readme = "README.md"
license = {text = "Proprietary"}
requires-python = ">=3.11"
"""


def make_wheel(members: list[tuple[Any, bytes]]) -> bytes:
    """A zip of (name or ZipInfo, content), in order; a name may come twice. No clock time goes in."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as wheel:
        for name, data in members:
            info = name if isinstance(name, zipfile.ZipInfo) else zipfile.ZipInfo(name)
            wheel.writestr(info, data, zipfile.ZIP_DEFLATED)
    return buffer.getvalue()


def make_sdist(members: list[tuple[Any, bytes]]) -> bytes:
    """A .tar.gz of (name or TarInfo, content), in order; a name may come twice. No clock time goes in."""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as tar:
        for name, data in members:
            info = name if isinstance(name, tarfile.TarInfo) else tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return gzip.compress(buffer.getvalue(), mtime=0)


def committed(env, repo: Path, ref: str) -> dict[str, bytes]:
    """Every file at ``ref``, exactly as git stores it."""
    git = GitRunner(env)
    names = git.run(["ls-tree", "-r", "-z", "--name-only", ref], repo).stdout.split("\0")
    return {
        name: subprocess.run([git.executable, "cat-file", "blob", f"{ref}:{name}"], cwd=repo, env=git.env,
                             capture_output=True, check=True).stdout
        for name in names if name
    }


@dataclass
class Release:
    """A made-up release: the members of its two files, and what PyPI answers about them."""

    env: dict[str, str]
    stub: Path
    bare: Path
    commit: str
    sdist: list[tuple[Any, bytes]]
    wheel: list[tuple[Any, bytes]]
    publishers: dict[str, Any] = field(default_factory=lambda: {WHEEL: [OURS], SDIST: [OURS]})
    info: dict[str, Any] = field(default_factory=lambda: {
        "license": "Proprietary", "license_expression": None, "summary": "A made-up sentence. by Strategos.",
    })

    def bodies(self) -> dict[str, bytes]:
        return {WHEEL: make_wheel(self.wheel), SDIST: make_sdist(self.sdist)}

    def record(self) -> dict[str, Any]:
        """PyPI's release record for both files."""
        kinds = {WHEEL: "bdist_wheel", SDIST: "sdist"}
        return {"info": self.info, "urls": [
            {"filename": name, "url": FILES + name, "packagetype": kinds[name], "size": len(data),
             "digests": {"sha256": hashlib.sha256(data).hexdigest()},
             "upload_time_iso_8601": f"2026-12-03T00:0{number}:07.123456Z"}
            for number, (name, data) in enumerate(self.bodies().items(), start=1)
        ]}

    def http(self, record: Any = None) -> FakeHttp:
        http = FakeHttp().add("GET", RELEASE, response(200, self.record() if record is None else record))
        for name, data in self.bodies().items():
            http.add("GET", FILES + name, HttpResponse(200, {}, data))
            publishers = self.publishers[name]
            answer = publishers if isinstance(publishers, HttpResponse) else response(
                200, {"version": 1, "attestation_bundles": [{"publisher": p, "attestations": []} for p in publishers]})
            http.add("GET", provenance_url(name), answer)
        return http

    def replace(self, kind: str, name: str, data: bytes | None) -> None:
        """Change one member of the sdist or the wheel; None takes it out."""
        members = getattr(self, kind)
        position = [member for member, _ in members].index(name)
        members[position:position + 1] = [] if data is None else [(name, data)]


def provenance_url(name: str) -> str:
    return f"https://pypi.org/integrity/exampletool/0.0.1/{name}/provenance"


def metadata(files: dict[str, bytes]) -> bytes:
    """The metadata a real build of ``files`` writes, the same in the wheel and the sdist."""
    project = tomllib.loads(files["pyproject.toml"].decode("utf-8"))["project"]
    licence = project["license"]
    authors = project.get("authors", [])
    named = ", ".join(item["name"] for item in authors if "email" not in item)
    reached = ", ".join(f"{item['name']} <{item['email']}>" for item in authors if "email" in item)
    head = [
        "Metadata-Version: 2.5", f"Name: {project['name']}", f"Version: {project['version']}",
        f"Summary: {project['description']}",
        *(f"Project-URL: {label}, {url}" for label, url in project.get("urls", {}).items()),
        *([f"Author: {named}"] if named else []), *([f"Author-email: {reached}"] if reached else []),
        f"License: {licence['text']}" if isinstance(licence, dict) else f"License-Expression: {licence}",
        *(f"License-File: {name}" for name in ("LICENSE", "NOTICE") if name in files),
        *(f"Classifier: {item}" for item in sorted(project.get("classifiers", []))),
        f"Requires-Python: {project['requires-python']}",
        *(f"Requires-Dist: {item}" for item in project.get("dependencies", [])),
        "Description-Content-Type: text/markdown", "", "",
    ]
    return "\n".join(head).encode() + files["README.md"].replace(b"\r\n", b"\n")


def built(files: dict[str, bytes]) -> tuple[list[tuple[Any, bytes]], list[tuple[Any, bytes]]]:
    """The members a real build of ``files`` gives: the sdist's, then the wheel's."""
    sdist = [(f"{TOP}/{name}", data) for name, data in files.items() if name != "CLAUDE.md"]
    wheel = [(name.removeprefix("src/"), data) for name, data in files.items() if name.startswith("src/")]
    wheel += [(f"{INFO}/METADATA", metadata(files)), (f"{INFO}/WHEEL", b"made up"),
              (f"{INFO}/licenses/LICENSE", files["LICENSE"]), (f"{INFO}/RECORD", b"made up")]
    return [*sdist, (f"{TOP}/PKG-INFO", metadata(files))], wheel


def released(env, tmp_path: Path, extra: dict[str, bytes] | None = None, *, on_main: bool = True) -> Release:
    """A stub made by kovac, pushed with its tag, and the release built from the tag."""
    stub, git = make_stub(env), GitRunner(env)
    bare = with_origin(env, tmp_path, stub)
    if not on_main:
        git.run(["checkout", "-q", "-b", "side"], stub)
        extra = {"note.txt": b"made up\n"}
    for name, data in (extra or {}).items():
        (stub / name).parent.mkdir(exist_ok=True)
        (stub / name).write_bytes(data)
    if extra:
        git.add_paths(stub, extra)
        git.commit(stub, "test: made-up files")
    if on_main:
        git.push(stub, "main")
    git.run(["tag", "-f", "v0.0.1"], stub)
    git.push(stub, "refs/tags/v0.0.1")
    sdist, wheel = built(committed(env, stub, "v0.0.1"))
    return Release(env, stub, bare, git.head(stub), sdist, wheel)


@pytest.fixture(autouse=True)
def temp_folder(tmp_path, monkeypatch) -> Path:
    """The system's temporary folder, for this test only."""
    folder = tmp_path / "temp"
    folder.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(folder))
    return folder


@pytest.fixture
def release(env, tmp_path) -> Release:
    return released(env, tmp_path)


def set_pending(env, *keys: str) -> None:
    record = registry(env).get("exampletool")
    record.pending = list(keys)
    registry(env).upsert(record)


def entry(env) -> dict[str, Any]:
    return json.loads(registry(env).path.read_text(encoding="utf-8"))["tools"][0]


def verify(release: Release, http: FakeHttp | None = None, env=None, slug="exampletool", **extras):
    out, err = io.StringIO(), io.StringIO()
    extras.setdefault("remote_url", lambda org, repo: str(release.bare))
    code = main(["verify", slug], env=env or release.env, http=http or release.http(), out=out, err=err,
                clock=lambda: LATER, **extras)
    assert list(Path(tempfile.gettempdir()).iterdir()) == []  # nothing is left behind, whatever happened
    return code, out.getvalue(), err.getvalue()


def matched(release: Release, **options) -> str:
    code, out, err = verify(release, **options)
    assert (code, err) == (0, "")
    return out


def refused(release: Release, code: int, http: FakeHttp | None = None, **options) -> str:
    """Run it, expect ``code``, and prove that the registry is the same byte for byte."""
    path = registry(release.env).path
    before = path.read_bytes()
    got, out, err = verify(release, http, **options)
    assert (got, out) == (code, ""), err
    assert path.read_bytes() == before
    return err


# --- a match ------------------------------------------------------------------------------

def test_a_match_clears_every_step_and_shows_the_register_block(release):
    set_pending(release.env, *ALL_STEPS)
    out = matched(release)
    shas = {name: hashlib.sha256(data).hexdigest() for name, data in release.bodies().items()}
    assert out == (
        "kovac — exampletool 0.0.1 on PyPI matches the tagged commit.\n"
        f"  Compared: 2 files from PyPI with v0.0.1 ({release.commit[:7]}) in github.com/{REPO}\n"
        f"  Published by: publish.yml in {REPO}, environment pypi (PyPI's record)\n"
        "  Checked by kovac: check the name on PyPI, choose a name PyPI does not show as taken, check the sdist, "
        "create the GitHub repository, create the pypi environment, push to GitHub, "
        "add the trusted publisher on PyPI, push the tag\n"
        "  Still to do: nothing\n"
        "\n"
        "For your brand register:\n"
        "  Name: Example Tool\n"
        "  Slug: exampletool\n"
        "  Secured: 0.0.1, 2026-12-03 00:02:07 UTC\n"
        "  Session: (your approval reference)\n"
        "  Licence: Proprietary\n"
        "  Copyright: Copyright (c) 2026 Strategos Pty Ltd. All rights reserved.\n"
        "  Notes: tier 2, origin c; A made-up sentence. by Strategos.; "
        f"https://github.com/{REPO}, commit {release.commit}, tag v0.0.1; wheel sha256 {shas[WHEEL]}; "
        f"sdist sha256 {shas[SDIST]}; publisher publish.yml, environment pypi; trade mark search: (state it)\n"
    )


def test_a_match_changes_only_the_steps_in_the_registry(release):
    before = entry(release.env)
    matched(release)
    after = entry(release.env)
    assert {key for key in after if after[key] != before.get(key)} == {"pending", "updated_at", "checked_by_kovac"}
    assert after["pending"] == []
    assert after["checked_by_kovac"] == [{"step": step, "on": NOW} for step in before["pending"]]
    assert after["updated_at"] == NOW
    assert json.loads(registry(release.env).path.read_text(encoding="utf-8"))["schema_version"] == 3


@pytest.mark.parametrize("step", ALL_STEPS)
@pytest.mark.parametrize("recorded", [True, False], ids=["our publisher", "no publisher record"])
def test_each_step_is_cleared_or_kept(release, step, recorded):
    if not recorded:
        release.publishers = {WHEEL: response(404), SDIST: response(404)}
    set_pending(release.env, step)
    out = matched(release)
    after = entry(release.env)
    if step in PROVED or recorded:
        assert after["pending"] == [] and after["checked_by_kovac"] == [{"step": step, "on": NOW}]
    else:
        assert after["pending"] == [step] and "checked_by_kovac" not in after
        assert "Checked by kovac:" not in out


def test_a_step_kovac_does_not_know_stays(release):
    set_pending(release.env, "push", "a_made_up_step")
    assert "  Still to do: a made up step\n" in matched(release)
    assert entry(release.env)["pending"] == ["a_made_up_step"]


def test_a_second_run_has_nothing_to_write(release):
    matched(release)
    before = registry(release.env).path.read_bytes()
    out = matched(release)
    assert "Checked by kovac:" not in out and "  Still to do: nothing\n" in out
    assert registry(release.env).path.read_bytes() == before


def test_steps_confirmed_by_hand_stay_as_they_were(release):
    record = registry(release.env).get("exampletool")
    record.confirmed_by_hand = [{"step": "push", "on": "2026-12-02T00:00:00Z"}]
    record.pending = ["tag"]
    registry(release.env).upsert(record)
    matched(release)
    assert entry(release.env)["confirmed_by_hand"] == [{"step": "push", "on": "2026-12-02T00:00:00Z"}]
    assert [item["step"] for item in entry(release.env)["checked_by_kovac"]] == ["tag"]


def test_it_reads_pypi_and_nothing_else(release):
    http = release.http()
    matched(release, http=http)
    assert [(call.method, call.url) for call in http.calls] == [
        ("GET", RELEASE), ("GET", FILES + WHEEL), ("GET", FILES + SDIST),
        ("GET", provenance_url(WHEEL)), ("GET", provenance_url(SDIST)),
    ]
    for call in http.calls:
        assert set(call.headers) == {"Accept", "User-Agent"}
        assert call.max_bytes is not None  # never an answer of any length
    assert [call.follow_redirects for call in http.calls if call.url.startswith(FILES)] == [False, False]
    assert http.calls[-1].headers["Accept"] == "application/vnd.pypi.integrity.v1+json"


# --- reading the tagged files exactly as git stores them --------------------------------------

def test_a_commit_that_holds_internal_instructions_still_matches(env, tmp_path):
    """The build leaves that file out on purpose, so PyPI not having it is right."""
    matched(released(env, tmp_path, {"CLAUDE.md": b"made up\n"}))


@pytest.mark.parametrize("setting", ["autocrlf", "attributes file"])
def test_a_persons_own_git_settings_change_nothing(release, tmp_path, setting):
    config = Path(release.env["GIT_CONFIG_GLOBAL"])
    if setting == "autocrlf":
        added = "[core]\n\tautocrlf = true\n\teol = crlf\n"
    else:
        attributes = tmp_path / "own_attributes"
        attributes.write_text("* text eol=crlf\nREADME.md export-ignore\n", encoding="utf-8", newline="\n")
        added = f"[core]\n\tattributesFile = {attributes.as_posix()}\n"
    config.write_text(config.read_text(encoding="utf-8") + added, encoding="utf-8", newline="\n")
    matched(release)


def test_git_set_to_open_only_a_named_bare_repository_still_works(release):
    config = Path(release.env["GIT_CONFIG_GLOBAL"])
    config.write_text(config.read_text(encoding="utf-8") + "[safe]\n\tbareRepository = explicit\n",
                      encoding="utf-8", newline="\n")
    matched(release)


@pytest.mark.parametrize("line", ["README.md export-ignore", "* text eol=crlf", "LICENSE export-subst"])
def test_the_stubs_own_attributes_do_not_change_what_is_compared(env, tmp_path, line):
    matched(released(env, tmp_path, {".gitattributes": line.encode() + b"\n"}))


def test_a_file_marked_export_ignore_and_missing_from_pypi_is_refused(env, tmp_path):
    release = released(env, tmp_path, {".gitattributes": b"README.md export-ignore\n"})
    release.replace("sdist", f"{TOP}/README.md", None)
    err = refused(release, 16)
    assert err == DIFFERS + f"  {SDIST}: README.md differs from the tagged commit\n" + NOTHING


def test_a_file_name_that_is_not_plain_english_matches(env, tmp_path):
    matched(released(env, tmp_path, {"poznámka s mezerou.txt": "ž\r\n".encode()}))


# --- a difference clears nothing ----------------------------------------------------------------

@pytest.mark.parametrize(("kind", "file", "member", "shown"), [
    ("sdist", SDIST, f"{TOP}/LICENSE", "LICENSE"),
    ("sdist", SDIST, f"{TOP}/src/exampletool/__init__.py", "src/exampletool/__init__.py"),
    ("wheel", WHEEL, "exampletool/__init__.py", "exampletool/__init__.py"),
    ("wheel", WHEEL, f"{INFO}/licenses/LICENSE", f"{INFO}/licenses/LICENSE"),
])
def test_a_changed_file_is_refused(release, kind, file, member, shown):
    release.replace(kind, member, b"changed\n")
    assert refused(release, 16) == DIFFERS + f"  {file}: {shown} differs from the tagged commit\n" + NOTHING


@pytest.mark.parametrize(("kind", "file", "member", "shown"), [
    ("sdist", SDIST, f"{TOP}/README.md", "README.md"),
    ("sdist", SDIST, f"{TOP}/.github/workflows/publish.yml", ".github/workflows/publish.yml"),
    ("wheel", WHEEL, "exampletool/__init__.py", "exampletool/__init__.py"),
    ("wheel", WHEEL, f"{INFO}/licenses/LICENSE", "LICENSE"),
])
def test_a_missing_file_is_refused(release, kind, file, member, shown):
    release.replace(kind, member, None)
    assert refused(release, 16) == DIFFERS + f"  {file}: {shown} differs from the tagged commit\n" + NOTHING


@pytest.mark.parametrize(("kind", "file", "member", "shown"), [
    ("sdist", SDIST, f"{TOP}/extra.py", "extra.py"),
    ("sdist", SDIST, f"{TOP}/src/PKG-INFO", "src/PKG-INFO"),
    ("sdist", SDIST, f"{TOP}/./LICENSE", "./LICENSE"),
    ("sdist", SDIST, "elsewhere/LICENSE", "elsewhere/LICENSE"),
    ("sdist", SDIST, "PKG-INFO", "PKG-INFO"),
    ("wheel", WHEEL, "extra.pth", "extra.pth"),
    ("wheel", WHEEL, f"{INFO}/entry_points.txt", f"{INFO}/entry_points.txt"),
    ("wheel", WHEEL, "othertool-0.0.1.dist-info/METADATA", "othertool-0.0.1.dist-info/METADATA"),
    ("wheel", WHEEL, "exampletool-0.0.1.data/scripts/run", "exampletool-0.0.1.data/scripts/run"),
])
def test_an_extra_file_is_refused(release, kind, file, member, shown):
    getattr(release, kind).append((member, b"made up\n"))
    assert refused(release, 16) == DIFFERS + f"  {file}: {shown} is not in the tagged commit\n" + NOTHING


@pytest.mark.parametrize(("kind", "file", "member", "shown"), [
    ("sdist", SDIST, f"{TOP}/CLAUDE.md", "CLAUDE.md"),
    ("sdist", SDIST, f"{TOP}/src/TEMPLATE_GUIDE.md", "src/TEMPLATE_GUIDE.md"),
    ("wheel", WHEEL, "exampletool/CLAUDE.local.md", "exampletool/CLAUDE.local.md"),
])
def test_a_forbidden_file_is_refused_even_when_the_commit_holds_it(env, tmp_path, kind, file, member, shown):
    release = released(env, tmp_path, {"CLAUDE.md": b"made up\n"})
    getattr(release, kind).append((member, b"made up\n"))
    assert refused(release, 16) == DIFFERS + f"  {file}: {shown} must never be published\n" + NOTHING


def test_every_difference_is_listed(release):
    release.replace("wheel", "exampletool/__init__.py", b"changed\n")
    release.replace("sdist", f"{TOP}/README.md", None)
    release.sdist.append((f"{TOP}/extra.py", b""))
    assert refused(release, 16) == (
        DIFFERS
        + f"  {WHEEL}: exampletool/__init__.py differs from the tagged commit\n"
        + f"  {SDIST}: extra.py is not in the tagged commit\n"
        + f"  {SDIST}: README.md differs from the tagged commit\n"
        + NOTHING
    )


# --- the build's own metadata ---


def written_by(version: str, licence_named: bool) -> bytes:
    """The metadata of a real build by another version of the build tool."""
    data = REAL_BUILD.replace(b"Metadata-Version: 2.5\n", f"Metadata-Version: {version}\n".encode())
    return data if licence_named else data.replace(b"License-File: LICENSE\n", b"")


@pytest.mark.parametrize(("version", "licence_named"), BUILD_TOOLS.values(), ids=BUILD_TOOLS)
def test_what_a_real_build_writes_matches(release, version, licence_named):
    for kind, (member, _) in METADATA.items():
        release.replace(kind, member, written_by(version, licence_named))
    matched(release)


def test_these_are_all_the_build_tools_a_stub_may_name():
    """Another one here needs its real build looked at first, and ``BUILD_TOOLS`` brought up to date."""
    template = TemplateSource.bundled().members["pyproject.toml"].decode("utf-8")
    now = [line for line in template.split("\n") if line.startswith(("requires = ", "build-backend = "))]
    then = [then for lines in EARLIER_LINES.values() for name, _, then in lines if name == "pyproject.toml"]
    assert now == ['requires = ["hatchling==1.33.0"]', 'build-backend = "hatchling.build"']
    assert then == ['requires = ["hatchling"]']


def edited(release: Release, kind: str, old: bytes, new: bytes) -> str:
    """Change the metadata of one file, and give the refusal."""
    member, _ = METADATA[kind]
    data = dict(release.__dict__[kind])[member]
    assert data.count(old) == 1
    release.replace(kind, member, data.replace(old, new))
    return refused(release, 16)


@pytest.mark.parametrize("kind", ["sdist", "wheel"])
@pytest.mark.parametrize(("old", "new"), [
    (b"Name: exampletool\n", b"Name: othertool\n"),
    (b"Version: 0.0.1\n", b"Version: 0.0.2\n"),
    (b"Summary: Reserved", b"Summary: Not reserved"),
    (b"License: Proprietary\n", b"License: Free for all\n"),
    (b"License: Proprietary\n", b"License-Expression: Proprietary\n"),
    (b"Requires-Python: >=3.11\n", b"Requires-Python: >=2.7\n"),
    (b"Project-URL: Source, https://github.com/ShadowStrike-CTF/", b"Project-URL: Source, https://example.com/"),
    (b"Project-URL: Source,", b"Project-URL: Homepage,"),
    (b"Author-email: Strategos <r@", b"Author-email: Somebody Else <r@"),
    (b"<r@strategos.au>", b"<r@example.com>"),
    (b"Author-email: ", b"Author: "),
    (b":: 1 - Planning", b":: 5 - Production/Stable"),
    (b"Content-Type: text/markdown", b"Content-Type: text/plain"),
    (b"Content-Type: text/markdown", b"Content-Type: text/markdown; charset=UTF-8"),
    (b"License-File: LICENSE", b"License-File: LICENSE.txt"),
    (b"Metadata-Version: 2.5", b"Metadata-Version: 2.5 made up"),
    (b"Metadata-Version: 2.5", b"Metadata-Version: 2." + b"5" * 5000),
    (b"Name: exampletool\n", b"name: exampletool\n"),
    (b"Name: exampletool\n", b"Name: exampletool \n"),
    (b"Name: exampletool\n", b"Name: exampletool\r\n"),
], ids=["name", "version", "summary", "licence", "licence field", "python", "link", "link name", "author",
        "author email", "author field", "classifier", "text type", "text type detail", "licence file",
        "words after the metadata version", "endless metadata version", "small letters", "space at the end",
        "windows line end"])
def test_a_changed_field_is_refused(release, kind, old, new):
    assert edited(release, kind, old, new) == DIFFERS + METADATA[kind][1] + NOTHING


@pytest.mark.parametrize("kind", ["sdist", "wheel"])
@pytest.mark.parametrize("line", HEADER)
@pytest.mark.parametrize("times", [0, 2], ids=["left out", "given twice"])
def test_a_field_must_be_there_once(release, kind, line, times):
    line = f"{line}\n".encode()
    assert edited(release, kind, line, line * times) == DIFFERS + METADATA[kind][1] + NOTHING


@pytest.mark.parametrize("kind", ["sdist", "wheel"])
@pytest.mark.parametrize("added", [
    b"Requires-Dist: othertool\n",
    b"requires-dist: othertool\n",
    b"Classifier: made up\rRequires-Dist: othertool\n",
    b"Provides-Extra: more\n",
    b"License-Expression: Proprietary\n",
    b"Description: made up\n",
    b"a line with no field name\n",
    b"Project-URL: Other, https://example.com\n",
    b"Author: Somebody Else\n",
    b"Author-email: Somebody Else <r@example.com>\n",
    b"Classifier: Framework :: IPython\n",
    b"License-File: NOTICE\n",
    b"Description-Content-Type: text/plain\n",
    b"Metadata-Version: 2.1\n",
], ids=["dependency", "small letters", "after a carriage return", "extra", "second licence", "second text", "no name",
        "link", "author", "author email", "classifier", "licence file", "text type", "metadata version"])
def test_an_added_field_is_refused(release, kind, added):
    line = b"Description-Content-Type:"
    assert edited(release, kind, line, added + line) == DIFFERS + METADATA[kind][1] + NOTHING


@pytest.mark.parametrize("kind", ["sdist", "wheel"])
@pytest.mark.parametrize("line", [
    "Maintainer: Somebody Else", "Maintainer-email: r@example.com", "Keywords: made,up",
    "Home-page: https://example.com", "Download-URL: https://example.com", "Requires-External: made up", "Platform: made up",
    "Supported-Platform: made up", "Dynamic: Version", "Requires: othertool", "Provides: othertool",
    "Obsoletes: othertool", "Provides-Dist: othertool", "Obsoletes-Dist: othertool", "Import-Name: othertool",
    "Import-Namespace: othertool", "X-Made-Up: made up", "Made-Up:", " ", "        more of the line above",
    "From somebody: made up",
])
@pytest.mark.parametrize("first", [True, False], ids=["first line", "last line"])
def test_a_header_line_the_commit_does_not_account_for_is_refused(release, kind, line, first):
    if first:
        old, new = b"Metadata-Version: 2.5\n", f"{line}\nMetadata-Version: 2.5\n".encode()
    else:
        old, new = b"text/markdown\n", f"text/markdown\n{line}\n".encode()
    assert edited(release, kind, old, new) == DIFFERS + METADATA[kind][1] + NOTHING


@pytest.mark.parametrize("kind", ["sdist", "wheel"])
@pytest.mark.parametrize("version", ["2.1", "2.3"])
def test_metadata_from_before_the_licence_file_field_may_still_not_name_another(release, kind, version):
    line = b"License: Proprietary\n"
    release.replace(kind, METADATA[kind][0], written_by(version, False).replace(line, line + b"License-File: NOTICE\n"))
    assert refused(release, 16) == DIFFERS + METADATA[kind][1] + NOTHING


@pytest.mark.parametrize("kind", ["sdist", "wheel"])
@pytest.mark.parametrize(("old", "new"), [
    (b"\n\n# Example Tool\n", b"\n\n# Other Tool\n"),
    (b"Aut Faciam\n", b"Aut Faciam\nmade up\n"),
    (b"Aut Faciam\n", b"Aut Faciam"),
], ids=["changed", "added", "last line break"])
def test_another_public_text_than_the_readme_is_refused(release, kind, old, new):
    assert edited(release, kind, old, new) == DIFFERS + METADATA[kind][1] + NOTHING


@pytest.mark.parametrize("kind", ["sdist", "wheel"])
@pytest.mark.parametrize("data", [None, b"", b"\xff\xfe made up", b"\n\n"], ids=["missing", "empty", "not text", "blank"])
def test_metadata_that_is_not_there_or_cannot_be_read_is_refused(release, kind, data):
    release.replace(kind, METADATA[kind][0], data)
    assert refused(release, 16) == DIFFERS + METADATA[kind][1] + NOTHING


@pytest.mark.parametrize("kind", ["sdist", "wheel"])
def test_metadata_given_twice_is_refused_even_when_both_are_right(release, kind):
    member, line = METADATA[kind]
    members = getattr(release, kind)
    members.append((member, dict(members)[member]))
    with pytest.warns(UserWarning, match="Duplicate name") if kind == "wheel" else _no_warning():
        assert refused(release, 16) == DIFFERS + line + NOTHING


def test_a_link_in_the_place_of_the_metadata_is_refused(release):
    link = tarfile.TarInfo(METADATA["sdist"][0])
    link.type, link.linkname = tarfile.SYMTYPE, "README.md"
    release.replace("sdist", METADATA["sdist"][0], None)
    release.sdist.append((link, b""))
    assert refused(release, 16) == DIFFERS + METADATA["sdist"][1] + NOTHING


@pytest.mark.parametrize(("old", "new"), [
    ('{text = "Proprietary"}', '"LicenseRef-Proprietary"'),
    ('version = "0.0.1"', 'version = "0.0.1"\ndependencies = ["othertool"]'),
    ('version = "0.0.1"', 'version = "0.0.1"\nauthors = [{name = "Example Person"}, {name = "Other Person"}]'),
    ('version = "0.0.1"', 'version = "0.0.1"\nauthors = [{name = "Example Person", email = "a@example.com"}, '
                          '{name = "Other Person"}]'),
    ('requires-python = ">=3.11"\n', 'requires-python = ">=3.11"\n[project.urls]\nOne = "https://example.com/1"\n'
                                     'Two = "https://example.com/2"\n'),
], ids=["licence expression", "dependency", "two authors", "authors with and without email", "two links"])
def test_what_the_commit_itself_says_still_matches(env, tmp_path, old, new):
    matched(released(env, tmp_path, {"pyproject.toml": PYPROJECT.replace(old, new).encode()}))


def test_a_second_licence_file_in_the_commit_still_matches(env, tmp_path):
    matched(released(env, tmp_path, {"NOTICE": b"made up\n"}))


def test_a_folder_with_the_name_of_a_licence_file_still_matches(env, tmp_path):
    """The build tool takes licence files from the top folder only."""
    matched(released(env, tmp_path, {"NOTICE.d/one.txt": b"made up\n"}))


def test_a_readme_with_windows_line_ends_still_matches(env, tmp_path):
    matched(released(env, tmp_path, {"README.md": b"# Example Tool\r\n\r\nmade up\r\n"}))


@pytest.mark.parametrize("data", [
    b"not a table", b"\xff", b"", b'project = "made up"\n', b"[project]\ndescription = 1\n", b"a = " + b"[" * 100_000,
], ids=["not toml", "not text", "empty", "no table", "wrong kind", "too deep"])
def test_a_commit_whose_project_file_cannot_be_read_never_matches(release, data):
    git = GitRunner(release.env)
    (release.stub / "pyproject.toml").write_bytes(data)
    git.add_paths(release.stub, ["pyproject.toml"])
    git.commit(release.stub, "test: a made-up project file")
    git.push(release.stub, "main")
    git.run(["tag", "-f", "v0.0.1"], release.stub)
    git.run(["push", "-q", "-f", "origin", "refs/tags/v0.0.1"], release.stub)
    release.replace("sdist", f"{TOP}/pyproject.toml", data)
    assert refused(release, 16) == DIFFERS + METADATA["wheel"][1] + METADATA["sdist"][1] + NOTHING


@pytest.mark.parametrize("kind", ["sdist", "wheel"])
def test_a_second_member_of_the_same_name_is_compared_too(release, kind):
    """An installer keeps the last one, so a good first copy proves nothing."""
    name = f"{TOP}/LICENSE" if kind == "sdist" else "exampletool/__init__.py"
    with pytest.warns(UserWarning, match="Duplicate name") if kind == "wheel" else _no_warning():
        getattr(release, kind).append((name, b"changed\n"))
        assert "differs from the tagged commit" in refused(release, 16)


class _no_warning:
    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False


def test_a_link_in_the_place_of_a_file_is_refused(release):
    link = tarfile.TarInfo(f"{TOP}/LICENSE")
    link.type, link.linkname = tarfile.SYMTYPE, "/etc/hostname"
    release.replace("sdist", f"{TOP}/LICENSE", None)
    release.sdist.append((link, b""))
    assert f"  {SDIST}: LICENSE differs from the tagged commit\n" in refused(release, 16)


def test_an_extra_link_is_refused(release):
    link = zipfile.ZipInfo("exampletool/link")
    link.create_system, link.external_attr = 3, 0o120777 << 16
    release.wheel.append((link, b"/etc/hostname"))
    assert f"  {WHEEL}: exampletool/link is not in the tagged commit\n" in refused(release, 16)


def test_a_folder_entry_is_not_a_file(release):
    folder = tarfile.TarInfo(TOP)
    folder.type = tarfile.DIRTYPE
    release.sdist.insert(0, (folder, b""))
    release.wheel.insert(0, ("exampletool/", b""))
    matched(release)


def test_a_name_that_holds_screen_codes_is_shown_plainly(release):
    release.wheel.append(("bad\x1b[31m\nname", b""))
    err = refused(release, 16)
    assert "\x1b" not in err
    assert f"  {WHEEL}: bad[31m name is not in the tagged commit\n" in err


# --- what PyPI lists ----------------------------------------------------------------------------

@pytest.mark.parametrize(("keep", "count"), [([0], 1), ([1], 1), ([], 0), ([0, 0], 2), ([0, 1, 1], 3)])
def test_anything_but_one_wheel_and_one_sdist_is_refused_before_a_download(release, keep, count):
    record = release.record()
    record["urls"] = [record["urls"][n] for n in keep]
    http = release.http(record)
    assert refused(release, 16, http) == (
        DIFFERS + f"  PyPI holds {count} file(s) for this version; a stub has one wheel and one sdist\n" + NOTHING
    )
    assert [call.url for call in http.calls] == [RELEASE]


def test_a_wrong_sha256_is_refused(release):
    record = release.record()
    record["urls"][1]["digests"]["sha256"] = "0" * 64
    assert refused(release, 16, release.http(record)) == (
        DIFFERS + f"  {SDIST}: its SHA-256 is not the one PyPI lists\n" + NOTHING
    )


def test_a_file_longer_than_pypi_lists_is_refused(release):
    http = release.http()
    http.add("GET", FILES + WHEEL, HttpResponse(200, {}, release.bodies()[WHEEL] + b"more"))
    assert f"  {WHEEL}: its SHA-256 is not the one PyPI lists\n" in refused(release, 16, http)


@pytest.mark.parametrize("url", [
    "http://files.pythonhosted.org/packages/" + WHEEL,
    "https://files.example.invalid/packages/" + WHEEL,
    "https://files.pythonhosted.org.example.invalid/" + WHEEL,
    "https://someone@files.pythonhosted.org/" + WHEEL,
    "https://files.pythonhosted.org:8443/" + WHEEL,
    "file:///etc/hostname",
    "https://[broken/" + WHEEL,
    "https://files.pythonhosted.org/pack ages/ž\n" + WHEEL,
])
def test_another_host_is_never_asked(release, url):
    record = release.record()
    record["urls"][0]["url"] = url
    http = release.http(record)
    assert refused(release, 16, http) == DIFFERS + f"  {WHEEL}: not a file kovac will download\n" + NOTHING
    assert [call.url for call in http.calls] == [RELEASE]


def test_a_file_too_large_for_a_stub_is_never_downloaded(release):
    record = release.record()
    record["urls"][0]["size"] = 5_000_001
    http = release.http(record)
    assert refused(release, 16, http) == DIFFERS + f"  {WHEEL}: not a file kovac will download\n" + NOTHING
    assert [call.url for call in http.calls] == [RELEASE]


@pytest.mark.parametrize("kind", ["sdist", "wheel"])
def test_a_small_file_that_unpacks_to_a_huge_one_is_refused(release, kind):
    getattr(release, kind).append(("filler", b"\0" * 5_000_001))
    name = SDIST if kind == "sdist" else WHEEL
    assert len(release.bodies()[name]) < 100_000
    assert refused(release, 16) == DIFFERS + f"  {name}: not a file kovac will download\n" + NOTHING


def test_a_member_that_only_claims_a_huge_size_is_refused(release):
    """A sparse entry holds one byte and reads back as as many zeros as it likes."""
    sparse = tarfile.TarInfo("filler")
    sparse.pax_headers = {"GNU.sparse.map": "0,1", "GNU.sparse.size": "50000000"}
    release.sdist.append((sparse, b"x"))
    assert refused(release, 16) == DIFFERS + f"  {SDIST}: not a file kovac will download\n" + NOTHING


@pytest.mark.parametrize("name", [SDIST, WHEEL])
@pytest.mark.parametrize("body", [b"not an archive", gzip.compress(b"not a tar file" * 100), b""],
                         ids=["not an archive", "not a tar", "empty"])
def test_a_file_that_cannot_be_opened_is_refused(release, monkeypatch, name, body):
    bodies = {**release.bodies(), name: body}
    monkeypatch.setattr(release, "bodies", lambda: bodies, raising=False)
    assert refused(release, 16) == DIFFERS + f"  {name}: not a file kovac will download\n" + NOTHING


def test_not_published_yet(release):
    http = release.http().add("GET", RELEASE, response(404))
    assert refused(release, 12, http) == (
        "kovac: error: exampletool 0.0.1 is not on PyPI, so there is nothing to compare yet.\n"
        "  hint: A new release can take a few minutes to show.\n"
    )


@pytest.mark.parametrize(("answer", "reason"), [
    (response(500), "HTTP 500"),
    (response(403), "HTTP 403"),
    (response(302), "HTTP 302"),
    (TransportError("timed out"), "timed out"),
])
@pytest.mark.parametrize("url", [RELEASE, FILES + SDIST, provenance_url(SDIST)], ids=["record", "file", "publisher"])
def test_pypi_cannot_be_read(release, url, answer, reason):
    assert refused(release, 7, release.http().add("GET", url, answer)) == NOT_READ.format(reason)


def test_a_missing_download_is_a_network_error_not_a_difference(release):
    http = release.http().add("GET", FILES + SDIST, response(404))
    assert refused(release, 7, http) == NOT_READ.format("HTTP 404")


def test_a_download_cut_short_is_a_network_error_not_a_difference(release):
    http = release.http().add("GET", FILES + WHEEL, HttpResponse(200, {}, release.bodies()[WHEEL][:-1]))
    assert refused(release, 7, http) == UNREADABLE


@pytest.mark.parametrize("body", [b"<html>", b"\xff\xfe", b"[]", b'"text"', b"{}", b'{"info": {}, "urls": {}}',
                                  b'{"info": [], "urls": []}', b'{"info": {}, "urls": [1]}', b"[" * 100_000],
                         ids=["not json", "not text", "a list", "a text", "empty", "urls no list", "info no table",
                              "a number for a file", "too deep"])
def test_a_release_record_that_cannot_be_read(release, body):
    http = release.http().add("GET", RELEASE, HttpResponse(200, {}, body))
    assert refused(release, 7, http) == UNREADABLE


@pytest.mark.parametrize(("key", "value"), [
    ("filename", None), ("filename", ""), ("url", 5), ("packagetype", None), ("size", "12"), ("size", True),
    ("size", -1), ("digests", None), ("digests", {"md5": "x"}), ("digests", {"sha256": None}),
    ("upload_time_iso_8601", None), ("upload_time_iso_8601", "yesterday"), ("upload_time_iso_8601", "2026-12-03T00:00:00"),
])
def test_a_file_entry_that_cannot_be_read(release, key, value):
    record = release.record()
    record["urls"][0][key] = value
    assert refused(release, 7, release.http(record)) == UNREADABLE


# --- the tag and the repository -------------------------------------------------------------------

def test_no_tag_on_github(release):
    GitRunner(release.env).run(["update-ref", "-d", "refs/tags/v0.0.1"], release.bare)
    assert refused(release, 16) == f"kovac: error: github.com/{REPO} has no tag v0.0.1. Nothing was cleared.\n"


def test_a_tag_that_is_not_on_main(env, tmp_path):
    release = released(env, tmp_path, on_main=False)
    assert refused(release, 16) == DIFFERS + "  v0.0.1 is not on main\n" + NOTHING


def test_a_repository_with_no_main(release):
    git = GitRunner(release.env)
    git.run(["update-ref", "refs/heads/other", "refs/heads/main"], release.bare)
    git.run(["update-ref", "-d", "refs/heads/main"], release.bare)
    assert refused(release, 16) == DIFFERS + "  v0.0.1 is not on main\n" + NOTHING


def test_a_repository_that_is_not_there(release, tmp_path):
    err = refused(release, 9, remote_url=lambda org, repo: str(tmp_path / "gone.git"))
    assert err.startswith("kovac: error: git clone failed: ")
    assert "  hint: Check your network and access to the repository, then re-run.\n" in err


def test_a_copy_that_git_cannot_read(release):
    git = GitRunner(release.env)
    blob = git.run(["rev-parse", "v0.0.1:README.md"], release.bare).stdout.strip()
    lost = release.bare / "objects" / blob[:2] / blob[2:]
    lost.chmod(0o644)
    lost.unlink()
    assert refused(release, 9) == "kovac: error: git could not read the tagged commit.\n"


def test_the_github_address_comes_from_the_registry(release):
    asked = []
    matched(release, remote_url=lambda org, repo: asked.append((org, repo)) or str(release.bare))
    assert asked == [("ShadowStrike-CTF", "exampletool")]


def test_the_persons_own_folder_is_not_needed(release):
    record = registry(release.env).get("exampletool")
    record.local_path = None
    registry(release.env).upsert(record)
    (release.stub / "LICENSE").write_text("changed here only\n", encoding="utf-8")
    matched(release)
    assert (release.stub / "LICENSE").read_text(encoding="utf-8") == "changed here only\n"


def test_a_name_that_is_not_registered(release):
    http = release.http()
    err = refused(release, 12, http, slug="othertool")
    assert err.startswith("kovac: error: \"othertool\" is not in kovac's registry.\n")
    assert http.calls == []


# --- who published it, from PyPI's record ------------------------------------------------------------

NOT_CHECKED = "  Published by: not checked: PyPI has no matching record of who published it\n"


@pytest.mark.parametrize("publishers", [
    {WHEEL: response(404), SDIST: response(404)},
    {WHEEL: [OURS], SDIST: response(404)},
    {WHEEL: response(404), SDIST: [OURS]},
    {WHEEL: [OURS], SDIST: []},
], ids=["no record", "none for the sdist", "none for the wheel", "a record that names nobody"])
def test_no_publisher_record_is_not_checked_and_both_steps_stay(release, publishers):
    release.publishers = publishers
    set_pending(release.env, *ALL_STEPS)
    out = matched(release)
    assert NOT_CHECKED in out
    assert "  Still to do: create the pypi environment, add the trusted publisher on PyPI\n" in out
    assert "; publisher not checked; trade mark search: (state it)\n" in out
    assert entry(release.env)["pending"] == SEEN_AT_PYPI
    assert [item["step"] for item in entry(release.env)["checked_by_kovac"]] == PROVED


def test_github_names_match_in_any_letter_case(release):
    release.publishers[WHEEL] = [{**OURS, "repository": REPO.lower()}]
    assert "environment pypi (PyPI's record)" in matched(release)


@pytest.mark.parametrize(("publisher", "words"), [
    ({**OURS, "repository": "othertool/othertool"}, "publish.yml in othertool/othertool, environment pypi"),
    ({**OURS, "workflow": "other.yml"}, f"other.yml in {REPO}, environment pypi"),
    ({**OURS, "environment": None}, f"publish.yml in {REPO}"),
    ({key: value for key, value in OURS.items() if key != "environment"}, f"publish.yml in {REPO}"),
    ({**OURS, "environment": "other"}, f"publish.yml in {REPO}, environment other"),
    ({**OURS, "kind": "GitLab"}, "GitLab"),
    ({"kind": "Google", "email": "made-up@example.invalid"}, "Google"),
    ({"kind": "Bad\x1b[2J\nname"}, "Bad[2J name"),
], ids=["another repository", "another workflow", "no environment", "environment left out", "another environment",
        "another service", "a service with an address", "a name with screen codes"])
@pytest.mark.parametrize("name", [WHEEL, SDIST])
def test_another_publisher_is_refused(release, name, publisher, words):
    other = SDIST if name == WHEEL else WHEEL
    release.publishers = {name: [publisher], other: response(404)}
    assert refused(release, 16) == (
        f"kovac: error: exampletool 0.0.1 was published by {words}, not by publish.yml in {REPO}, "
        "environment pypi. Nothing was cleared.\n"
    )


def test_one_other_publisher_among_ours_is_refused(release):
    release.publishers[SDIST] = [OURS, {**OURS, "workflow": "other.yml"}]
    assert "was published by other.yml in " in refused(release, 16)


@pytest.mark.parametrize("body", [
    b"<html>", b"[]", b"{}", b'{"attestation_bundles": null}', b'{"attestation_bundles": [1]}',
    b'{"attestation_bundles": [{}]}', b'{"attestation_bundles": [{"publisher": "GitHub"}]}',
    b'{"attestation_bundles": [{"publisher": {"repository": "a/b"}}]}',
    b'{"attestation_bundles": [{"publisher": {"kind": "GitHub", "repository": "a/b"}}]}',
    b'{"attestation_bundles": [{"publisher": {"kind": "GitHub", "workflow": "publish.yml"}}]}',
    b'{"attestation_bundles": [{"publisher": {"kind": 7}}]}',
])
def test_a_publisher_record_that_cannot_be_read(release, body):
    release.publishers[SDIST] = HttpResponse(200, {}, body)
    assert refused(release, 7) == UNREADABLE


# --- the register block ----------------------------------------------------------------------------

def test_what_pypi_and_the_licence_do_not_say_is_left_to_the_person(env, tmp_path):
    release = released(env, tmp_path, {"LICENSE": b"made up, with no owner\n"})
    release.info = {}
    out = matched(release)
    assert "  Licence: (state it)\n  Copyright: (state it)\n" in out
    assert "  Notes: tier 2, origin c; (state it); https://github.com/" in out


def test_text_from_pypi_stays_on_one_line(release):
    release.info = {"license": "one\x1b[31m\r\ntwo", "license_expression": "", "summary": "three\n\nfour"}
    out = matched(release)
    assert "  Licence: one[31m two\n" in out
    assert "; three four; " in out


# --- the steps kovac checked, kept by the other commands ----------------------------------------------

def test_update_keeps_them_and_asks_for_the_sdist_check_again(env, tmp_path):
    release = released(env, tmp_path)
    set_pending(env, "sdist_check", "trusted_publisher")
    release.publishers[SDIST] = response(404)
    matched(release)
    kept = entry(env)["checked_by_kovac"]
    assert kept == [{"step": "sdist_check", "on": NOW}]
    code, _, err, _ = update(["-x", "walled", "-y"], env)
    assert code == 0, err
    assert entry(env)["version"] == "0.0.2" and entry(env)["checked_by_kovac"] == kept
    assert entry(env)["pending"] == ["sdist_check", "trusted_publisher", "push", "tag"]


def test_a_resumed_new_keeps_them(env, tmp_path):
    bare = _full_env(env, tmp_path)
    http = _full_http(bare)
    no_yes = [arg for arg in FLAGS if arg != "-y"]
    assert run(no_yes + ["--full"], env, http, answers=[True, True, True, False])[0] == 0
    record = registry(env).get("exampletool")
    record.checked_by_kovac = kept = [{"step": "github_repo", "on": NOW}]
    registry(env).upsert(record)
    code, _, err, _ = run(["new", "exampletool", "--resume"], env, http, answers=[True])
    assert code == 0, err
    assert entry(env)["last_tag"] == "v0.0.1" and entry(env)["checked_by_kovac"] == kept


# --- the command line -----------------------------------------------------------------------------------

def test_help_says_what_it_does(env):
    out = io.StringIO()
    assert main(["verify", "--help"], env=env, http=FakeHttp(), out=out, err=io.StringIO()) == 0
    text = " ".join(out.getvalue().split())
    assert "Compare a published stub with its tagged commit, and clear the steps this proves." in text
    assert "The published stub to check." in text
