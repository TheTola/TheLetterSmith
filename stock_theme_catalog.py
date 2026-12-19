"""The bundled, ordered Letter Smith artwork catalog."""
from dataclasses import dataclass
from collections.abc import Iterable
import json
from pathlib import Path
import re

ROLES = ("cover", "letter", "wall", "back")
ROLE_LABELS = {
    "cover": "Cover", "letter": "Illustration", "wall": "Writing background", "back": "Final backdrop",
}
CATEGORIES_FILENAME = "categories.json"


@dataclass(frozen=True)
class StockCategory:
    identity: str
    name: str
    description: str
    facet: str = ""


@dataclass(frozen=True)
class StockTheme:
    identity: str
    name: str
    directory: Path
    categories: tuple[str, ...] = ()

    def artwork(self, role: str) -> Path:
        if role not in ROLES:
            raise ValueError("Unknown stock artwork role.")
        return self.directory / f"{role}.jpg"

    def thumbnail(self, role: str) -> Path:
        if role not in ROLES:
            raise ValueError("Unknown stock artwork role.")
        return self.directory / f"{role}-preview.jpg"


def _theme_identity(value) -> bool:
    return (isinstance(value, str) and len(value) == 3
            and all(char in "0123456789" for char in value))


def _unique_json_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate category metadata key: {key}.")
        result[key] = value
    return result


def _catalog_theme_identities(root: Path) -> set[str]:
    """Validate references against the catalog, including temporarily unavailable art."""
    manifest = json.loads((root / "catalog.json").read_text(encoding="utf-8-sig"))
    rows = manifest["themes"]
    if type(manifest["version"]) is not int or manifest["version"] != 1 or not isinstance(rows, list):
        raise ValueError("Unsupported stock theme catalog.")
    identities = set()
    for row in rows:
        identity = row["id"]
        if not _theme_identity(identity) or identity in identities:
            raise ValueError("Invalid or duplicate catalog theme identity.")
        identities.add(identity)
    return identities


def _load_category_metadata(root: Path, *, strict: bool = False):
    try:
        text = (root / CATEGORIES_FILENAME).read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        # Category metadata is optional in older or custom artwork packs.
        return (), {}
    except (OSError, UnicodeError):
        if strict:
            raise
        return (), {}
    try:
        manifest = json.loads(text, object_pairs_hook=_unique_json_object)
        rows, assignments = manifest["categories"], manifest["assignments"]
        if (type(manifest["version"]) is not int or manifest["version"] != 1
                or not isinstance(rows, list) or not isinstance(assignments, dict)):
            raise ValueError("Unsupported stock category metadata.")
        categories = []
        category_ids = set()
        category_names = set()
        for row in rows:
            identity, name, description = row["id"], row["name"], row["description"]
            facet = row.get("facet", "")
            if (not isinstance(identity, str)
                    or re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", identity) is None
                    or identity in category_ids
                    or not isinstance(name, str) or not name.strip()
                    or name.strip().casefold() in category_names
                    or not isinstance(description, str) or not description.strip()
                    or not isinstance(facet, str) or ("facet" in row and not facet.strip())):
                raise ValueError("Invalid or duplicate stock category definition.")
            categories.append(StockCategory(identity, name, description, facet))
            category_ids.add(identity)
            category_names.add(name.strip().casefold())
        known_themes = _catalog_theme_identities(root)
        tags = {}
        for identity, selected in assignments.items():
            if not _theme_identity(identity) or identity not in known_themes:
                raise ValueError(f"Unknown category assignment theme: {identity}.")
            if not isinstance(selected, list) or any(not isinstance(tag, str) for tag in selected):
                raise ValueError(f"Invalid category list for theme {identity}.")
            if len(selected) != len(set(selected)) or any(tag not in category_ids for tag in selected):
                raise ValueError(f"Unknown or duplicate category for theme {identity}.")
            tags[identity] = tuple(selected)
        return tuple(categories), tags
    except (OSError, ValueError, AttributeError, KeyError, TypeError):
        if strict:
            raise
        # A broken optional index must not hide otherwise valid artwork.
        return (), {}


def load_stock_categories(root: Path, *, strict: bool = False) -> tuple[StockCategory, ...]:
    """Return category definitions; validate assignments against known catalog themes.

    Missing metadata is compatible with older packs, including in strict mode.
    Malformed metadata raises in strict mode and otherwise disables categories.
    """
    categories, _ = _load_category_metadata(root.resolve(), strict=strict)
    return categories


def theme_matches_categories(theme: StockTheme, selected_ids: Iterable[str], match: str = "all") -> bool:
    """Match theme-level tags; an empty selection includes every theme."""
    if match not in ("all", "any"):
        raise ValueError("Category matching must be 'all' or 'any'.")
    if isinstance(selected_ids, str):
        raise TypeError("Select categories as an iterable of category identities.")
    selected = tuple(selected_ids)
    if any(not isinstance(identity, str) for identity in selected):
        raise TypeError("Category identities must be strings.")
    if not selected:
        return True
    categories = set(theme.categories)
    if match == "all":
        return all(identity in categories for identity in selected)
    return any(identity in categories for identity in selected)


def load_stock_themes(root: Path, *, strict: bool = False) -> tuple[StockTheme, ...]:
    """Return complete themes with optional tags; strict mode validates the pack."""
    root = root.resolve()
    try:
        manifest = json.loads((root / "catalog.json").read_text(encoding="utf-8-sig"))
        rows = manifest["themes"]
        if manifest["version"] != 1 or not isinstance(rows, list):
            raise ValueError("Unsupported stock theme catalog.")
    except (OSError, ValueError, AttributeError, KeyError, TypeError):
        if strict:
            raise
        return ()
    themes = []
    seen = set()
    for row in rows:
        try:
            identity, name, assets = row["id"], row["name"], row["assets"]
            if (not isinstance(identity, str) or len(identity) != 3
                    or any(char not in "0123456789" for char in identity)
                    or identity in seen or not isinstance(name, str) or not name.strip()):
                raise ValueError("Invalid theme identity or name.")
            if assets != {role: f"{identity}/{role}.jpg" for role in ROLES}:
                raise ValueError(f"Invalid artwork mapping for theme {identity}.")
            theme = StockTheme(identity, name, root / identity)
            for role in ROLES:
                for path in (theme.artwork(role), theme.thumbnail(role)):
                    path.resolve().relative_to(root)
                    if not path.is_file():
                        raise ValueError(f"Missing artwork: {path.name} in {identity}.")
            themes.append(theme)
            seen.add(identity)
        except (OSError, ValueError, AttributeError, KeyError, TypeError):
            if strict:
                raise
    if strict and sorted(seen) != [f"{i:03d}" for i in range(1, 101)]:
        raise ValueError("The release must include themes 001 through 100.")
    _, assignments = _load_category_metadata(root, strict=strict)
    return tuple(StockTheme(theme.identity, theme.name, theme.directory,
                            assignments.get(theme.identity, ())) for theme in themes)
