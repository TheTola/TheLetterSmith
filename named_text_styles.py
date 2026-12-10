"""Validated text-style definitions and reusable editor style sets.

The active set belongs to one letter. Saved slots belong to application
settings and are never changed by editing or loading an active set.
"""

from __future__ import annotations

import math
import re
from copy import deepcopy
from dataclasses import asdict, dataclass, fields, replace
from types import MappingProxyType
from typing import Any, Mapping

from letter_page import MESSAGE_RENDER_FONT_FAMILY, MESSAGE_RENDER_FONT_SIZE
from settings_store import SettingsStore


STYLE_SCHEMA_VERSION = 2
STYLE_KEYS = (
    "normal_text",
    "subtitle",
    "title",
    "heading_1",
    "heading_2",
    "heading_3",
)
STYLE_LABELS = {
    "normal_text": "Normal text",
    "subtitle": "Subtitle",
    "title": "Title",
    "heading_1": "Heading 1",
    "heading_2": "Heading 2",
    "heading_3": "Heading 3",
}
SAVED_STYLE_SLOT_KEYS = {
    1: "editor_style_set_1",
    2: "editor_style_set_2",
    3: "editor_style_set_3",
}
_COLOR_RE = re.compile(r"#[0-9a-fA-F]{6}(?:[0-9a-fA-F]{2})?\Z")
_STYLE_FIELDS = frozenset(
    {
        "font_family",
        "font_size",
        "font_color",
        "font_weight",
        "italic",
        "underline",
        "strikethrough",
    }
)
STYLE_PROPERTIES = tuple(
    name
    for name in (
        "font_family",
        "font_size",
        "font_color",
        "font_weight",
        "italic",
        "underline",
        "strikethrough",
    )
)
DOCUMENT_STYLE_SCHEMA_VERSION = 2
MAX_STYLE_BLOCKS = 50_000
MAX_STYLE_OVERRIDE_SPANS = 250_000
MAX_STYLE_BLOCK_LENGTH = 1_000_000


class InvalidStyleSetError(ValueError):
    """A stored style set cannot be loaded without losing information."""


class StyleSetOverwriteRequired(ValueError):
    """The chosen slot contains a different style set."""


def _validate_style_key(key: str) -> None:
    if key not in STYLE_KEYS:
        raise ValueError(f"Unknown named text style: {key!r}")


@dataclass(frozen=True)
class ParagraphStyleDefinition:
    alignment: int = 1
    direction: int = 2
    line_height: float = 0
    line_height_type: int = 0
    top_margin: float = 0
    bottom_margin: float = 0
    left_margin: float = 0
    right_margin: float = 0
    text_indent: float = 0
    indent: int = 0
    list_style: int | None = None
    list_indent: int = 1
    list_prefix: str | None = None
    list_suffix: str | None = None
    list_start: int = 1

    def __post_init__(self) -> None:
        for name, lower, upper in (
            ("alignment", 0, 0x1ff),
            ("direction", 0, 2),
            ("line_height_type", 0, 4),
            ("indent", 0, 1000),
            ("list_indent", 0, 1000),
            ("list_start", -(2**31), 2**31 - 1),
        ):
            value = getattr(self, name)
            if type(value) is not int or not lower <= value <= upper:
                raise InvalidStyleSetError(f"Invalid paragraph {name}")
        for name in (
            "line_height", "top_margin", "bottom_margin", "left_margin",
            "right_margin", "text_indent",
        ):
            value = getattr(self, name)
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
                or abs(value) > 1_000_000
            ):
                raise InvalidStyleSetError(f"Invalid paragraph {name}")
        if self.list_style is not None and (
            type(self.list_style) is not int or self.list_style not in range(-8, 0)
        ):
            raise InvalidStyleSetError("Invalid paragraph list style")
        for name in ("list_prefix", "list_suffix"):
            value = getattr(self, name)
            if value is not None and (not isinstance(value, str) or len(value) > 255):
                raise InvalidStyleSetError(f"Invalid paragraph {name}")

    def to_dict(self) -> dict[str, object]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: object) -> ParagraphStyleDefinition:
        if not isinstance(data, Mapping) or set(data) != {field.name for field in fields(cls)}:
            raise InvalidStyleSetError("Incomplete paragraph style")
        return cls(**data)


