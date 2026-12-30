"""Carry ASB Studio requests to GitHub Actions and notes back to the app (ADR 0017).

Used by the asb-studio skill inside a Claude Code cloud session. Standard library
only, except ``export``, which needs Pillow to shrink illustrations:

    python3 scripts/studio_relay.py job saved.txt --id abc123 --out job.json
    python3 scripts/studio_relay.py submit job.json --vault ../asb-vault
    python3 scripts/studio_relay.py wait <sha> --vault ../asb-vault
    uv run --no-project --with pillow --with pyyaml \
        python scripts/studio_relay.py export --vault ../asb-vault --known known.jsonl --out out
    python3 scripts/studio_relay.py attach --out out --uploads uploads.json

No OpenAI key is needed or read here.
"""

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

WORKFLOW = ".github/workflows/asb-studio.yml"
# Used while it exists, then main (the branch is deleted once merged).
WORKFLOW_BRANCH = "claude/relaxed-einstein-xfwwbv"
MARKER = "ASB_RESULT "
NOTE_FOLDERS = re.compile(r"^\d\d [^/]+/[^/]+\.md$")
EMBED = re.compile(r"!\[\[([^\]|]+)[^\]]*\]\]")
IMAGE_WIDTH = 1536


def git(vault: Path, *args: str, env: dict | None = None, data: str | None = None) -> str:
    done = subprocess.run(
        ["git", "-c", "core.quotepath=off", *args],
        cwd=vault,
        input=data,
        text=True,
        capture_output=True,
        env={**os.environ, **(env or {})},
    )
    if done.returncode:
        raise RuntimeError(f"git {args[0]} failed: {done.stderr.strip()}")
    return done.stdout.strip()


def gh(path: str, *args: str) -> str:
    done = subprocess.run(["gh", "api", path, *args], text=True, capture_output=True)
    if done.returncode:
        raise RuntimeError(f"gh api {path} failed: {done.stderr.strip()[:300]}")
    return done.stdout


# --- submit ---------------------------------------------------------------


def take_job(saved: Path, job_id: str, out: Path) -> dict:
    """Copy one request from saved ``db_get`` output to ``out``.

    The request never has to pass through the assistant: its text is data.
    """
    for row in json_lines(saved):
        data = row.get("data", row)
        request = data.get("request") if isinstance(data, dict) else None
        if isinstance(request, dict) and request.get("id") == job_id:
            out.write_text(json.dumps(request, ensure_ascii=False), encoding="utf-8")
            return {"kind": request.get("kind"), "status": data.get("status")}
    raise RuntimeError(f"request {job_id} is not in {saved}")


def submit(vault: Path, job_file: Path, timeout: int) -> dict:
    """Push one request, wait for its run, and return the reported result."""
    job = json.loads(job_file.read_text(encoding="utf-8"))
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", str(job.get("id", ""))):
        raise RuntimeError("the job needs an id of letters, digits, - or _")
    branch = f"claude/asb-job-{job['id']}"
    if git(vault, "ls-remote", "origin", f"refs/heads/{branch}"):
        raise RuntimeError(f"request {job['id']} is already running")

    sha = _push_request(vault, branch, json.dumps(job, ensure_ascii=False, indent=1))
    print(f"submitted {branch} ({sha[:8]})", file=sys.stderr)
    return wait(vault, sha, timeout)


def wait(vault: Path, sha: str, timeout: int) -> dict:
    """Return the result of a pushed request, or ``running`` when time is up."""
    repo = re.sub(
        r"^.*github\.com[/:]|^.*/git/|\.git$", "", git(vault, "remote", "get-url", "origin")
    )
    run = _wait(repo, sha, timeout)
    if run is None:
        return {"status": "running", "sha": sha}
    jobs = json.loads(gh(f"repos/{repo}/actions/runs/{run['id']}/jobs"))["jobs"]
    log = gh(f"repos/{repo}/actions/jobs/{jobs[0]['id']}/logs") if jobs else ""
    result = parse_result(log)
    if result is None:
        step = next((s["name"] for s in jobs[0]["steps"] if s["conclusion"] == "failure"), "?")
        result = {"status": "failed", "message": f"stopped at: {step}", "images": 0}
    elif result["status"] == "done" and run["conclusion"] != "success":
        result |= {"status": "failed", "message": "the note was made but could not be saved"}
    return result | {"run_url": run["html_url"]}


