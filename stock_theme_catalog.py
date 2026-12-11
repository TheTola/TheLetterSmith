"""The bundled, ordered Letter Smith artwork catalog."""
from dataclasses import dataclass
import json
from pathlib import Path

ROLES = ("cover", "letter", "wall", "back")
ROLE_LABELS = {
    "cover": "Cover", "letter": "Illustration", "wall": "Writing background", "back": "Final backdrop",
}


@dataclass(frozen=True)
class StockTheme:
    identity: str
    name: str
    directory: Path

    def artwork(self, role: str) -> Path:
        if role not in ROLES:
            raise ValueError("Unknown stock artwork role.")
        return self.directory / f"{role}.jpg"

    def thumbnail(self, role: str) -> Path:
        if role not in ROLES:
            raise ValueError("Unknown stock artwork role.")
        return self.directory / f"{role}-preview.jpg"


def load_stock_themes(root: Path, *, strict: bool = False) -> tuple[StockTheme, ...]:
    """Return complete themes; release validation fails closed on any defect."""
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
    if strict and [theme.identity for theme in themes] != [f"{i:03d}" for i in range(1, 101)]:
        raise ValueError("The release must include themes 001 through 100 in order.")
    return tuple(themes)