@dataclass(frozen=True)
class StyleDefinition:
    font_family: str
    font_size: float
    font_color: str
    font_weight: int
    italic: bool
    underline: bool
    strikethrough: bool
    # Legacy styles have no paragraph baseline and retain existing layout.
    paragraph: ParagraphStyleDefinition | None = None

    def __post_init__(self) -> None:
        family = self.font_family
        if (
            not isinstance(family, str)
            or not family.strip()
            or len(family) > 255
            or any(ord(character) < 32 for character in family)
        ):
            raise InvalidStyleSetError("Invalid font family")
        if (
            isinstance(self.font_size, bool)
            or not isinstance(self.font_size, (int, float))
            or not math.isfinite(self.font_size)
            or not 1 <= self.font_size <= 100
        ):
            raise InvalidStyleSetError("Invalid font size")
        if not isinstance(self.font_color, str) or not _COLOR_RE.fullmatch(
            self.font_color
        ):
            raise InvalidStyleSetError("Invalid font color")
        if (
            isinstance(self.font_weight, bool)
            or not isinstance(self.font_weight, int)
            or not 1 <= self.font_weight <= 1000
        ):
            raise InvalidStyleSetError("Invalid font weight")
        for name in ("italic", "underline", "strikethrough"):
            if not isinstance(getattr(self, name), bool):
                raise InvalidStyleSetError(f"Invalid {name} value")
        if self.paragraph is not None and not isinstance(self.paragraph, ParagraphStyleDefinition):
            raise InvalidStyleSetError("Invalid paragraph style")

    def to_dict(self) -> dict[str, object]:
        return {
            "font_family": self.font_family,
            "font_size": float(self.font_size),
            "font_color": self.font_color,
            "font_weight": self.font_weight,
            "italic": self.italic,
            "underline": self.underline,
            "strikethrough": self.strikethrough,
            "paragraph": self.paragraph.to_dict() if self.paragraph is not None else None,
        }

    @classmethod
    def from_dict(cls, data: object) -> StyleDefinition:
        if not isinstance(data, Mapping) or set(data) not in (
            _STYLE_FIELDS, _STYLE_FIELDS | {"paragraph"},
        ):
            raise InvalidStyleSetError("Incomplete named text style")
        values = dict(data)
        if values.get("paragraph") is not None:
            values["paragraph"] = ParagraphStyleDefinition.from_dict(values["paragraph"])
        try:
            return cls(**values)
        except TypeError as error:
            raise InvalidStyleSetError("Malformed named text style") from error


@dataclass(frozen=True)
class NamedStyleSet:
    definitions: Mapping[str, StyleDefinition]

    def __post_init__(self) -> None:
        if not isinstance(self.definitions, Mapping) or set(self.definitions) != set(
            STYLE_KEYS
        ):
            raise InvalidStyleSetError("A style set must contain all six styles")
        copied = dict(self.definitions)
        if any(not isinstance(value, StyleDefinition) for value in copied.values()):
            raise InvalidStyleSetError("Invalid named text style definition")
        object.__setattr__(self, "definitions", MappingProxyType(copied))

    def get(self, key: str) -> StyleDefinition:
        _validate_style_key(key)
        return self.definitions[key]

    def update_style(self, key: str, definition: StyleDefinition) -> NamedStyleSet:
        """Explicit Update; propagate only Normal's resulting font family."""
        _validate_style_key(key)
        if not isinstance(definition, StyleDefinition):
            raise InvalidStyleSetError("Invalid named text style definition")
        updated = dict(self.definitions)
        updated[key] = definition
        if key == "normal_text":
            for other_key in STYLE_KEYS[1:]:
                updated[other_key] = replace(
                    updated[other_key], font_family=definition.font_family
                )
        return NamedStyleSet(updated)

    def to_dict(self) -> dict[str, object]:
        return {
            "version": STYLE_SCHEMA_VERSION,
            "styles": {
                key: self.definitions[key].to_dict() for key in STYLE_KEYS
            },
        }

    @classmethod
    def from_dict(cls, data: object) -> NamedStyleSet:
        if not isinstance(data, Mapping) or set(data) != {"version", "styles"}:
            raise InvalidStyleSetError("Incomplete style set")
        version = data["version"]
        if type(version) is not int or version not in (1, STYLE_SCHEMA_VERSION):
            raise InvalidStyleSetError(f"Unsupported style set version: {version!r}")
        styles = data["styles"]
        if not isinstance(styles, Mapping) or set(styles) != set(STYLE_KEYS):
            raise InvalidStyleSetError("A style set must contain all six styles")
        return cls(
            {key: StyleDefinition.from_dict(styles[key]) for key in STYLE_KEYS}
        )


