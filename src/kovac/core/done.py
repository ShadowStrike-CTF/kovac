# © 2026 Strategos Pty Ltd. All rights reserved.
# Aut Viam Inveniam Aut Faciam
"""``kovac done``: record that a person did a pending step.

The registry entry is the only thing that changes: the step leaves the pending
list and is added to ``confirmed_by_hand``, which says that a person confirmed
it. kovac did not check it, and nothing here says that it did. No file is
written, no git command runs and no network call is made.
"""

from __future__ import annotations

from kovac.core import handover
from kovac.core.errors import error
from kovac.core.models import PublicText, StubRecord
from kovac.core.new import pending_word
from kovac.core.registry import Registry
from kovac.core.update import released_error
from kovac.core.workflow import Prompter

PROMPT_DONE = "Did you {word} for {slug}? [y/N]: "
NOT_PENDING = '{slug} has no pending step "{step}".'
RECORDED = "Recorded: {word} ({slug}), confirmed by you on {date}."


def _still_pending(record: StubRecord) -> tuple[str, ...]:
    """The steps the person can name instead, each with its key, since the key is what they type."""
    if not record.pending:
        return (f"  {record.display_name or record.slug} ({record.slug}): no steps still to do.",)
    return tuple(f"  {key}: {pending_word(key)}" for key in record.pending)


def run_done(slug: str, step: str, registry: Registry, prompter: Prompter, *, at_terminal: bool, now: str) -> str:
    """Ask, then record. Returns the line to show. Only a person's own yes changes anything."""
    record = registry.get(slug)
    if record is None:
        raise error("list_not_registered", slug=slug)
    if record.public_text == PublicText.RELEASED:
        raise released_error(record)
    if step not in record.pending:
        raise error("rule_refused", reason=NOT_PENDING.format(slug=slug, step=step), details=_still_pending(record))
    if not at_terminal:
        raise error("done_no_terminal")
    word = pending_word(step)
    if not prompter.confirm(PROMPT_DONE.format(word=word, slug=slug)):
        raise error("aborted")
    record.pending = [key for key in record.pending if key != step]
    record.confirmed_by_hand = [*(record.confirmed_by_hand or []), {"step": step, "on": now}]
    record.updated_at = now
    registry.upsert(record)
    return RECORDED.format(word=word, slug=slug, date=handover.date_shown(now))
