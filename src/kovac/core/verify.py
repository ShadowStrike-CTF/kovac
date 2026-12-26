# © 2026 Strategos Pty Ltd. All rights reserved.
# Aut Viam Inveniam Aut Faciam
"""``kovac verify``: compare what PyPI serves with the tagged commit on GitHub.

The registry entry is the only thing that can change, and only after a full match.
The two published files are read into memory, a bare copy of the GitHub repository
is made in a temporary folder, and each published file is compared with the bytes
git stores at the tag. The person's own folder is never read. The steps this proves
leave the pending list and go to ``checked_by_kovac``, never to ``confirmed_by_hand``.

The build writes some files itself, so they are in no commit. ``METADATA`` in the wheel
and ``PKG-INFO`` in the sdist must be there once each. Every line of their header must be
one that the tagged files call for, and every line the tagged files call for must be there,
as often as they call for it; the text after the header must be the tagged ``README.md``.
Only ``Metadata-Version`` is the build tool's own. The wheel's ``WHEEL`` and ``RECORD`` are
not compared.

Who published the files is read from PyPI's own record. kovac does not check the
signature in that record.
"""

from __future__ import annotations

import datetime
import email.errors
import fnmatch
import hashlib
import io
import re
import struct
import tarfile
import tempfile
import tomllib
import urllib.parse
import zipfile
import zlib
from collections.abc import Callable
from dataclasses import dataclass
from email.headerregistry import Address
from pathlib import Path
from typing import Any

from kovac.core.errors import KovacError, error
from kovac.core.git import GitRunner, short_id
from kovac.core.github import clone_url
from kovac.core.http import HttpClient, HttpResponse, TransportError
from kovac.core.models import StubRecord
from kovac.core.new import pending_words
from kovac.core.registry import Registry
from kovac.core.sdist import matches

RELEASE_URL = "https://pypi.org/pypi/{slug}/{version}/json"
PUBLISHER_URL = "https://pypi.org/integrity/{slug}/{version}/{file}/provenance"
PUBLISHER_TYPE = "application/vnd.pypi.integrity.v1+json"
FILES_HOST = "files.pythonhosted.org"
WORKFLOW = "publish.yml"
ENVIRONMENT = "pypi"

WHEEL, SDIST = "bdist_wheel", "sdist"
#: What the build writes in a wheel's own ``.dist-info`` folder, and at the top of an sdist.
#: The first of each is compared by what it says; ``WHEEL`` and ``RECORD`` are skipped.
WHEEL_METADATA = ("METADATA", "WHEEL", "RECORD")
SDIST_METADATA = "PKG-INFO"
LICENSE, README, PROJECT = "LICENSE", "README.md", "pyproject.toml"

#: The one header line that is not compared with the commit: the version of the metadata format,
#: which the build tool picks for itself. It must be there once, and hold a version and no more.
METADATA_VERSION = re.compile(r"Metadata-Version: ([0-9]{1,2})\.([0-9]{1,2})")
#: The format that brought in ``License-File``. In an older one a build tool may leave it out.
LICENCE_FILE_SINCE = (2, 4)
#: The files the build tool takes as licence files, at the top of the stub.
LICENCE_FILES = ("LICEN[CS]E*", "COPYING*", "NOTICE*", "AUTHORS*")

#: The steps a full match proves.
PROVED = frozenset({"pypi_name_check", "pypi_name_choice", "sdist_check", "github_repo", "push", "tag"})
#: The steps PyPI's record proves as well, when it names our workflow for every file.
PROVED_BY_PUBLISHER = frozenset({"trusted_publisher", "pypi_environment"})

#: The most kovac reads of one answer, and the most one archive may unpack to.
#: A stub is a few kilobytes; anything near this is not a stub.
MAX_BYTES = 5_000_000

UNREADABLE = "the PyPI response could not be read"
STATE_IT = "(state it)"
NOTHING_CLEARED = "Nothing was cleared."

#: One file inside an archive, or in the commit: its content, or None for a link or
#: anything else that is not a plain file. None never equals anything.
Content = bytes | None


@dataclass(frozen=True)
class Published:
    """One file of the release, as PyPI lists it."""

    name: str
    kind: str
    url: str
    size: int
    sha256: str
    uploaded: datetime.datetime


