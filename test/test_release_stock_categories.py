import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from release import build_release


class _FixtureImage:
    """Keep these metadata tests independent of the 100 production images."""

    def __init__(self, path):
        path = Path(path)
        self.format = "PNG" if path.suffix == ".png" else "JPEG"
        self.size = (144, 216) if path.stem.endswith("-preview") else (2048, 3072)
        self.mode = "RGB"
        self.info = {"icc_profile": b"fixture-profile"}

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def verify(self):
        pass


class ReleaseStockCategoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        stock = self.root / "resources" / "stock"
        self.themes = stock / "themes"
        self.themes.mkdir(parents=True)
        images = {}
        roles = ("cover", "letter", "wall", "back")
        for role in roles:
            images[role] = [f"images/{role}/{number}.png" for number in range(3)]
            for name in images[role]:
                path = stock / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.touch()
        music = [{"filename": f"music/{number}.mp3"} for number in range(3)]
        (stock / "music").mkdir()
        for item in music:
            (stock / item["filename"]).touch()
        (stock / "stock_manifest.json").write_text(
            json.dumps({"images": images, "music": music}), encoding="utf-8"
        )
        themes = []
        assignments = {}
        for number in range(1, 101):
            identity = f"{number:03d}"
            directory = self.themes / identity
            directory.mkdir()
            assets = {role: f"{identity}/{role}.jpg" for role in roles}
            themes.append({"id": identity, "name": f"Theme {number}", "assets": assets})
            assignments[identity] = ["techy"]
            for role in roles:
                (directory / f"{role}.jpg").touch()
                (directory / f"{role}-preview.jpg").touch()
        (self.themes / "catalog.json").write_text(
            json.dumps({"version": 1, "themes": themes}), encoding="utf-8"
        )
        self.categories = {
            "version": 1,
            "categories": [{"id": "techy", "name": "Techy", "description": "Machinery.", "facet": "Style"}],
            "assignments": assignments,
        }
        self._write_categories()

    def _write_categories(self):
        (self.themes / "categories.json").write_text(
            json.dumps(self.categories), encoding="utf-8"
        )

    def _validate(self):
        with (
            mock.patch.object(build_release, "PROJECT_ROOT", self.root),
            mock.patch("PIL.Image.open", side_effect=_FixtureImage),
        ):
            build_release._validate_stock_resources()

    def test_valid_category_metadata_is_an_approved_stock_resource(self):
        self._validate()

    def test_release_requires_category_metadata_even_when_runtime_allows_missing(self):
        (self.themes / "categories.json").unlink()
        with self.assertRaisesRegex(build_release.ReleaseValidationError, "Missing stock theme category metadata"):
            self._validate()

    def test_release_rejects_unknown_category_assignments(self):
        self.categories["assignments"]["100"] = ["not-defined"]
        self._write_categories()
        with self.assertRaisesRegex(build_release.ReleaseValidationError, "Invalid stock theme pack"):
            self._validate()

    def test_release_still_rejects_unexpected_theme_resources(self):
        (self.themes / "notes.txt").write_text("Not a release resource.", encoding="utf-8")
        with self.assertRaisesRegex(build_release.ReleaseValidationError, "Unexpected files"):
            self._validate()

    def test_existing_manifest_packages_category_metadata_on_both_platforms(self):
        manifest = build_release._load_json(build_release.MANIFEST_PATH)
        manifest["application_resources"] = {}
        manifest["prompt_writer_files"] = []
        manifest["data_files"] = []
        manifest["binaries"] = []
        manifest["macos"]["binaries"] = []
        manifest["data_directories"] = [
            entry for entry in manifest["data_directories"]
            if entry["source"] == "resources/stock/themes"
        ]
        for platform in ("win32", "darwin"):
            with self.subTest(platform=platform), mock.patch.object(build_release, "PROJECT_ROOT", self.root):
                payload = build_release._expected_payload_destinations(manifest, platform)
                self.assertEqual(
                    payload["resources/stock/themes/categories.json"],
                    self.themes / "categories.json",
                )


if __name__ == "__main__":
    unittest.main()
