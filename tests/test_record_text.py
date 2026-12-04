# © 2026 Strategos Pty Ltd. All rights reserved.
# Aut Viam Inveniam Aut Faciam
"""``kovac record-text``: the registry only, nothing else."""

from __future__ import annotations

import ast
import hashlib
from pathlib import Path

import pytest
from fakes import MADE_UP_MARKER, FakeHttp
from test_new import run, stub_dir
from test_update import LATER, handover_files, make_stub, registry, update

from kovac.core import record_text
from kovac.core.git import GitRunner

SENTENCE = "Example sentence for testing only. by Strategos."


def record(argv, env, answers=(), http=None):
    http = http if http is not None else FakeHttp()
    result = run(["record-text", "exampletool", *argv], env, http, answers=answers, clock=lambda: LATER)
    return (*result, http)


def _tree(stub: Path) -> dict[str, str]:
    return {p.relative_to(stub).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in stub.rglob("*") if p.is_file()}


def test_br14_records_and_touches_nothing_else(env):
    stub = make_stub(env)
    git = GitRunner(env)
    head, tree = git.head(stub), _tree(stub)
    code, out, err, _, http = record(["-s", f"  {SENTENCE}  ", "--confirm-released", "-y"], env)
    assert code == 0, err
    entry = registry(env).get("exampletool")
    assert (entry.public_text, entry.released_text, entry.version) == ("released", SENTENCE, "0.0.1")
    last = entry.history[-1]
    assert (last.action, last.changed, last.commit, last.tag, last.version) == ("record-text", ["released_text"], None, None, "0.0.1")
    assert _tree(stub) == tree and git.head(stub) == head and git.changed_files(stub) == []
    assert http.calls == []
    assert out.rstrip("\n").split("\n")[-3:-1] == [
        "kovac — recorded the released sentence for Example Tool (exampletool).",
        f"  Registry: {registry(env).path} updated",
    ]
    [guide] = handover_files(env, "exampletool.record-text.*.md")
    text = guide.read_text(encoding="utf-8")
    assert text.startswith("# Example Tool stub — handover (record-text, RECORDED)")
    assert "Stub files: not read and not changed; no commit, no git command and no network call" in text
    assert "| (none) | record-text reads no stub files, so none are listed. |" in text
    assert "No stub files are on disk." not in text


def test_br14_works_without_git_on_path(env):
    make_stub(env)
    env["PATH"] = str(Path(env["KOVAC_HOME"]) / "no-git-here")
    code, _, err, _, _ = record(["-s", SENTENCE, "--confirm-released", "-y"], env)
    assert code == 0, err


def test_br14_nfc_and_full_stops_untouched(env):
    make_stub(env, display="Example Tool")
    decomposed = "Exámple sentence... by Strategos."
    code, _, err, _, _ = record(["-s", decomposed, "--confirm-released", "-y"], env)
    assert code == 0, err
    assert registry(env).get("exampletool").released_text == "Exámple sentence... by Strategos."


def test_yes_does_not_confirm_released(env):
    make_stub(env)
    code, _, err, prompter, _ = record(["-s", SENTENCE, "-y"], env, answers=[False])
    assert code == 3
    assert prompter.prompts == [
        "Example Tool — is this tool recorded as released? A public sentence is recorded only for a released tool. [y/N]: "
    ]
    assert err == (
        "kovac: error: Public sentences are recorded only for a released tool. Keep it walled, "
        "or confirm that Example Tool is recorded as released.\n"
    )
    assert registry(env).get("exampletool").public_text == "reserved"


def test_no_input_without_confirm_released_exit_3(env):
    make_stub(env)
    code, _, err, _, _ = record(["-s", SENTENCE, "--no-input", "-y"], env)
    assert code == 3 and "Public sentences are recorded only for a released tool." in err


def test_no_input_without_sentence_exit_3(env):
    make_stub(env)
    code, _, err, _, _ = record(["--confirm-released", "--no-input", "-y"], env)
    assert code == 3
    assert err == "kovac: error: Sentence is required (missing flag --sentence and --no-input is set).\n"