class _NotAStubArchive(Exception):
    """An archive that cannot be opened, or that unpacks to far more than a stub holds."""


def _plain(value: Any) -> str:
    """Text from outside, on one line and with no control characters."""
    return "".join(ch for ch in " ".join(str(value).split()) if ch.isprintable())


# --- PyPI ----------------------------------------------------------------------------------


class _PyPI:
    """The three things ``verify`` reads from PyPI, each with a size limit."""

    def __init__(self, http: HttpClient, user_agent: str, slug: str, version: str) -> None:
        self.http, self.user_agent = http, user_agent
        self.slug, self.version = slug, version

    def _get(self, url: str, accept: str, max_bytes: int = MAX_BYTES, *, follow_redirects: bool = True) -> HttpResponse:
        headers = {"Accept": accept, "User-Agent": self.user_agent}
        try:
            return self.http.request("GET", url, headers, follow_redirects=follow_redirects, max_bytes=max_bytes)
        except TransportError as exc:
            raise error("verify_network", reason=exc.reason) from exc

    def _record(self, template: str, accept: str, **values: str) -> dict[str, Any] | None:
        """A JSON object from PyPI, or None when PyPI answers that it has none (404)."""
        quoted = {name: urllib.parse.quote(value, safe="") for name, value in
                  {"slug": self.slug, "version": self.version, **values}.items()}
        response = self._get(template.format(**quoted), accept)
        if response.status == 404:
            return None
        if response.status != 200:
            raise error("verify_network", reason=f"HTTP {response.status}")
        try:
            data = response.json()
        except (ValueError, RecursionError):
            data = None
        if not isinstance(data, dict):
            raise error("verify_network", reason=UNREADABLE)
        return data

    def refuse(self, *lines: str) -> KovacError:
        """The release is not what the commit holds: each reason on its own line."""
        return error("verify_differs", slug=self.slug, version=self.version,
                     details=(*(f"  {line}" for line in lines), NOTHING_CLEARED))

    def release(self) -> tuple[dict[str, Any], list[Published]]:
        """The release's own description, and its wheel and sdist."""
        data = self._record(RELEASE_URL, "application/json")
        if data is None:
            raise error("verify_not_published", slug=self.slug, version=self.version)
        info, urls = data.get("info"), data.get("urls")
        if not isinstance(info, dict) or not isinstance(urls, list):
            raise error("verify_network", reason=UNREADABLE)
        files = [_published(item) for item in urls]
        if sorted(item.kind for item in files) != [WHEEL, SDIST]:
            raise self.refuse(f"PyPI holds {len(files)} file(s) for this version; a stub has one wheel and one sdist")
        refused = [f"{_plain(item.name)}: not a file kovac will download" for item in files if not _downloadable(item)]
        if refused:
            raise self.refuse(*refused)
        return info, files

    def download(self, item: Published) -> bytes:
        """The file itself, checked against PyPI's own SHA-256. A redirect is not followed."""
        response = self._get(item.url, "*/*", item.size + 1, follow_redirects=False)
        if response.status != 200:
            raise error("verify_network", reason=f"HTTP {response.status}")
        if len(response.body) < item.size:  # cut short on the way, which says nothing about the file
            raise error("verify_network", reason=UNREADABLE)
        if hashlib.sha256(response.body).hexdigest() != item.sha256:
            raise self.refuse(f"{_plain(item.name)}: its SHA-256 is not the one PyPI lists")
        return response.body

    def published_by_us(self, files: list[Published], repo: str) -> bool:
        """Whether PyPI's record names this repository's own workflow for every file.

        No record for a file is False: not checked. A record that names anyone else is
        an error, because the release did not come from this repository's workflow.
        """
        ours = True
        for item in files:
            record = self._record(PUBLISHER_URL, PUBLISHER_TYPE, file=item.name)
            publishers = [] if record is None else _publishers(record)
            for publisher in publishers:
                if not publisher.is_ours(repo):
                    raise error("verify_other_publisher", slug=self.slug, version=self.version,
                                publisher=publisher.words(), repo=repo)
            ours = ours and bool(publishers)
        return ours


