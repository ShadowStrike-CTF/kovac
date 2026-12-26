# © 2026 Strategos Pty Ltd. All rights reserved.
# Aut Viam Inveniam Aut Faciam
"""The public steps need a person: a full run stops unless input is a real terminal.

kovac runs in a separate process here, reading from a real pipe or a real
pseudo-terminal. Its HTTP client is the fake one and every push goes to a local
bare repository, so no test can reach the network, whatever kovac does.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
from test_new import FLAGS, _full_env, _full_http, run, stub_dir
from test_update import make_stub, update, with_origin

from kovac.core.git import GitRunner

TESTS = Path(__file__).resolve().parent
REFUSAL = "kovac: error: The public steps need a person at the keyboard. Run it in a terminal.\n"
#: All that a refused run shows on stdout: no question, no summary and no step.
MARKER_LINE = "Internal-marker list: 1 string loaded.\n"
TAG_QUESTION = "Type the tag to publish it, or press Enter to stop: "
FULL_UPDATE = ["update", "exampletool", "-x", "walled", "--full", "-y"]

#: The separate process: the real command line, reading its own real input.
CHILD = """
import sys
from pathlib import Path
from test_new import _full_http, no_builder
from kovac.cli.main import main
raise SystemExit(main(sys.argv[2:], http=_full_http(Path(sys.argv[1])), sdist_builder=no_builder))
"""

needs_pseudo_terminal = pytest.mark.skipif(
    sys.platform == "win32", reason="Python's standard library has no pseudo-terminal on Windows"
)


def _child(argv, env, bare, stdin):
    paths = os.pathsep.join([str(TESTS.parent / "src"), str(TESTS)])
    return subprocess.Popen(
        [sys.executable, "-c", CHILD, str(bare), *argv], env={**env, "PYTHONPATH": paths}, stdin=stdin,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
    )


def through_a_pipe(argv, env, bare, typed):
    with _child(argv, env, bare, subprocess.PIPE) as process:
        out, err = process.communicate(typed, timeout=60)
    return process.returncode, out, err


def at_a_terminal(argv, env, bare, typed):
    import pty

    keyboard, terminal = pty.openpty()
    try:
        with _child(argv, env, bare, terminal) as process:
            os.write(keyboard, typed.encode("utf-8"))
            out, err = process.communicate(timeout=60)
    finally:
        os.close(terminal)
        os.close(keyboard)
    return process.returncode, out, err


def _files(folder: Path) -> dict[str, bytes]:
    if not folder.is_dir():
        return {}
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in sorted(folder.rglob("*")) if p.is_file()}


def everything(env, bare):
    """All that a run could change: the stub with its git folder, the remote, kovac's own
    folder (config, registry, run journals) and the handover folder."""
    return {
        "stub": _files(stub_dir(env)),
        "remote": GitRunner(env).run(["for-each-ref"], bare).stdout,
        "kovac home": _files(Path(env["KOVAC_HOME"])),
        "handovers": _files(Path(env["KOVAC_HANDOVER_DIR"])),
    }


def remote_ref(env, bare, ref):
    return GitRunner(env).ls_remote(str(bare), ref)


@pytest.fixture
def stub_and_bare(env, tmp_path):
    """A prepared stub whose origin is a local bare repository."""
    stub = make_stub(env)
    return stub, with_origin(env, tmp_path, stub)


# --- refused through a pipe, with nothing changed -----------------------------------

def test_a_piped_full_run_is_refused(env, stub_and_bare):
    _, bare = stub_and_bare
    before = everything(env, bare)
    assert through_a_pipe(FULL_UPDATE, env, bare, "v0.0.2\n") == (130, MARKER_LINE, REFUSAL)
    assert everything(env, bare) == before


def test_a_piped_run_is_refused_when_the_config_says_full(env, stub_and_bare):
    _, bare = stub_and_bare
    (Path(env["KOVAC_HOME"]) / "config.toml").write_text('run_mode = "full"\n', encoding="utf-8")
    before = everything(env, bare)
    argv = ["update", "exampletool", "-x", "walled", "-y"]
    assert through_a_pipe(argv, env, bare, "v0.0.2\n") == (130, MARKER_LINE, REFUSAL)
    assert everything(env, bare) == before


@pytest.mark.parametrize("extra", [[], ["--dry-run"]], ids=["resume", "resume-with-dry-run"])
def test_a_piped_resume_of_a_full_run_is_refused(env, stub_and_bare, extra):
    """A resumed update does its steps for real, so the command line takes no --dry-run with it."""
    _, bare = stub_and_bare
    code, _, err, _ = update(["-x", "walled", "--full", "-y"], env, answers=[""])
    assert code == 0, err
    before = everything(env, bare)
    assert "runs/exampletool.update.json" in before["kovac home"]
    argv = ["update", "exampletool", "--resume", *extra]
    code, out, err = through_a_pipe(argv, env, bare, "v0.0.2\n")
    if extra:
        assert (code, out) == (2, "") and err.startswith("usage: kovac update ")
        assert err.endswith("kovac update: error: argument -n/--dry-run: not allowed with argument --resume\n")
    else:
        assert (code, out, err) == (130, MARKER_LINE, REFUSAL)
    assert everything(env, bare) == before
    assert remote_ref(env, bare, "refs/tags/v0.0.2") is None


def test_a_piped_full_new_run_is_refused(env, tmp_path):
    bare = _full_env(env, tmp_path)
    before = everything(env, bare)
    assert through_a_pipe([*FLAGS, "--full"], env, bare, "y\ny\ny\ny\n") == (130, MARKER_LINE, REFUSAL)
    assert everything(env, bare) == before
    assert not stub_dir(env).exists()


def test_a_piped_resume_of_a_full_new_run_is_refused(env, tmp_path):
    """--force is given too: a refused run does not save it in the run journal."""
    bare = _full_env(env, tmp_path)
    no_yes = [arg for arg in FLAGS if arg != "-y"]
    code, _, err, _ = run([*no_yes, "--full"], env, _full_http(bare), answers=[True, True, True, False])
    assert code == 0, err
    before = everything(env, bare)
    assert "runs/exampletool.new.json" in before["kovac home"]
    argv = ["new", "exampletool", "--resume", "--force"]
    assert through_a_pipe(argv, env, bare, "y\n") == (130, MARKER_LINE, REFUSAL)
    assert everything(env, bare) == before
    assert remote_ref(env, bare, "refs/tags/v0.0.1") is None


# --- still allowed through a pipe ---------------------------------------------------

def test_a_piped_prepare_run_still_works(env, stub_and_bare):
    stub, bare = stub_and_bare
    pushed = remote_ref(env, bare, "refs/heads/main")
    code, out, err = through_a_pipe(["update", "exampletool", "-x", "walled", "-y"], env, bare, "")
    assert code == 0, err
    assert "nothing pushed" in out
    git = GitRunner(env)
    assert git.head(stub) != pushed and git.tag_target(stub, "v0.0.2") == git.head(stub)
    assert remote_ref(env, bare, "refs/heads/main") == pushed


def test_a_piped_new_prepare_run_still_works(env, tmp_path):
    code, _, err = through_a_pipe(FLAGS, env, tmp_path / "not-used.git", "y\n")
    assert code == 0, err
    assert GitRunner(env).head(stub_dir(env)) is not None


def test_a_piped_practice_run_still_works(env, stub_and_bare):
    _, bare = stub_and_bare
    before = everything(env, bare)
    code, out, err = through_a_pipe([*FULL_UPDATE, "--dry-run"], env, bare, "")
    assert code == 0, err
    assert out.endswith("Dry run: nothing was written.\n")
    after = everything(env, bare)
    # A practice update still fetches from origin, and git notes that in FETCH_HEAD. Newer
    # versions of git also record the default branch of the remote, in the other two files.
    for name in ("FETCH_HEAD", "refs/remotes/origin/HEAD", "logs/refs/remotes/origin/HEAD"):
        after["stub"].pop(f".git/{name}", None)
    assert after == before


def test_a_piped_new_practice_run_still_works(env, tmp_path):
    bare = _full_env(env, tmp_path)
    code, out, err = through_a_pipe([*FLAGS, "--full", "--dry-run"], env, bare, "y\n")
    assert code == 0, err
    assert "kovac — dry run for Example Tool: nothing was written except the handover guide." in out
    assert not stub_dir(env).exists()


# --- at a terminal ------------------------------------------------------------------

@needs_pseudo_terminal
def test_a_run_stopped_at_the_tag_needs_a_terminal_again_to_go_on(env, stub_and_bare):
    stub, bare = stub_and_bare
    code, out, err = at_a_terminal(FULL_UPDATE, env, bare, "\n")
    assert code == 0, err
    assert TAG_QUESTION in out and "tag v0.0.2 not pushed" in out
    git = GitRunner(env)
    assert remote_ref(env, bare, "refs/heads/main") == git.head(stub)

    before = everything(env, bare)
    resume = ["update", "exampletool", "--resume"]
    assert through_a_pipe(resume, env, bare, "v0.0.2\n") == (130, MARKER_LINE, REFUSAL)
    assert everything(env, bare) == before
    assert remote_ref(env, bare, "refs/tags/v0.0.2") is None

    code, out, err = at_a_terminal(resume, env, bare, "v0.0.2\n")
    assert code == 0, err
    assert "tagged v0.0.2" in out
    assert remote_ref(env, bare, "refs/tags/v0.0.2") == git.head(stub)