def _push_request(vault: Path, branch: str, body: str) -> str:
    """Commit the request on top of the workflow without touching the checkout."""
    base = ""
    for name in (WORKFLOW_BRANCH, "main"):
        try:
            git(vault, "fetch", "-q", "--depth", "1", "origin", name)
            base = git(vault, "rev-parse", "FETCH_HEAD")
            git(vault, "cat-file", "-e", f"{base}:{WORKFLOW}")
            break
        except RuntimeError:
            base = ""
    if not base:
        raise RuntimeError(f"{WORKFLOW} is not in the vault repository")
    with tempfile.TemporaryDirectory() as tmp:
        env = {"GIT_INDEX_FILE": f"{tmp}/index"}
        for who in ("AUTHOR", "COMMITTER"):
            env |= {
                f"GIT_{who}_NAME": "asb-studio",
                f"GIT_{who}_EMAIL": "asb-studio@users.noreply.github.com",
            }
        git(vault, "read-tree", base, env=env)
        blob = git(vault, "hash-object", "-w", "--stdin", data=body)
        entry = f"100644,{blob},.studio/job.json"
        git(vault, "update-index", "--add", "--cacheinfo", entry, env=env)
        tree = git(vault, "write-tree", env=env)
        sha = git(vault, "commit-tree", tree, "-p", base, "-m", "ASB Studio request", env=env)
    git(vault, "push", "-q", "origin", f"{sha}:refs/heads/{branch}")
    return sha


def _wait(repo: str, sha: str, timeout: int) -> dict | None:
    start = time.monotonic()
    while time.monotonic() - start < timeout:
        runs = json.loads(gh(f"repos/{repo}/actions/runs?head_sha={sha}"))["workflow_runs"]
        if runs and runs[0]["status"] == "completed":
            return runs[0]
        if not runs and time.monotonic() - start > 120:
            raise RuntimeError("GitHub Actions did not start (is Actions enabled for the vault?)")
        time.sleep(6)
    return None


def parse_result(log: str) -> dict | None:
    """Return the last reported result in an Actions log."""
    found = None
    for line in log.splitlines():
        # A log line starts with a timestamp; the command echo never matches.
        match = re.match(rf"^(?:\ufeff?\S+Z )?{MARKER}(\{{.*\}})\s*$", line)
        if match:
            found = json.loads(match.group(1))
    return found


# --- export ---------------------------------------------------------------


def read_notes(vault: Path) -> dict[str, dict]:
    """Every note as the document the app shows, keyed by document id."""
    import yaml

    notes: dict[str, dict] = {}
    for path in sorted(vault.rglob("*.md")):
        relative = path.relative_to(vault).as_posix()
        if not NOTE_FOLDERS.match(relative) or relative.startswith("00 "):
            continue
        text = path.read_text(encoding="utf-8")
        front, body = {}, text
        if text.startswith("---\n") and "\n---" in text[4:]:
            head, body = text[4:].split("\n---", 1)
            try:
                front = yaml.safe_load(head) or {}
            except yaml.YAMLError:
                print(f"unreadable frontmatter: {relative}", file=sys.stderr)
        key = str(front.get("id") or "")
        # Short ids and file names: the assistant has to copy them by hand.
        key = hashlib.sha1((key or relative).encode()).hexdigest()[:10]
        if key in notes:
            key = hashlib.sha1(relative.encode()).hexdigest()[:10]
        images = []
        for ref in dict.fromkeys(EMBED.findall(body)):
            file = vault / ref
            if file.is_file():
                sha = hashlib.sha1(file.read_bytes()).hexdigest()
                images.append({"ref": ref, "sha": sha})
        notes[key] = {
            "path": relative,
            "name": path.stem,
            "title": str(front.get("title") or path.stem),
            "folder": relative.split("/")[0],
            "source": str(front.get("source") or ""),
            "domain": str(front.get("domain") or ""),
            "guidance": str(front.get("guidance") or ""),
            "created": str(front.get("created") or ""),
            "tags": [str(tag) for tag in front.get("tags") or []],
            "body": body.strip(),
            "images": images,
        }
    return notes


def plan_export(notes: dict[str, dict], known: dict[str, dict]) -> tuple[dict, dict, list]:
    """Compare the vault with what the app already has.

    Returns the documents to write (with their current version), the images still
    to upload (sha -> vault path), and the document ids whose notes are gone.
    """
    have = {
        image["sha"]: image["asset"]
        for row in known.values()
        for image in row["data"].get("images", [])
        if image.get("asset")
    }
    writes, uploads = {}, {}
    for key, note in notes.items():
        images = [{**i, "asset": have.get(i["sha"], "")} for i in note["images"]]
        data = {**note, "images": images}
        for image in images:
            if not image["asset"]:
                uploads[image["sha"]] = image["ref"]
        if key not in known or known[key]["data"] != data:
            writes[key] = {"data": data, "version": known.get(key, {}).get("version")}
    gone = [{"id": k, "version": row["version"]} for k, row in known.items() if k not in notes]
    return writes, uploads, gone