def default_style_set(*, color: str = "#eeeeee") -> NamedStyleSet:
    """Use the editor's existing Papyrus/16 baseline with distinct text roles."""
    family = MESSAGE_RENDER_FONT_FAMILY

    def definition(size: float, weight: int = 400, italic: bool = False) -> StyleDefinition:
        return StyleDefinition(family, size, color, weight, italic, False, False)

    return NamedStyleSet(
        {
            "normal_text": definition(MESSAGE_RENDER_FONT_SIZE),
            "subtitle": definition(20, italic=True),
            "title": definition(28, weight=700),
            "heading_1": definition(24, weight=700),
            "heading_2": definition(20, weight=700),
            "heading_3": definition(18, weight=700),
        }
    )


class SavedStyleSetStore:
    """Three independent settings keys, each holding one complete snapshot."""

    def __init__(self, settings: SettingsStore) -> None:
        self.settings = settings

    @staticmethod
    def _slot_key(slot: int) -> str:
        if type(slot) is not int or slot not in SAVED_STYLE_SLOT_KEYS:
            raise ValueError(f"Invalid style slot: {slot!r}")
        return SAVED_STYLE_SLOT_KEYS[slot]

    def raw_slot(self, slot: int) -> Any:
        return deepcopy(self.settings.get(self._slot_key(slot)))

    def load(self, slot: int) -> NamedStyleSet | None:
        raw = self.raw_slot(slot)
        return None if raw is None else NamedStyleSet.from_dict(raw)

    def name(self, slot: int) -> str:
        value = self.settings.get(self._slot_key(slot) + "_name")
        return (value.strip() if isinstance(value, str) else "") or f"Style {slot}"

    def save(
        self,
        slot: int,
        style_set: NamedStyleSet,
        *,
        overwrite: bool = False,
        name: str | None = None,
    ) -> bool:
        """Write only one slot; confirm changed contents before overwrite."""
        key = self._slot_key(slot)
        if not isinstance(style_set, NamedStyleSet):
            raise InvalidStyleSetError("Invalid active style set")
        payload = style_set.to_dict()
        current = self.settings.get(key)
        updates = {key: payload}
        if current is not None:
            existing = NamedStyleSet.from_dict(current)
            if existing == style_set:
                updates.clear()
            elif not overwrite:
                raise StyleSetOverwriteRequired(f"Style {slot} already has a saved set")
        if name is not None:
            name_key = key + "_name"
            clean_name = name.strip()
            if clean_name != (self.settings.get(name_key) or ""):
                updates[name_key] = clean_name
        if not updates:
            return False
        self.settings.update_fields(updates)
        return True

    def rename(self, slot: int, name: str) -> bool:
        saved = self.load(slot)
        return saved is not None and self.save(slot, saved, name=name)


