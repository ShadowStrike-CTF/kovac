# © 2026 Strategos Pty Ltd. All rights reserved.
# Aut Viam Inveniam Aut Faciam
"""The sdist build-and-list check, with a fake builder (no build tool is run)."""

from __future__ import annotations

import io
import tarfile

import pytest

from kovac.core import sdist
from kovac.core.errors import KovacError

FORBIDDEN = ("TEMPLATE_GUIDE.md", "CLAUDE.md", "CLAUDE.local.md")
PENDING = (".gitattributes", ".github/")


def _builder(*names):
    def build(stub, outdir):
        archive = outdir / "exampletool-0.0.1.tar.gz"
        with tarfile.open(archive, "w:gz") as tar:
            for name in names:
                info = tarfile.TarInfo(f"exampletool-0.0.1/{name}")
                tar.addfile(info, io.BytesIO(b""))
        return archive
    return build


@pytest.mark.parametrize(
    ("name", "entry", "expected"),
    [("CLAUDE.md", "CLAUDE.md", True), ("docs/CLAUDE.md", "CLAUDE.md", True), ("CLAUDE.mdx", "CLAUDE.md", False),
     (".github/workflows/publish.yml", ".github/", True), ("x/.github/a", ".github/", True),
     ("my.github/a", ".github/", False), (".gitattributes", ".gitattributes", True)],
)
def test_matches(name, entry, expected):
    assert sdist.matches(name, entry) is expected


def test_listing_strips_the_top_folder_and_sorts(tmp_path):
    result = sdist.check_sdist(tmp_path, FORBIDDEN, PENDING, _builder("README.md", "PKG-INFO", "src/exampletool/__init__.py"))
    assert result.ran and result.members == ("PKG-INFO", "README.md", "src/exampletool/__init__.py")
    assert result.summary == "built and listed, 3 members"


@pytest.mark.parametrize("bad", FORBIDDEN)
def test_forbidden_member_exit_10(tmp_path, bad):
    with pytest.raises(KovacError) as info:
        sdist.check_sdist(tmp_path, FORBIDDEN, PENDING, _builder("README.md", bad))
    assert info.value.exit_code == 10
    assert info.value.message == f"Rendered stub check failed: the sdist contains {bad}, which must never be published."


def test_pending_member_is_a_warning(tmp_path):
    result = sdist.check_sdist(tmp_path, FORBIDDEN, PENDING, _builder("README.md", ".github/workflows/publish.yml"))
    assert result.pending == (".github/workflows/publish.yml",)
    assert result.warnings == ("The sdist contains .github/workflows/publish.yml, which is on the pending list.",)


def test_no_build_module_is_not_run_never_silent(tmp_path):
    result = sdist.check_sdist(tmp_path, FORBIDDEN, PENDING, lambda stub, outdir: None)
    assert not result.ran and result.summary == "NOT RUN — build module not installed"


def test_python_build_without_the_module_returns_none(tmp_path, monkeypatch):
    monkeypatch.setattr(sdist.importlib.util, "find_spec", lambda name: None)
    assert sdist.python_build(tmp_path, tmp_path / "out") is None


def test_output_folder_is_outside_the_stub_and_removed(tmp_path):
    seen = []

    def build(stub, outdir):
        seen.append(outdir)
        return _builder("README.md")(stub, outdir)

    stub = tmp_path / "stub"
    stub.mkdir()
    sdist.check_sdist(stub, FORBIDDEN, PENDING, build)
    assert not seen[0].is_relative_to(stub) and not seen[0].exists()


def test_python_build_uses_list_arguments_only():
    import ast
    import inspect
    tree = ast.parse(inspect.getsource(sdist))
    assert not any(isinstance(n, ast.keyword) and n.arg == "shell" for n in ast.walk(tree))