def json_lines(path: Path) -> list[dict]:
    """The JSON objects of saved tool output, skipping the lines around them."""
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def load_known(path: Path | None) -> dict[str, dict]:
    """Read documents saved by ``db_list`` (one JSON object per line)."""
    rows = json_lines(path) if path else []
    return {row["id"]: row for row in rows if {"id", "version", "data"} <= row.keys()}


def export(vault: Path, known_file: Path | None, out: Path) -> dict:
    """Prepare changed notes and shrunken illustrations under ``out``."""
    from PIL import Image

    notes = read_notes(vault)
    writes, uploads, gone = plan_export(notes, load_known(known_file))
    (out / "images").mkdir(parents=True, exist_ok=True)
    (out / "docs").mkdir(exist_ok=True)
    files, names = [], {}
    for number, (sha, ref) in enumerate(uploads.items(), 1):
        target = out / "images" / f"{number}.webp"
        names[target.name] = sha
        with Image.open(vault / ref) as image:
            image = image.convert("RGB")
            image.thumbnail((IMAGE_WIDTH, IMAGE_WIDTH * 2))
            image.save(target, "WEBP", quality=82, method=4)
        files.append({"name": target.name, "path": str(target.resolve())})
    ids = {note["path"]: key for key, note in notes.items()}
    plan = {"writes": writes, "delete": gone, "upload": files, "names": names, "ids": ids}
    (out / "plan.json").write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
    return plan


def attach(out: Path, uploads_file: Path | None) -> dict:
    """Fill in uploaded asset ids and print the ``db_write_files`` batches."""
    plan = json.loads((out / "plan.json").read_text(encoding="utf-8"))
    ids = json.loads(uploads_file.read_text(encoding="utf-8")) if uploads_file else {}
    ids = {plan["names"][name]: asset for name, asset in ids.items()}
    entries, missing = [], []
    for number, (key, row) in enumerate(plan["writes"].items(), 1):
        for image in row["data"]["images"]:
            image["asset"] = image["asset"] or ids.get(image["sha"], "")
            if not image["asset"]:
                missing.append(image["ref"])
        file = (out / "docs" / f"{number}.json").resolve()
        file.write_text(json.dumps(row["data"], ensure_ascii=False), encoding="utf-8")
        entry = {"op": "set", "path": f"notes/{key}", "file_path": str(file)}
        if row["version"]:
            entry["ifVersion"] = row["version"]
        entries.append(entry)
    batches = [entries[i : i + 40] for i in range(0, len(entries), 40)]
    return {"batches": batches, "delete": plan["delete"], "missing_images": missing}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("job")
    p.add_argument("saved", type=Path)
    p.add_argument("--id", required=True)
    p.add_argument("--out", type=Path, required=True)
    p = sub.add_parser("wait")
    p.add_argument("sha")
    p.add_argument("--vault", type=Path, required=True)
    p.add_argument("--timeout", type=int, default=540)
    p = sub.add_parser("submit")
    p.add_argument("job", type=Path)
    p.add_argument("--vault", type=Path, required=True)
    p.add_argument("--timeout", type=int, default=540)
    p = sub.add_parser("export")
    p.add_argument("--vault", type=Path, required=True)
    p.add_argument("--known", type=Path, help="Saved db_list output; omit for a first import")
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--note", default="", help="Also print this note's document id")
    p = sub.add_parser("attach")
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--uploads", type=Path, help='JSON object: {"<file name>": "<opaque_id>"}')
    args = parser.parse_args()
    try:
        if args.command == "job":
            result = take_job(args.saved, args.id, args.out)
        elif args.command == "wait":
            result = wait(args.vault, args.sha, args.timeout)
        elif args.command == "submit":
            result = submit(args.vault, args.job, args.timeout)
        elif args.command == "export":
            plan = export(args.vault, args.known, args.out)
            result = {
                "changed": [row["data"]["path"] for row in plan["writes"].values()],
                "delete": plan["delete"],
                "upload": plan["upload"],
                "note_id": plan["ids"].get(args.note, ""),
            }
        else:
            result = attach(args.out, args.uploads)
    except (RuntimeError, OSError, ValueError) as exc:
        print(json.dumps({"status": "failed", "message": str(exc)}, ensure_ascii=False))
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