@pytest.mark.parametrize(
    ("sentence", "message"),
    [("Example sentence. by ShadowStrike.", 'A Tier 2 sentence ends with "by Strategos.". Check the published text.'),
     ('Say "hi". by Strategos.', "The sentence cannot contain quotes, backslashes or control characters."),
     ("ab", "The sentence must be 3–200 characters.")],
)
def test_f8_refusals_exit_3(env, sentence, message):
    make_stub(env)
    code, _, err, _, _ = record(["-s", sentence, "--confirm-released", "--no-input", "-y"], env)
    assert code == 3 and err == f"kovac: error: Sentence: {message}\n"


@pytest.mark.parametrize("variant", [MADE_UP_MARKER.upper(), MADE_UP_MARKER.replace(" ", "   ")])
def test_mk_sentence_with_internal_text_exit_3_no_echo(env, variant):
    make_stub(env)
    code, _, err, _, _ = record(["-s", f"{variant} tool. by Strategos.", "--confirm-released", "--no-input", "-y"], env)
    assert code == 3
    assert err == "kovac: error: Sentence: The sentence contains internal-only text that must not be published.\n"
    assert registry(env).get("exampletool").released_text is None


def test_wizard_prompts_and_reask(env):
    make_stub(env)
    code, out, err, prompter, _ = record([], env, answers=["by Strategos", SENTENCE, True, True])
    assert code == 0, err
    assert prompter.prompts == [
        "Public sentence for Example Tool, exactly as published, suffix included: ",
        "Public sentence for Example Tool, exactly as published, suffix included: ",
        "Example Tool — is this tool recorded as released? A public sentence is recorded only for a released tool. [y/N]: ",
        "Record this sentence for Example Tool? kovac will not change any file. [y/N]: ",
    ]
    assert '  ✘ A Tier 2 sentence ends with "by Strategos.". Check the published text.' in out


def test_c4_declined_130(env):
    make_stub(env)
    code, _, _, _, _ = record(["-s", SENTENCE, "--confirm-released"], env, answers=[False])
    assert code == 130 and registry(env).get("exampletool").public_text == "reserved"


def test_not_registered_exit_12(env):
    code, _, err, _, _ = record(["-s", SENTENCE, "--confirm-released", "-y"], env)
    assert code == 12
    assert err == (
        'kovac: error: "exampletool" is not in kovac\'s registry.\n'
        '  hint: A stub made before kovac must be adopted first: run "kovac adopt exampletool".\n'
    )


def test_mk_missing_marker_list_exit_14(env):
    make_stub(env)
    (Path(env["KOVAC_HOME"]) / "internal_markers.txt").unlink()
    code, _, err, _, _ = record(["-s", SENTENCE, "--confirm-released", "-y"], env)
    assert code == 14 and "internal-marker list" in err


def test_dry_run_writes_nothing(env):
    make_stub(env)
    before = registry(env).path.read_bytes()
    guides = handover_files(env, "*.md")
    code, out, _, _, _ = record(["-s", SENTENCE, "--confirm-released", "-n"], env)
    assert code == 0
    assert f"  released_text: (none) → {SENTENCE}" in out
    assert registry(env).path.read_bytes() == before and handover_files(env, "*.md") == guides


def test_second_run_replaces_and_adds_history(env):
    make_stub(env)
    assert record(["-s", SENTENCE, "--confirm-released", "-y"], env)[0] == 0
    other = "Another example sentence. by Strategos."
    assert record(["-s", other, "--confirm-released", "-y"], env)[0] == 0
    entry = registry(env).get("exampletool")
    assert entry.released_text == other
    assert [h.action for h in entry.history] == ["new", "record-text", "record-text"]


def test_update_refuses_a_recorded_tool(env):
    make_stub(env)
    assert record(["-s", SENTENCE, "--confirm-released", "-y"], env)[0] == 0
    code, _, err, _ = update(["-x", "walled", "-y"], env)
    assert code == 16 and "Example Tool is released." in err
    assert stub_dir(env).exists()


def test_module_imports_no_git_http_github_or_pypi():
    tree = ast.parse(Path(record_text.__file__).read_text(encoding="utf-8"))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            imported.add(node.module or "")
            imported |= {f"{node.module}.{alias.name}" for alias in node.names}
    forbidden = ("kovac.core.git", "kovac.core.http", "kovac.core.github", "kovac.core.pypi", "subprocess", "urllib")
    assert not [name for name in imported if name.startswith(forbidden)]