def _published(item: Any) -> Published:
    """One entry of PyPI's list of files. Anything missing or odd is an unreadable answer."""
    try:
        size, uploaded = item["size"], datetime.datetime.fromisoformat(item["upload_time_iso_8601"])
        texts = (item["filename"], item["packagetype"], item["url"], item["digests"]["sha256"])
    except (KeyError, TypeError, ValueError) as exc:
        raise error("verify_network", reason=UNREADABLE) from exc
    if type(size) is not int or size < 0 or uploaded.tzinfo is None or not all(isinstance(t, str) and t for t in texts):
        raise error("verify_network", reason=UNREADABLE)
    name, kind, url, sha256 = texts
    return Published(name, kind, url, size, sha256, uploaded.astimezone(datetime.UTC))


def _downloadable(item: Published) -> bool:
    """Only https, only PyPI's own file host (no port, no sign-in part), and only a small file."""
    if item.size > MAX_BYTES or not item.url.isascii() or not item.url.isprintable() or " " in item.url:
        return False
    try:
        parts = urllib.parse.urlsplit(item.url)
    except ValueError:
        return False
    return parts.scheme == "https" and parts.netloc.lower() == FILES_HOST


@dataclass(frozen=True)
class _Publisher:
    """Who published a file, from PyPI's record."""

    kind: str
    repository: str = ""
    workflow: str = ""
    environment: str = ""

    def is_ours(self, repo: str) -> bool:
        return (self.kind == "GitHub" and self.repository.casefold() == repo.casefold()
                and self.workflow == WORKFLOW and self.environment == ENVIRONMENT)

    def words(self) -> str:
        if self.kind != "GitHub":
            return _plain(self.kind)
        text = f"{self.workflow} in {self.repository}"
        return _plain(f"{text}, environment {self.environment}" if self.environment else text)


def _publishers(record: dict[str, Any]) -> list[_Publisher]:
    try:
        named = [bundle["publisher"] for bundle in record["attestation_bundles"]]
        found = [
            _Publisher(item["kind"], item["repository"], item["workflow"], item.get("environment") or "")
            if item["kind"] == "GitHub" else _Publisher(item["kind"])
            for item in named
        ]
    except (KeyError, TypeError, AttributeError) as exc:
        raise error("verify_network", reason=UNREADABLE) from exc
    for item in found:
        needed = (item.kind, item.repository, item.workflow) if item.kind == "GitHub" else (item.kind,)
        if not all(isinstance(text, str) and text for text in needed) or not isinstance(item.environment, str):
            raise error("verify_network", reason=UNREADABLE)
    return found


# --- inside the two files --------------------------------------------------------------------


def _sdist_members(data: bytes) -> list[tuple[str, Content]]:
    """Every entry of a ``.tar.gz`` but its folders, in order, repeated names included."""
    with _gunzip(data) as unpacked, tarfile.open(fileobj=unpacked, mode="r:") as tar:
        members: list[tuple[str, Content]] = []
        left = MAX_BYTES
        for info in tar:
            if info.isdir():
                continue
            left -= info.size  # a sparse entry may claim far more than the archive holds
            if left < 0:
                raise _NotAStubArchive
            stream = tar.extractfile(info) if info.isreg() else None
            members.append((info.name, None if stream is None else stream.read()))
        return members


def _gunzip(data: bytes) -> io.BytesIO:
    """A gzip file unpacked in memory, refused when it holds more than a stub could."""
    unpacker = zlib.decompressobj(wbits=31)
    unpacked = unpacker.decompress(data, MAX_BYTES + 1)
    if len(unpacked) > MAX_BYTES or not unpacker.eof or unpacker.unused_data:
        raise _NotAStubArchive
    return io.BytesIO(unpacked)


def _wheel_members(data: bytes) -> list[tuple[str, Content]]:
    """Every entry of a wheel but its folders, in order, repeated names included."""
    members: list[tuple[str, Content]] = []
    left = MAX_BYTES
    with zipfile.ZipFile(io.BytesIO(data)) as wheel:
        for info in wheel.infolist():
            if info.is_dir() and not info.file_size:
                continue
            with wheel.open(info) as stream:
                content = stream.read(left + 1)
            left -= len(content)
            if left < 0:
                raise _NotAStubArchive
            # The top four bits of a Unix mode are the kind of file: a link is not a plain file.
            unix_kind = info.external_attr >> 28
            members.append((info.filename, content if unix_kind in (0, 0o10) else None))
    return members


