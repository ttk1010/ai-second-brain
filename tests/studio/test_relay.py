"""The relay script: request results, and what the app still needs from the vault."""

import importlib.util
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[2] / "scripts" / "studio_relay.py"
spec = importlib.util.spec_from_file_location("studio_relay", SCRIPT)
relay = importlib.util.module_from_spec(spec)
spec.loader.exec_module(relay)


@pytest.fixture
def vault(tmp_path):
    (tmp_path / "01 Concepts").mkdir()
    (tmp_path / "00 Inbox").mkdir()
    (tmp_path / "Images").mkdir()
    (tmp_path / "Images/RAG.png").write_bytes(b"png")
    (tmp_path / "00 Inbox/todo.md").write_text("later", encoding="utf-8")
    (tmp_path / "01 Concepts/RAG.md").write_text(
        '---\nid: abcdef0123456789\ntitle: "検索拡張生成"\ntags:\n  - LLM\n---\n\n'
        "# RAG\n\n![[Images/RAG.png]]\n",
        encoding="utf-8",
    )
    return tmp_path


def test_result_is_the_reported_line_not_the_command_echo():
    log = (
        "2026-12-30T00:00:00.1Z echo ASB_RESULT {json}\n"
        '2026-12-30T00:00:01.1Z ASB_RESULT {"status": "done", "message": "ok"}\n'
    )
    assert relay.parse_result(log) == {"status": "done", "message": "ok"}
    assert relay.parse_result("nothing") is None


def test_first_export_uploads_and_writes_every_note(vault):
    writes, uploads, gone = relay.plan_export(relay.read_notes(vault), {})
    note = writes["abcdef0123456789"]
    assert (note["data"]["title"], note["data"]["folder"]) == ("検索拡張生成", "01 Concepts")
    assert note["version"] is None
    assert list(uploads.values()) == ["Images/RAG.png"]
    assert len(writes) == 1 and gone == []  # the Inbox is not shown as a note


def test_unchanged_notes_are_not_written_again(vault):
    writes, _, _ = relay.plan_export(relay.read_notes(vault), {})
    data = writes["abcdef0123456789"]["data"]
    data["images"][0]["asset"] = "asset1"
    known = {
        "abcdef0123456789": {"id": "abcdef0123456789", "version": 4, "data": data},
        "deleted": {"id": "deleted", "version": 2, "data": {"images": []}},
    }
    writes, uploads, gone = relay.plan_export(relay.read_notes(vault), known)
    assert (writes, uploads) == ({}, {})
    assert gone == [{"id": "deleted", "version": 2}]

    (vault / "Images/RAG.png").write_bytes(b"redrawn")
    writes, uploads, _ = relay.plan_export(relay.read_notes(vault), known)
    assert writes["abcdef0123456789"]["version"] == 4
    assert list(uploads.values()) == ["Images/RAG.png"]
