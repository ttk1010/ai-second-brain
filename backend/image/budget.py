"""A hard cap on how many billable illustrations one run may request."""

import logging
from pathlib import Path

from backend.image.base import ImageError, ImageProvider
from backend.models.enums import AspectRatio, ImageQuality

logger = logging.getLogger(__name__)


class BudgetedImageProvider(ImageProvider):
    """Wraps a provider and refuses calls beyond ``limit``.

    A call counts when it is made, not when it succeeds: a failed request may
    still have been billed.
    """

    def __init__(self, provider: ImageProvider, limit: int) -> None:
        self._provider = provider
        self._limit = limit
        self.calls = 0

    def generate(
        self,
        prompt: str,
        *,
        aspect_ratio: AspectRatio,
        quality: ImageQuality,
        output_path: Path,
        reference_images: list[Path] | None = None,
    ) -> Path:
        if self.calls >= self._limit:
            raise ImageError(f"Illustration limit for this run reached ({self._limit}).")
        self.calls += 1
        logger.info("Illustration request %d of at most %d", self.calls, self._limit)
        return self._provider.generate(
            prompt,
            aspect_ratio=aspect_ratio,
            quality=quality,
            output_path=output_path,
            reference_images=reference_images,
        )
