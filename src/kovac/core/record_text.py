# © 2026 Strategos Pty Ltd. All rights reserved.
# Aut Viam Inveniam Aut Faciam
"""``kovac record-text``: record a released tool's public sentence in the registry.

The sentence is set by hand by the tool's own release; kovac only writes down
what was published. This command changes the registry and writes a handover
guide, and nothing else: it reads and writes no file in any repository, makes
no commit, runs no git command and makes no network call.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from kovac import __version__
from kovac.core import handover, validate
from kovac.core.errors import ExitCode, KovacError, error
from kovac.core.handover import Done, Handover, LeftStep
from kovac.core.models import HistoryEntry, PublicText, RunStatus

COMMAND = "record-text"
PROMPT_R1 = "Public sentence for {display}, exactly as published, suffix included: "
PROMPT_C3 = (
    "{display} — is this tool recorded as released? A public sentence is recorded only for a "
    "released tool. [y/N]: "
)
PROMPT_C4 = "Record this sentence for {display}? kovac will not change any file. [y/N]: "
C3_REFUSED = (
    "Public sentences are recorded only for a released tool. Keep it walled, or confirm that "
    "{display} is recorded as released."
)


@dataclass
class RecordOptions:
    slug: str
    sentence: str | None = None
    confirm_released: bool = False
    yes: bool = False
    no_input: bool = False
    dry_run: bool = False
    handover_dir: Path = Path(".")


@dataclass
class RecordOutcome:
    status: RunStatus | None
    exit_code: int
    lines: list[str] = field(default_factory=list)
    error: KovacError | None = None
    progress: list[str] = field(default_factory=list)
    guide_path: Path | None = None
    guide_text: str = ""
    guide_unwritten: str | None = None


def run_record_text(opts: RecordOptions, ctx) -> RecordOutcome:
    record = ctx.registry.get(opts.slug)
    if record is None:
        raise error("record_not_registered", slug=opts.slug)
    display = record.display_name
    suffix = ctx.rules.tier(record.tier).suffix

    def check(raw: str):
        return validate.sentence(raw, record.tier, suffix, markers=ctx.markers)

    if opts.sentence is not None:
        result = check(opts.sentence)
        if not result.ok:
            if opts.no_input:
                validate.require(result, "Sentence")
            ctx.reporter.info(f"  ✘ {result.error}")
            sentence = _ask(ctx, PROMPT_R1.format(display=display), check)
        else:
            sentence = result.value
    elif opts.no_input:
        raise error("missing_field", field="Sentence", flag="--sentence")
    else:
        sentence = _ask(ctx, PROMPT_R1.format(display=display), check)
    sentence = unicodedata.normalize("NFC", sentence).strip()

    if not opts.confirm_released:
        if opts.no_input or not ctx.prompter.confirm(PROMPT_C3.format(display=display)):
            raise error("rule_refused", reason=C3_REFUSED.format(display=display))

    ctx.reporter.info(f"Registry change for {opts.slug}:")
    ctx.reporter.info(f"  public_text  : {record.public_text} → {PublicText.RELEASED}")
    ctx.reporter.info(f"  released_text: {record.released_text or '(none)'} → {sentence}")
    if opts.dry_run:
        return RecordOutcome(None, int(ExitCode.OK), ["Dry run: nothing was written."])
    if not opts.yes:
        if opts.no_input or not ctx.prompter.confirm(PROMPT_C4.format(display=display)):
            raise error("aborted")

    now = ctx.now()
    record.public_text = str(PublicText.RELEASED)
    record.released_text = sentence
    record.updated_at = now
    record.history = list(record.history) + [
        HistoryEntry("record-text", now, record.version, ["released_text"], None, None, __version__)
    ]
    ctx.registry.upsert(record)

    when = handover.sydney_time(ctx.clock())
    guide = Handover(
        command=COMMAND, status=RunStatus.RECORDED, display=display, slug=opts.slug, version=record.version,
        template_version=record.template_version or "unknown", kovac_version=__version__, when=when,
        shell=ctx.config.get("handover_shell"),
        done=[Done("Record in registry", f"{ctx.registry.path} entry {opts.slug}: public_text released, "
                                         f"released_text recorded, history record-text at {now}")],
        files=[],
        checks=[
            f"Sentence check: 3–200 characters, no quotes, backslashes or control characters, ends with "
            f'"{suffix}", no internal-only text → passed',
            "Released confirmation: given",
            "Stub files: not read and not changed; no commit, no git command and no network call",
        ],
        left=[LeftStep(
            "Compare the published sentence",
            "kovac recorded the sentence as typed; check it against what PyPI shows.",
            (f"# In a browser: https://pypi.org/project/{opts.slug}/",),
            f"the summary line reads exactly: {sentence}",
            "The two are identical, character for character.",
        )],
        stops=["The published summary differs from the recorded sentence → stop, record the published text again."],
        report_back=f"Send back the PyPI summary of {opts.slug} if it differs from the recorded sentence.",
        no_files_note="record-text reads no stub files, so none are listed.",
    )
    text = handover.scrub(handover.render(guide), [ctx.env.get("GITHUB_TOKEN", "")], ctx.markers)
    outcome = RecordOutcome(
        RunStatus.RECORDED, int(ExitCode.OK),
        [f"kovac — recorded the released sentence for {display} ({opts.slug}).",
         f"  Registry: {ctx.registry.path} updated"],
    )
    path = handover.guide_path(opts.handover_dir, opts.slug, COMMAND, when)
    reason = handover.write(path, text)
    outcome.guide_text = text
    if reason is None:
        outcome.guide_path = path
    else:
        outcome.guide_unwritten = reason
    return outcome


def _ask(ctx, prompt: str, check) -> str:
    while True:
        result = check(ctx.prompter.ask(prompt))
        if result.ok:
            return result.value
        ctx.reporter.info(f"  ✘ {result.error}")