def validate_document_style_state(
    data: object,
    *,
    block_lengths: list[int] | None = None,
) -> dict[str, object]:
    """Validate and detach per-letter state before any document mutation.

    Each override mask names properties with intentional direct formatting;
    the matching HTML fragments hold their resolved values.
    """
    if not isinstance(data, Mapping) or set(data) != {
        "schema_version",
        "definitions",
        "blocks",
    }:
        raise InvalidStyleSetError("Incomplete document style state")
    version = data["schema_version"]
    if type(version) is not int or version not in (1, DOCUMENT_STYLE_SCHEMA_VERSION):
        raise InvalidStyleSetError(f"Unsupported document style version: {version!r}")
    definitions = NamedStyleSet.from_dict(data["definitions"])
    blocks = data["blocks"]
    if not isinstance(blocks, list) or len(blocks) > MAX_STYLE_BLOCKS:
        raise InvalidStyleSetError("Invalid document style block list")
    if block_lengths is not None and len(block_lengths) != len(blocks):
        raise InvalidStyleSetError("Document style block count differs from HTML")
    canonical_blocks: list[dict[str, object]] = []
    total_spans = 0
    for block_index, block in enumerate(blocks):
        if (not isinstance(block, Mapping)
                or set(block) - {"recipients"} != {"style", "overrides"}):
            raise InvalidStyleSetError("Malformed document style block")
        style = block["style"]
        if style is not None and style not in STYLE_KEYS:
            raise InvalidStyleSetError("Unknown paragraph style")
        spans = block["overrides"]
        if not isinstance(spans, list):
            raise InvalidStyleSetError("Malformed direct-formatting spans")
        total_spans += len(spans)
        if total_spans > MAX_STYLE_OVERRIDE_SPANS:
            raise InvalidStyleSetError("Too many direct-formatting spans")
        block_length = MAX_STYLE_BLOCK_LENGTH
        if block_lengths is not None:
            block_length = block_lengths[block_index]
            if (
                type(block_length) is not int
                or not 0 <= block_length <= MAX_STYLE_BLOCK_LENGTH
            ):
                raise InvalidStyleSetError("Invalid document block length")
        canonical_spans: list[dict[str, object]] = []
        for span in spans:
            if not isinstance(span, Mapping) or set(span) != {
                "start",
                "end",
                "mask",
            }:
                raise InvalidStyleSetError("Malformed direct-formatting span")
            start, end, mask = span["start"], span["end"], span["mask"]
            if (
                type(start) is not int
                or type(end) is not int
                or not 0 <= start < end <= block_length
            ):
                raise InvalidStyleSetError("Direct-formatting span exceeds its block")
            if (
                not isinstance(mask, list)
                or not mask
                or len(mask) > len(STYLE_PROPERTIES)
                or any(type(name) is not str for name in mask)
                or len(set(mask)) != len(mask)
                or not set(mask) <= _STYLE_FIELDS
            ):
                raise InvalidStyleSetError("Invalid direct-formatting property mask")
            canonical_spans.append(
                {
                    "start": start,
                    "end": end,
                    "mask": [name for name in STYLE_PROPERTIES if name in mask],
                }
            )
        canonical = {"style": style, "overrides": canonical_spans}
        recipients = block.get("recipients", [])
        if not isinstance(recipients, list) or len(recipients) > block_length:
            raise InvalidStyleSetError("Malformed recipient fields")
        last = 0
        for field in recipients:
            if not isinstance(field, Mapping) or set(field) != {"start", "end", "name"}:
                raise InvalidStyleSetError("Malformed recipient field")
            start, end, name = field["start"], field["end"], field["name"]
            if (type(start) is not int or type(end) is not int or not last <= start < end <= block_length
                    or not isinstance(name, str) or len(name.encode("utf-16-le", errors="surrogatepass")) != 2 * (end - start)):
                raise InvalidStyleSetError("Invalid recipient field")
            canonical.setdefault("recipients", []).append({"start": start, "end": end, "name": name})
            last = end
        canonical_blocks.append(canonical)
    return {
        "schema_version": DOCUMENT_STYLE_SCHEMA_VERSION,
        "definitions": definitions.to_dict(),
        "blocks": canonical_blocks,
    }