def _members(kind: str, data: bytes) -> list[tuple[str, Content]] | None:
    """What an archive holds, or None when it is not one that a stub could be."""
    try:
        return _sdist_members(data) if kind == SDIST else _wheel_members(data)
    except (_NotAStubArchive, tarfile.TarError, zipfile.BadZipFile, zlib.error, EOFError, OSError,
            RuntimeError, ValueError, LookupError, struct.error):
        return None


def _in_sdist(name: str, top: str) -> tuple[str, str | None]:
    """How to show a member of the sdist, and the file of the commit it must equal.

    None: the build's own metadata. A path that starts with ``/`` is in no commit.
    """
    folder, _, rest = name.partition("/")
    if folder != top:
        return name, f"/{name}"
    return rest, None if rest == SDIST_METADATA else rest


def _in_wheel(name: str, top: str) -> tuple[str, str | None]:
    """The same for a member of the wheel."""
    folder, _, rest = name.partition("/")
    if folder != f"{top}.dist-info":
        return name, f"src/{name}"
    if rest in WHEEL_METADATA:
        return name, None
    if rest.startswith("licenses/"):
        return name, rest.removeprefix("licenses/")
    return name, f"/{name}"


def _expected_header(project: dict[str, Any], commit: dict[str, Content]) -> list[str]:
    """The header lines a build of the commit writes, but for ``Metadata-Version``. Any order.

    ``project`` is the ``[project]`` table. What a stub never has, such as a maintainer or
    keywords, gives no line here, so a build that holds one is refused.
    """
    licence, authors = project.get("license"), project.get("authors", [])
    single = {
        "Name": project["name"],
        "Version": project["version"],
        "Summary": project.get("description"),
        "Author": ", ".join(person["name"] for person in authors if not person.get("email")) or None,
        "Author-email": ", ".join(
            str(Address(person.get("name", ""), addr_spec=person["email"])) for person in authors if person.get("email")
        ) or None,
        "License": licence.get("text") if isinstance(licence, dict) else None,
        "License-Expression": licence if isinstance(licence, str) else None,
        "Requires-Python": project.get("requires-python"),
        "Description-Content-Type": "text/markdown" if project.get("readme") == README else None,
    }
    several = {
        "Project-URL": [f"{label}, {url}" for label, url in project.get("urls", {}).items()],
        "License-File": [
            name for name in commit if "/" not in name and any(fnmatch.fnmatchcase(name, one) for one in LICENCE_FILES)
        ],
        "Classifier": project.get("classifiers", []),
        "Requires-Dist": project.get("dependencies", []),
    }
    lines = [f"{name}: {value}" for name, value in single.items() if value is not None]
    return lines + [f"{name}: {value}" for name, values in several.items() for value in values]


def _says_what_the_commit_says(content: Content, commit: dict[str, Content]) -> bool:
    """Whether the build's metadata holds what the commit calls for, and nothing else.

    Whole lines are compared, not fields that a parser finds, so no line can be overlooked.
    Anything that cannot be read, here or in the commit, is False.
    """
    project_file, readme = commit.get(PROJECT), commit.get(README)
    if content is None or project_file is None or readme is None:
        return False
    try:
        wanted = _expected_header(tomllib.loads(project_file.decode("utf-8"))["project"], commit)
        # The build reads the README as text, so Windows line ends become plain ones.
        text = io.StringIO(readme.decode("utf-8"), newline=None).read()
        header, _, body = content.decode("utf-8").partition("\n\n")
    except (ValueError, LookupError, TypeError, AttributeError, RecursionError, email.errors.MessageError):
        return False
    lines = header.split("\n")
    versions = [match for match in map(METADATA_VERSION.fullmatch, lines) if match]
    if len(versions) != 1:
        return False
    lines.remove(versions[0][0])
    if tuple(map(int, versions[0].groups())) < LICENCE_FILE_SINCE and not any(
        line.startswith("License-File:") for line in lines
    ):
        wanted = [line for line in wanted if not line.startswith("License-File:")]
    return sorted(lines) == sorted(wanted) and body == text


