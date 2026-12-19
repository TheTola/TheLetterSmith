from copy import deepcopy
from dataclasses import FrozenInstanceError
import json
from pathlib import Path
import tempfile
import unittest

from stock_theme_catalog import (
    CATEGORIES_FILENAME, ROLES, StockTheme, load_stock_categories,
    load_stock_themes, theme_matches_categories,
)


PACK = Path(__file__).resolve().parents[1] / "resources/stock/themes"


class BundledStockCategoryTests(unittest.TestCase):
    def test_all_100_themes_have_portable_categories_without_reordering(self):
        themes = load_stock_themes(PACK, strict=True)
        categories = load_stock_categories(PACK, strict=True)
        manifest = json.loads((PACK / "catalog.json").read_text(encoding="utf-8-sig"))
        self.assertEqual([theme.identity for theme in themes],
                         [row["id"] for row in manifest["themes"]])
        self.assertEqual({theme.identity for theme in themes},
                         {f"{i:03d}" for i in range(1, 101)})
        self.assertEqual(len(categories), 33)
        category_ids = {category.identity for category in categories}
        self.assertTrue(all(theme.categories for theme in themes))
        self.assertTrue(all(set(theme.categories) <= category_ids for theme in themes))
        clock_garden = next(theme for theme in themes if theme.identity == "100")
        self.assertEqual(clock_garden.categories,
                         ("techy", "steampunk", "nature", "garden", "botanical"))
        self.assertEqual(next(category.name for category in categories
                              if category.identity == "techy"), "Techy")
        for category in categories:
            self.assertTrue(category.description)
            self.assertTrue(category.facet)
        metadata = (PACK / CATEGORIES_FILENAME).read_text(encoding="utf-8")
        self.assertNotIn("C:\\", metadata)
        self.assertNotIn("/Users/", metadata)

    def test_category_filters_support_intersection_and_union(self):
        themes = load_stock_themes(PACK, strict=True)
        intersection = {theme.identity for theme in themes
                        if theme_matches_categories(theme, ("techy", "botanical"))}
        self.assertEqual(intersection, {"100"})
        union = {theme.identity for theme in themes
                 if theme_matches_categories(theme, ("steampunk", "winter"), match="any")}
        self.assertEqual(union, {"012", "033", "041", "077", "096", "100"})
        self.assertTrue(all(theme_matches_categories(theme, (), match="any") for theme in themes))
        self.assertTrue(all(theme_matches_categories(theme, (), match="all") for theme in themes))


class OptionalStockCategoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self._write_pack(("001", "002", "003"))
        self.metadata = {
            "version": 1,
            "categories": [
                {"id": "nature", "name": "Nature", "description": "Natural subjects.", "facet": "Subject"},
                {"id": "garden", "name": "Garden", "description": "Cultivated planting.", "facet": "Setting"},
                {"id": "techy", "name": "Techy", "description": "Visible engineering.", "facet": "Style"},
            ],
            "assignments": {"001": ["techy", "garden"], "002": ["nature"], "003": []},
        }

    def _write_pack(self, identities):
        rows = []
        for identity in identities:
            folder = self.root / identity
            folder.mkdir(exist_ok=True)
            for role in ROLES:
                (folder / f"{role}.jpg").touch()
                (folder / f"{role}-preview.jpg").touch()
            rows.append({"id": identity, "name": f"Theme {identity}",
                         "assets": {role: f"{identity}/{role}.jpg" for role in ROLES}})
        (self.root / "catalog.json").write_text(
            json.dumps({"version": 1, "themes": rows}), encoding="utf-8")

    def _write_metadata(self, value):
        (self.root / CATEGORIES_FILENAME).write_text(json.dumps(value), encoding="utf-8")

    def test_missing_metadata_preserves_older_packs_including_strict_mode(self):
        self.assertEqual(load_stock_categories(self.root), ())
        self.assertEqual(load_stock_categories(self.root, strict=True), ())
        self._write_pack(tuple(f"{i:03d}" for i in range(1, 101)))
        themes = load_stock_themes(self.root, strict=True)
        self.assertEqual(len(themes), 100)
        self.assertTrue(all(theme.categories == () for theme in themes))

    def test_sparse_assignments_keep_uncategorized_artwork_available(self):
        self.metadata["assignments"] = {"001": ["techy", "garden"]}
        self._write_metadata(self.metadata)
        categories = load_stock_categories(self.root, strict=True)
        themes = load_stock_themes(self.root)
        self.assertEqual([theme.identity for theme in themes], ["001", "002", "003"])
        self.assertEqual([theme.categories for theme in themes], [("techy", "garden"), (), ()])
        self.assertEqual([category.identity for category in categories], ["nature", "garden", "techy"])
        with self.assertRaises(FrozenInstanceError):
            categories[0].name = "Changed"

    def test_unavailable_artwork_does_not_invalidate_other_themes_categories(self):
        self._write_metadata(self.metadata)
        (self.root / "002/letter.jpg").unlink()
        themes = load_stock_themes(self.root)
        self.assertEqual([theme.identity for theme in themes], ["001", "003"])
        self.assertEqual(themes[0].categories, ("techy", "garden"))
        self.assertEqual(len(load_stock_categories(self.root, strict=True)), 3)

    def test_malformed_optional_metadata_keeps_artwork_and_strict_validation_rejects_it(self):
        cases = {}
        for name, changes in (
            ("unsupported version", {"version": 2}),
            ("boolean version", {"version": True}),
            ("category list is an object", {"categories": {}}),
            ("assignments are a list", {"assignments": []}),
            ("unknown theme", {"assignments": {"999": ["nature"]}}),
            ("malformed theme identity", {"assignments": {"1": ["nature"]}}),
            ("unknown category", {"assignments": {"001": ["unknown"]}}),
            ("duplicate assignment", {"assignments": {"001": ["nature", "nature"]}}),
            ("assignment is a string", {"assignments": {"001": "nature"}}),
            ("non-string assignment", {"assignments": {"001": [1]}}),
        ):
            value = deepcopy(self.metadata)
            value.update(changes)
            cases[name] = json.dumps(value).encode("utf-8")
        for field, invalid in (("id", "../nature"), ("name", " "),
                               ("description", []), ("facet", None)):
            value = deepcopy(self.metadata)
            value["categories"][0][field] = invalid
            cases[f"invalid category {field}"] = json.dumps(value).encode("utf-8")
        value = deepcopy(self.metadata)
        value["categories"].append(deepcopy(value["categories"][0]))
        cases["duplicate category identity"] = json.dumps(value).encode("utf-8")
        value = deepcopy(self.metadata)
        value["categories"][1]["name"] = " nature "
        cases["duplicate category name"] = json.dumps(value).encode("utf-8")
        duplicate_keys = json.dumps(self.metadata).replace(
            '"001": ["techy", "garden"]', '"001": ["techy"], "001": ["garden"]')
        cases["duplicate JSON assignment key"] = duplicate_keys.encode("utf-8")
        cases["invalid JSON"] = b"{"
        cases["invalid UTF-8"] = b"\xff"
        for name, content in cases.items():
            with self.subTest(name=name):
                (self.root / CATEGORIES_FILENAME).write_bytes(content)
                self.assertEqual(load_stock_categories(self.root), ())
                themes = load_stock_themes(self.root)
                self.assertEqual([theme.identity for theme in themes], ["001", "002", "003"])
                self.assertTrue(all(theme.categories == () for theme in themes))
                with self.assertRaises((ValueError, TypeError, KeyError)):
                    load_stock_categories(self.root, strict=True)

    def test_strict_theme_loader_rejects_bad_metadata_after_validating_complete_artwork(self):
        self._write_pack(tuple(f"{i:03d}" for i in range(1, 101)))
        self.metadata["assignments"]["001"] = ["unknown"]
        self._write_metadata(self.metadata)
        with self.assertRaisesRegex(ValueError, "category"):
            load_stock_themes(self.root, strict=True)
        self.assertEqual(len(load_stock_themes(self.root)), 100)

    def test_filter_defaults_and_invalid_selection(self):
        theme = StockTheme("001", "Older theme", self.root / "001")
        self.assertEqual(theme.categories, ())
        self.assertTrue(theme_matches_categories(theme, ()))
        self.assertFalse(theme_matches_categories(theme, ("nature",)))
        with self.assertRaises(ValueError):
            theme_matches_categories(theme, (), match="some")
        with self.assertRaises(TypeError):
            theme_matches_categories(theme, "nature")
        with self.assertRaises(TypeError):
            theme_matches_categories(theme, (1,))


if __name__ == "__main__":
    unittest.main()
