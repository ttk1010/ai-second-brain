"""The relay script: request results, and what the app still needs from the vault."""

import hashlib
import importlib.util
import json
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[2] / "scripts" / "studio_relay.py"
spec = importlib.util.spec_from_file_location("studio_relay", SCRIPT)
relay = importlib.util.module_from_spec(spec)
spec.loader.exec_module(relay)
KEY = hashlib.sha1(b"abcdef0123456789").hexdigest()[:10]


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
    note = writes[KEY]
    assert (note["data"]["title"], note["data"]["folder"]) == ("検索拡張生成", "01 Concepts")
    assert note["version"] is None
    assert list(uploads.values()) == ["Images/RAG.png"]
    assert len(writes) == 1 and gone == []  # the Inbox is not shown as a note


def test_unchanged_notes_are_not_written_again(vault):
    writes, _, _ = relay.plan_export(relay.read_notes(vault), {})
    data = writes[KEY]["data"]
    data["images"][0]["asset"] = "asset1"
    known = {
        KEY: {"id": KEY, "version": 4, "data": data},
        "deleted": {"id": "deleted", "version": 2, "data": {"images": []}},
    }
    writes, uploads, gone = relay.plan_export(relay.read_notes(vault), known)
    assert (writes, uploads) == ({}, {})
    assert gone == [{"id": "deleted", "version": 2}]

    (vault / "Images/RAG.png").write_bytes(b"redrawn")
    writes, uploads, _ = relay.plan_export(relay.read_notes(vault), known)
    assert writes[KEY]["version"] == 4
    assert list(uploads.values()) == ["Images/RAG.png"]


def test_request_is_copied_from_saved_output_without_retyping(tmp_path):
    saved, out = tmp_path / "saved.txt", tmp_path / "job.json"
    row = {"data": {"status": "queued", "request": {"id": "a1", "kind": "sync"}}}
    saved.write_text(f"<untrusted>\n{json.dumps(row)}\n</untrusted>", encoding="utf-8")
    assert relay.take_job(saved, "a1", out) == {"kind": "sync", "status": "queued"}
    assert json.loads(out.read_text(encoding="utf-8")) == {"id": "a1", "kind": "sync"}
    with pytest.raises(RuntimeError):
        relay.take_job(saved, "other", out)


def test_attach_reports_images_that_were_not_uploaded(tmp_path):
    image = {"ref": "Images/a.png", "sha": "s1", "asset": ""}
    writes = {KEY: {"data": {"images": [image]}, "version": 3}}
    plan = {"writes": writes, "delete": [], "names": {"1.webp": "s1"}}
    (tmp_path / "docs").mkdir()
    (tmp_path / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
    assert relay.attach(tmp_path, None)["missing_images"] == ["Images/a.png"]

    uploads = tmp_path / "uploads.json"
    uploads.write_text('{"1.webp": "asset1"}', encoding="utf-8")
    result = relay.attach(tmp_path, uploads)
    entry = result["batches"][0][0]
    assert (result["missing_images"], entry["path"], entry["ifVersion"]) == ([], f"notes/{KEY}", 3)
    assert '"asset1"' in Path(entry["file_path"]).read_text(encoding="utf-8")
