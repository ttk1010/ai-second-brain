"""``asb-job`` — run one ASB Studio request file.

Usage:
    asb-job job.json

Prints progress to the log and, as the last line, ``ASB_RESULT {json}`` for the
caller to read. The exit code is 0 whenever the outcome could be reported, and
non-zero only for a job that failed, so the Actions run shows red.
"""

import argparse
import json
import logging
import os
import sys
from pathlib import Path

from dotenv import load_dotenv
from pydantic import TypeAdapter, ValidationError

from backend.config import DEFAULT_SETTINGS_PATH, SettingsError, load_settings
from backend.image import OpenAIImageProvider
from backend.image.budget import BudgetedImageProvider
from backend.services import build_pipeline, build_reviser
from backend.studio.job import Job
from backend.studio.runner import AnyJob, JobResult, JobRunner

RESULT_MARKER = "ASB_RESULT"


def main(argv: list[str] | None = None) -> int:
    """Run the job command. Returns a process exit code."""
    parser = argparse.ArgumentParser(prog="asb-job", description="Run one ASB Studio request.")
    parser.add_argument("job", type=Path, help="Path to the job JSON.")
    parser.add_argument("--config", type=Path, default=DEFAULT_SETTINGS_PATH)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    load_dotenv()

    try:
        job = TypeAdapter(Job).validate_json(args.job.read_bytes())
        settings = load_settings(args.config)
    except (OSError, ValidationError, SettingsError) as exc:
        return _report(JobResult("failed", f"invalid request: {exc}"))

    # Linking is the only job that never calls OpenAI.
    if job.kind != "links" and not os.environ.get("OPENAI_API_KEY"):
        return _report(JobResult("failed", "missing_openai_key"))
    runner = build_runner(job, settings)
    try:
        result = runner.run(job)
    except Exception as exc:  # noqa: BLE001 - the app needs a reason, not a traceback
        logging.getLogger(__name__).exception("Job failed")
        result = JobResult("failed", str(exc), images=runner.budget.calls if runner.budget else 0)
    return _report(result)


def build_runner(job: AnyJob, settings) -> JobRunner:
    """Wire the engine, with every illustration going through the job's cap."""
    budget = None
    if job.max_images > 0:
        budget = BudgetedImageProvider(
            OpenAIImageProvider(model=settings.image_model, max_retries=0), job.max_images
        )
    return JobRunner(
        settings=settings,
        budget=budget,
        pipeline=lambda: build_pipeline(settings, no_image=budget is None, image_provider=budget),
        reviser=lambda: build_reviser(settings, no_image=budget is None, image_provider=budget),
    )


def _report(result: JobResult) -> int:
    print(f"{RESULT_MARKER} {json.dumps(result.to_dict(), ensure_ascii=False)}", flush=True)
    return 1 if result.status == "failed" else 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