def differences(
    item: Published, data: bytes, commit: dict[str, Content], top: str, forbidden: tuple[str, ...]
) -> list[str]:
    """Every way one published file differs from the commit, by name only.

    Nothing the archive holds may be missing from the commit, and nothing the commit
    holds may be missing from the archive: the sdist must hold every file but the ones
    that must never be published, the wheel every file under ``src/`` and the licence.
    Each holds the build's metadata once, and it says what the commit says.
    """
    shown_file = _plain(item.name)
    members = _members(item.kind, data)
    if members is None:
        return [f"{shown_file}: not a file kovac will download"]
    place = _in_sdist if item.kind == SDIST else _in_wheel
    metadata = f"{top}/{SDIST_METADATA}" if item.kind == SDIST else f"{top}.dist-info/{WHEEL_METADATA[0]}"
    described = [content for name, content in members if name == metadata]
    found, held = [], set()
    for name, content in members:
        shown, wanted = place(name, top)
        shown = f"{shown_file}: {_plain(shown)}"
        if any(matches(name, entry) for entry in forbidden):
            found.append(f"{shown} must never be published")
        elif wanted is None:
            continue
        elif wanted not in commit:
            found.append(f"{shown} is not in the tagged commit")
        elif content is None or content != commit[wanted]:
            found.append(f"{shown} differs from the tagged commit")
        if wanted is not None:
            held.add(wanted)
    if len(described) != 1 or not _says_what_the_commit_says(described[0], commit):
        found.append(f"{shown_file}: {place(metadata, top)[0]} differs from the tagged commit")
    for name in sorted(commit.keys() - held):
        if item.kind == SDIST:
            needed = not any(matches(name, entry) for entry in forbidden)
        else:
            needed = name.startswith("src/") or name == LICENSE
        if needed:
            shown = name if item.kind == SDIST else name.removeprefix("src/")
            found.append(f"{shown_file}: {_plain(shown)} differs from the tagged commit")
    return found


# --- the tagged commit -------------------------------------------------------------------------


def tagged_files(git: GitRunner, repo: Path, commit: str) -> dict[str, Content]:
    """Every file at ``commit``, exactly as git stores it.

    The bytes come from ``git cat-file``, never from a checkout or ``git archive``: both
    follow line-ending settings and ``.gitattributes``, which can change or hide a file.
    """
    listed = git.run_bytes(["ls-tree", "-r", "-z", commit], repo)
    if listed is None:
        raise error("verify_no_tag_copy")
    files: dict[str, Content] = {}
    plain: list[tuple[str, bytes]] = []
    for entry in listed.split(b"\0"):
        if not entry:
            continue
        about, _, raw_name = entry.partition(b"\t")
        mode, _, blob = about.split(b" ")
        name = raw_name.decode("utf-8", "surrogateescape")
        files[name] = None
        if mode.startswith(b"100"):  # a plain file; a link or a submodule stays None
            plain.append((name, blob))
    stored = git.run_bytes(["cat-file", "--batch"], repo, stdin=b"".join(blob + b"\n" for _, blob in plain))
    if stored is None:
        raise error("verify_no_tag_copy")
    position = 0
    for name, blob in plain:  # each answer: "<id> blob <size>", a line break, the content, a line break
        end = stored.find(b"\n", position)
        header = stored[position:end].split(b" ")
        if end < 0 or len(header) != 3 or header[:2] != [blob, b"blob"]:
            raise error("verify_no_tag_copy")
        start, size = end + 1, int(header[2])
        files[name] = stored[start:start + size]
        position = start + size + 1
    return files


def _tagged_commit(
    git: GitRunner, url: str, tag: str, repo: str
) -> tuple[str, bool, dict[str, Content]]:
    """The commit ``tag`` names on GitHub, whether it is on main, and its files."""
    with tempfile.TemporaryDirectory(prefix="kovac-verify-", ignore_cleanup_errors=True) as scratch:
        bare = Path(scratch) / "copy.git"
        git.run(["clone", "-q", "--bare", url, str(bare)],
                hint="Check your network and access to the repository, then re-run.")
        # Naming the copy works even where git is set to open no bare repository it finds by itself.
        copy = GitRunner({**git.env, "GIT_DIR": str(bare)}, observer=git.observer)
        commit = copy.tag_target(bare, tag)
        if commit is None:
            raise error("verify_no_tag", repo=repo, tag=tag)
        main = copy.rev(bare, "refs/heads/main")
        on_main = main is not None and copy.is_ancestor(bare, commit, main)
        return commit, on_main, tagged_files(copy, bare, commit)


