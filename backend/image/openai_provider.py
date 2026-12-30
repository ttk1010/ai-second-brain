"""OpenAI implementation of the ImageProvider (gpt-image-2).

The ``openai`` SDK is imported lazily so that importing this module (and running
tests with a fake client) never requires the package to be configured or an API
key to be present — mirroring the text ``OpenAIProvider`` (PROJECT_CHARTER.md:
no implementation is tied to a single vendor in the core layer).
"""

import base64
import logging
import time
from pathlib import Path
from typing import TYPE_CHECKING

from backend.image.base import ImageError, ImageProvider
from backend.models.enums import AspectRatio, ImageQuality
from backend.models.usage import UsageRecord, UsageRecorder

if TYPE_CHECKING:
    from openai import OpenAI

logger = logging.getLogger(__name__)

DEFAULT_MODEL = "gpt-image-2"

# gpt-image models support a fixed set of sizes. Map each aspect ratio to the
# closest supported resolution (4:3 has no native size, so it uses landscape).
_SIZE_FOR_RATIO: dict[AspectRatio, str] = {
    AspectRatio.WIDE: "1536x1024",
    AspectRatio.STANDARD: "1536x1024",
    AspectRatio.SQUARE: "1024x1024",
    AspectRatio.TALL: "1024x1536",
}


class OpenAIImageProvider(ImageProvider):
    """Illustration generation backed by the OpenAI image API."""

    def __init__(
        self,
        model: str = DEFAULT_MODEL,
        *,
        api_key: str | None = None,
        client: "OpenAI | None" = None,
        usage_recorder: UsageRecorder | None = None,
        max_retries: int | None = None,
    ) -> None:
        self._model = model
        # None keeps the SDK default. A capped run passes 0: a silent retry after
        # a timeout could bill a second image.
        self._max_retries = max_retries
        self._client = client
        self._api_key = api_key
        self._usage_recorder = usage_recorder

    def _get_client(self) -> "OpenAI":
        if self._client is None:
            try:
                from openai import OpenAI
            except ImportError as exc:  # pragma: no cover - defensive
                raise ImageError(
                    "The 'openai' package is required for OpenAIImageProvider."
                ) from exc
            options = {} if self._max_retries is None else {"max_retries": self._max_retries}
            self._client = OpenAI(api_key=self._api_key, **options)
        return self._client

    def generate(
        self,
        prompt: str,
        *,
        aspect_ratio: AspectRatio,
        quality: ImageQuality,
        output_path: Path,
        reference_images: list[Path] | None = None,
    ) -> Path:
        client = self._get_client()
        size = _SIZE_FOR_RATIO[aspect_ratio]

        started = time.perf_counter()
        if reference_images:
            operation = "edit"
            response = self._edit(client, prompt, size, quality, reference_images)
        else:
            operation = "generate"
            response = self._generate(client, prompt, size, quality)
        self._report_usage(response, operation, time.perf_counter() - started)

        image_bytes = _decode_first_image(response)

        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(image_bytes)
        logger.info("Generated illustration: %s (%s, %s)", output_path, size, quality.value)
        return output_path

    def _generate(self, client, prompt, size, quality):  # type: ignore[no-untyped-def]
        try:
            return client.images.generate(
                model=self._model,
                prompt=prompt,
                size=size,
                quality=quality.value,
                n=1,
            )
        except Exception as exc:  # the SDK raises many error subclasses
            raise ImageError(f"OpenAI image generation failed: {exc}") from exc

    def _edit(self, client, prompt, size, quality, reference_images):  # type: ignore[no-untyped-def]
        """Generate a new image from a prompt plus reference image(s) (Issue #41).

        gpt-image models accept multiple reference images and always process image
        inputs at high fidelity, so the new page keeps the series' style. Each
        reference file is opened and closed here.
        """
        opened = []
        try:
            for path in reference_images:
                if not path.exists():
                    raise ImageError(f"Reference image not found: {path}")
                opened.append(path.open("rb"))
            return client.images.edit(
                model=self._model,
                image=opened,
                prompt=prompt,
                size=size,
                quality=quality.value,
                n=1,
            )
        except ImageError:
            raise
        except Exception as exc:  # the SDK raises many error subclasses
            raise ImageError(f"OpenAI image edit failed: {exc}") from exc
        finally:
            for handle in opened:
                handle.close()

    def _report_usage(self, response: object, operation: str, elapsed: float) -> None:
        """Log the call's token usage and hand it to the recorder (Issue #35).

        Usage is informational: a response without it is logged and skipped,
        never treated as a failure.
        """
        usage = getattr(response, "usage", None)
        if usage is None:
            logger.debug("OpenAI image %s returned no usage data.", operation)
            return
        details = getattr(usage, "input_tokens_details", None)
        record = UsageRecord(
            kind="image",
            model=self._model,
            operation=operation,
            input_tokens=getattr(usage, "input_tokens", 0) or 0,
            output_tokens=getattr(usage, "output_tokens", 0) or 0,
            input_image_tokens=getattr(details, "image_tokens", 0) or 0,
            elapsed_seconds=elapsed,
        )
        logger.info(
            "Image usage: %s %s in=%d (image %d) out=%d (%.1fs)",
            record.model,
            operation,
            record.input_tokens,
            record.input_image_tokens,
            record.output_tokens,
            elapsed,
        )
        if self._usage_recorder is not None:
            self._usage_recorder(record)


def _decode_first_image(response: object) -> bytes:
    """Extract and decode the first image's base64 payload from a response."""
    data = getattr(response, "data", None)
    if not data:
        raise ImageError("OpenAI image generation returned no image data.")

    b64 = getattr(data[0], "b64_json", None)
    if not b64:
        raise ImageError("OpenAI image generation returned no base64 image content.")

    try:
        return base64.b64decode(b64)
    except (ValueError, TypeError) as exc:
        raise ImageError(f"OpenAI image generation returned invalid base64: {exc}") from exc
