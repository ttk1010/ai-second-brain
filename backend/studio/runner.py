"""Execute a validated job with the existing pipeline.

This module only routes: every note is still produced by ``KnowledgePipeline``,
``NoteReviser``, ``InboxWorker`` or the linker, so a note made from ASB Studio is
the same as one made from the CLI.
"""

import os
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import date
from pathlib import Path

from backend.config import Settings
from backend.image.budget import BudgetedImageProvider
from backend.inbox.worker import InboxWorker
from backend.linker.index import VaultIndex
from backend.linker.related import RelatedLink, update_related_section
from backend.services import KnowledgePipeline
from backend.services.pipeline import PipelineResult
from backend.services.reviser import NoteReviser
from backend.storage.paths import INBOX_FOLDER
from backend.studio.job import (
    CheckJob,
    DigestJob,
    GenerateJob,
    InboxJob,
    LinksJob,
    ReviseJob,
)

AnyJob = GenerateJob | ReviseJob | InboxJob | DigestJob | LinksJob | CheckJob


@dataclass
class JobResult:
    """What happened, in a form the app can show."""

    status: str  # done | exists | unsupported | failed
    message: str
    note: str = ""  # Vault-relative path of the note concerned
    images: int = 0  # billable illustration requests made
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class JobRunner:
    """Runs jobs. Builders are injected so tests need no API or network."""

    settings: Settings
    budget: BudgetedImageProvider | None
    pipeline: Callable[[], KnowledgePipeline]
    reviser: Callable[[], NoteReviser]

    def run(self, job: AnyJob) -> JobResult:
        if isinstance(job, GenerateJob):
            result = self._generate(job)
        elif isinstance(job, ReviseJob):
            result = self._revise(job)
        elif isinstance(job, InboxJob):
            result = self._inbox()
        elif isinstance(job, DigestJob):
            result = self._digest(job)
        elif isinstance(job, LinksJob):
            result = self._links(job)
        else:
            result = self._check()
        result.images = self.budget.calls if self.budget is not None else 0
        return result

    def _generate(self, job: GenerateJob) -> JobResult:
        pipeline = self.pipeline()
        if job.captured_text:
            outcome = pipeline.run_captured(
                job.input,
                job.captured_text,
                title=job.captured_title,
                overwrite=job.overwrite,
                guidance=job.guidance,
                pages=job.pages,
            )
        else:
            raw = job.input
            if job.compare and not raw.lower().startswith("compare:"):
                raw = f"compare: {raw}"
            outcome = pipeline.run(
                raw, overwrite=job.overwrite, guidance=job.guidance, pages=job.pages
            )
        return self._from_pipeline(outcome, wants_image=job.max_images > 0)

    def _digest(self, job: DigestJob) -> JobResult:
        period = job.month or date.today().strftime("%Y-%m")
        outcome = self.pipeline().run_digest(period, overwrite=job.overwrite)
        return self._from_pipeline(outcome, wants_image=job.max_images > 0)

    def _from_pipeline(self, outcome: PipelineResult, *, wants_image: bool) -> JobResult:
        status = "done" if outcome.status == "created" else outcome.status
        result = JobResult(status, outcome.message, note=self._relative(outcome.path))
        ko = outcome.knowledge_object
        # The pipeline keeps the note when the illustration fails (ADR 0003);
        # say so instead of reporting a plain success.
        if ko is not None and wants_image and not ko.illustration_refs():
            result.warnings.append("illustration_failed")
        return result

    def _revise(self, job: ReviseJob) -> JobResult:
        if job.target == "illustration":
            outcome = self.reviser().revise(job.note, job.instruction, illustration=True)
        else:
            outcome = self.reviser().revise(job.note, job.instruction, section=job.target)
        status = {"revised": "done", "not_found": "failed"}.get(outcome.status, outcome.status)
        return JobResult(status, outcome.message, note=self._relative(outcome.path))

    def _inbox(self) -> JobResult:
        summary = InboxWorker(
            self.pipeline(), self.settings.vault_path / INBOX_FOLDER
        ).process_all()
        return JobResult(
            "done" if summary.failed == 0 else "failed",
            f"created {summary.created}, existing {summary.skipped}, "
            f"unsupported {summary.unsupported}, failed {summary.failed}",
        )

    def _links(self, job: LinksJob) -> JobResult:
        """Apply links, accepting only notes that exist (never a dangling link)."""
        vault = self.settings.vault_path
        by_name = {note.name: note for note in VaultIndex.build(vault).notes}
        changed = 0
        warnings: list[str] = []
        for item in job.items:
            target = by_name.get(item.note)
            if target is None:
                warnings.append(f"unknown note: {item.note}")
                continue
            links = []
            for value in item.links:
                link = self._parse_link(value, by_name)
                if link is None or link.title == item.note:
                    warnings.append(f"skipped link: {item.note} -> {value}")
                else:
                    links.append(link)
            if not links:
                continue
            path = vault / target.path
            original = path.read_text(encoding="utf-8")
            updated = update_related_section(original, links)
            if updated != original:
                path.write_text(updated, encoding="utf-8")
                changed += 1
        return JobResult("done", f"updated {changed} notes", warnings=warnings)

    @staticmethod
    def _parse_link(value: str, names: dict) -> RelatedLink | None:
        """Read ``Name`` or ``Name:relationship`` against the names that exist."""
        if value in names:
            return RelatedLink(title=value)
        link = RelatedLink.parse(value)
        return link if link.title in names else None

    def _check(self) -> JobResult:
        notes = len(VaultIndex.build(self.settings.vault_path).notes)
        if not os.environ.get("OPENAI_API_KEY"):
            return JobResult("failed", "missing_openai_key")
        return JobResult("done", f"ready ({notes} notes)")

    def _relative(self, path: Path | None) -> str:
        return path.relative_to(self.settings.vault_path).as_posix() if path is not None else ""