# --- the result ----------------------------------------------------------------------------------


def _copyright(licence: Content) -> str:
    lines = (licence or b"").decode("utf-8", "replace").splitlines()
    return next((_plain(line) for line in lines if "©" in line or "copyright" in line.casefold()), STATE_IT)


def _register_block(
    record: StubRecord, info: dict[str, Any], files: list[Published], commit: str, licence: Content,
    *, repo: str, tag: str, ours: bool,
) -> list[str]:
    sha256 = {item.kind: item.sha256 for item in files}
    uploaded = max(item.uploaded for item in files).strftime("%Y-%m-%d %H:%M:%S")
    terms = _plain(info.get("license_expression") or info.get("license") or STATE_IT)
    publisher = f"{WORKFLOW}, environment {ENVIRONMENT}" if ours else "not checked"
    return [
        "For your brand register:",
        f"  Name: {record.display_name}",
        f"  Slug: {record.slug}",
        f"  Secured: {record.version}, {uploaded} UTC",
        "  Session: (your approval reference)",
        f"  Licence: {terms}",
        f"  Copyright: {_copyright(licence)}",
        f"  Notes: tier {record.tier}, origin {record.origin}; {_plain(info.get('summary') or STATE_IT)}; "
        f"https://github.com/{repo}, commit {commit}, tag {tag}; wheel sha256 {sha256[WHEEL]}; "
        f"sdist sha256 {sha256[SDIST]}; publisher {publisher}; trade mark search: {STATE_IT}",
    ]


def run_verify(
    slug: str, registry: Registry, git: GitRunner, http: HttpClient, user_agent: str, *,
    forbidden: tuple[str, ...], now: str, remote_url: Callable[[str, str], str] | None = None,
) -> list[str]:
    """Compare, then clear what is proved. Returns the lines to show; any difference is an error."""
    record = registry.get(slug)
    if record is None:
        raise error("list_not_registered", slug=slug)
    org, name, version = str(record.github_org), str(record.repo), str(record.version)
    repo, tag = f"{org}/{name}", f"v{version}"
    pypi = _PyPI(http, user_agent, slug, version)
    info, files = pypi.release()
    bodies = [pypi.download(item) for item in files]
    commit, on_main, tagged = _tagged_commit(git, (remote_url or clone_url)(org, name), tag, repo)
    # The folder and file names a build gives a release: hyphens become underscores.
    top = f"{slug.replace('-', '_')}-{version}"
    found = [line for item, data in zip(files, bodies, strict=True)
             for line in differences(item, data, tagged, top, forbidden)]
    if not on_main:
        found.append(f"{tag} is not on main")
    if found:
        raise pypi.refuse(*found)
    ours = pypi.published_by_us(files, repo)

    proved = PROVED | PROVED_BY_PUBLISHER if ours else PROVED
    cleared = [key for key in record.pending if key in proved]
    if cleared:
        record.pending = [key for key in record.pending if key not in proved]
        record.checked_by_kovac = [*(record.checked_by_kovac or []), *({"step": key, "on": now} for key in cleared)]
        record.updated_at = now
        registry.upsert(record)

    lines = [
        f"kovac — {slug} {version} on PyPI matches the tagged commit.",
        f"  Compared: {len(files)} files from PyPI with {tag} ({short_id(commit)}) in github.com/{repo}",
        f"  Published by: {WORKFLOW} in {repo}, environment {ENVIRONMENT} (PyPI's record)" if ours
        else "  Published by: not checked: PyPI has no matching record of who published it",
    ]
    if cleared:
        lines.append(f"  Checked by kovac: {pending_words(cleared)}")
    lines += [f"  Still to do: {pending_words(record.pending) or 'nothing'}", ""]
    return lines + _register_block(record, info, files, commit, tagged.get(LICENSE), repo=repo, tag=tag, ours=ours)
