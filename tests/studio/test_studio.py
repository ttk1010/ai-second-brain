"""ASB Studio jobs: validated up front, routed to the engine, capped on images."""

import json
from pathlib import Path

import pytest
from pydantic import TypeAdapter, ValidationError

from backend.config import Settings
from backend.image.base import ImageError, ImageProvider
from backend.image.budget import BudgetedImageProvider
from backend.models.enums import AspectRatio, ImageQuality
from backend.services import NoteReviser
from backend.services.pipeline import PipelineResult
from backend.storage import VaultWriter
from backend.studio import cli
from backend.studio.job import Job
from backend.studio.runner import JobRunner
from tests.conftest import MockLLMProvider

NOTE = """---
title: "{name}"
source_type: concept
source: "{name}"
---

# {name}

## Summary

old

## Illustration

![[Images/{name}.png]]

## Related Notes

- (none)

## References

- x
"""


def parse(**data):
    return TypeAdapter(Job).validate_python({"id": "t1", **data})


class FakeImages(ImageProvider):
    def generate(self, prompt, *, output_path, **_):
        output_path.write_bytes(b"new")
        return output_path


class FakePipeline:
    def __init__(self, result):
        self.result = result
        self.calls = []

    def run(self, raw, **options):
        self.calls.append(("run", raw, options))
        return self.result

    def run_captured(self, url, text, **options):
        self.calls.append(("captured", url, text, options))
        return self.result


@pytest.fixture
def vault(tmp_path: Path) -> Path:
    folder = tmp_path / "01 Concepts"
    folder.mkdir()
    (tmp_path / "Images").mkdir()
    for name in ("RAG", "LLM", "比較- A・B"):
        (folder / f"{name}.md").write_text(NOTE.format(name=name), encoding="utf-8")
        (tmp_path / "Images" / f"{name}.png").write_bytes(b"old")
    return tmp_path


def runner(vault, *, pipeline=None, llm="new text", limit=1):
    budget = BudgetedImageProvider(FakeImages(), limit) if limit else None
    return JobRunner(
        settings=Settings(vault_path=vault),
        budget=budget,
        pipeline=lambda: pipeline,
        reviser=lambda: NoteReviser(
            VaultWriter(vault), MockLLMProvider(llm), vault, image_provider=budget
        ),
    )


@pytest.mark.parametrize(
    "data",
    [
        {"kind": "generate", "input": ""},
        {"kind": "generate", "input": "x", "pages": 3},  # would exceed max_images=1
        {"kind": "generate", "input": "x", "max_images": 99},
        {"kind": "generate", "input": "not a url", "captured_text": "body"},
        {"kind": "generate", "input": "x", "shell": "rm"},
        {"kind": "revise", "note": "RAG", "instruction": "x", "target": "tags"},
        {"kind": "digest", "month": "August"},
        {"kind": "unknown"},
        {"kind": "check", "id": "../x"},
    ],
)
def test_bad_requests_are_refused_before_running(data):
    with pytest.raises(ValidationError):
        parse(**data)


def test_generate_passes_the_agreed_brief_to_the_engine(vault):
    pipeline = FakePipeline(PipelineResult("exists", "there", path=vault / "01 Concepts/RAG.md"))
    job = parse(
        kind="generate", input="A, B", compare=True, guidance="図は3枚", pages=2, max_images=2
    )
    result = runner(vault, pipeline=pipeline).run(job)
    assert pipeline.calls == [
        ("run", "compare: A, B", {"overwrite": False, "guidance": "図は3枚", "pages": 2})
    ]
    assert (result.status, result.note, result.images) == ("exists", "01 Concepts/RAG.md", 0)


def test_pasted_article_text_skips_fetching(vault):
    pipeline = FakePipeline(PipelineResult("unsupported", "no"))
    runner(vault, pipeline=pipeline).run(
        parse(kind="generate", input="https://example.com/a", captured_text="本文")
    )
    assert pipeline.calls[0][:3] == ("captured", "https://example.com/a", "本文")


def test_revise_section_costs_no_image(vault):
    result = runner(vault).run(
        parse(kind="revise", note="RAG", instruction="易しく", target="summary")
    )
    assert (result.status, result.images) == ("done", 0)
    assert "new text" in (vault / "01 Concepts/RAG.md").read_text(encoding="utf-8")


def test_revise_illustration_counts_the_image(vault):
    result = runner(vault).run(
        parse(kind="revise", note="RAG", instruction="白背景", target="illustration")
    )
    assert (result.status, result.images) == ("done", 1)
    assert (vault / "Images/RAG.png").read_bytes() == b"new"


def test_revising_a_missing_note_is_a_failure(vault):
    result = runner(vault).run(parse(kind="revise", note="nope", instruction="x", target="summary"))
    assert result.status == "failed"


def test_budget_refuses_the_call_beyond_the_limit(tmp_path):
    budget = BudgetedImageProvider(FakeImages(), 1)
    options = {
        "aspect_ratio": AspectRatio.WIDE,
        "quality": ImageQuality.MEDIUM,
        "output_path": tmp_path / "a.png",
    }
    budget.generate("p", **options)
    with pytest.raises(ImageError):
        budget.generate("p", **options)
    assert budget.calls == 1


def test_links_only_reach_existing_notes(vault):
    job = parse(
        kind="links",
        items=[
            {"note": "RAG", "links": ["LLM:prerequisite", "比較- A・B", "Ghost", "RAG"]},
            {"note": "Ghost", "links": ["LLM"]},
        ],
    )
    result = runner(vault).run(job)
    text = (vault / "01 Concepts/RAG.md").read_text(encoding="utf-8")
    assert "- [[LLM]] — prerequisite\n- [[比較- A・B]]\n" in text
    assert "Ghost" not in text and "[[RAG]]" not in text
    assert result.message == "updated 1 notes" and len(result.warnings) == 3


def test_links_that_are_all_invalid_leave_the_note_alone(vault):
    before = (vault / "01 Concepts/RAG.md").read_text(encoding="utf-8")
    runner(vault).run(parse(kind="links", items=[{"note": "RAG", "links": ["Ghost"]}]))
    assert (vault / "01 Concepts/RAG.md").read_text(encoding="utf-8") == before


def test_cli_reports_a_result_line(vault, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli, "load_dotenv", lambda: None)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    config = tmp_path / "settings.toml"
    config.write_text(f'vault_path = "{vault}"\n', encoding="utf-8")
    job = tmp_path / "job.json"
    job.write_text('{"id": "c1", "kind": "generate", "input": "RAG"}', encoding="utf-8")
    assert cli.main([str(job), "--config", str(config)]) == 1
    line = capsys.readouterr().out.strip().splitlines()[-1]
    assert line.startswith("ASB_RESULT ")
    assert json.loads(line.removeprefix("ASB_RESULT "))["message"] == "missing_openai_key"

    monkeypatch.setenv("OPENAI_API_KEY", "dummy")
    assert cli.main([str(job), "--config", str(config)]) == 0


def test_cli_reports_an_unreadable_request(tmp_path, capsys):
    job = tmp_path / "job.json"
    job.write_text("{}", encoding="utf-8")
    assert cli.main([str(job)]) == 1
    assert '"status": "failed"' in capsys.readouterr().out
