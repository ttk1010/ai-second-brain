"""The request ASB Studio hands to the engine, validated before anything runs."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

# Pages are billed one by one; the request states how many it may spend.
MAX_IMAGES = 5

ShortText = Annotated[str, Field(max_length=500)]
LongText = Annotated[str, Field(max_length=20_000)]


class _Job(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")
    max_images: int = Field(default=1, ge=0, le=MAX_IMAGES)


class GenerateJob(_Job):
    """Create (or, with ``overwrite``, recreate) one note."""

    kind: Literal["generate"]
    input: ShortText = Field(min_length=1)
    guidance: LongText = ""
    compare: bool = False
    pages: int = Field(default=1, ge=1, le=MAX_IMAGES)
    overwrite: bool = False
    # Article text the user pasted; ``input`` is then the source URL.
    captured_text: Annotated[str, Field(max_length=200_000)] = ""
    captured_title: ShortText = ""

    @model_validator(mode="after")
    def _check(self) -> "GenerateJob":
        if 0 < self.max_images < self.pages:
            raise ValueError("pages must not exceed max_images")
        if self.captured_text and not self.input.lower().startswith(("http://", "https://")):
            raise ValueError("captured_text needs the article URL as input")
        return self


class ReviseJob(_Job):
    """Rewrite one section, or redraw the first illustration, of a note."""

    kind: Literal["revise"]
    note: ShortText = Field(min_length=1)
    instruction: LongText = Field(min_length=1)
    target: Literal["summary", "background", "key_takeaways", "illustration"]


class InboxJob(_Job):
    """Process every stub in ``00 Inbox``."""

    kind: Literal["inbox"]


class DigestJob(_Job):
    """Build the monthly news digest."""

    kind: Literal["digest"]
    month: str = Field(default="", pattern=r"^(\d{4}-\d{2})?$")
    overwrite: bool = False


class NoteLinks(BaseModel):
    """The related notes chosen for one note."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    note: ShortText = Field(min_length=1)
    links: list[ShortText] = Field(min_length=1, max_length=8)


class LinksJob(_Job):
    """Write related-note links that Claude already decided (no OpenAI)."""

    kind: Literal["links"]
    items: list[NoteLinks] = Field(min_length=1, max_length=500)


class CheckJob(_Job):
    """Confirm the route works end to end without generating anything."""

    kind: Literal["check"]


Job = Annotated[
    GenerateJob | ReviseJob | InboxJob | DigestJob | LinksJob | CheckJob,
    Field(discriminator="kind"),
]
