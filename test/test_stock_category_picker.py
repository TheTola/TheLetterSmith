"""Category filtering in the stock picker, without opening a saved letter."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PySide6 import QtCore, QtGui, QtTest, QtWidgets

from Image_tab import StockImageDialog
from stock_theme_catalog import load_stock_categories, load_stock_themes


class StockCategoryPickerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        cls.resources = Path(__file__).resolve().parents[1] / "resources/stock"
        cls.themes = load_stock_themes(cls.resources / "themes", strict=True)
        cls.categories = load_stock_categories(cls.resources / "themes", strict=True)

    def setUp(self):
        self.dialogs = []
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self):
        for dialog in reversed(self.dialogs):
            dialog.close()
            dialog.deleteLater()
        QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)
        self.app.processEvents()
        self.temp.cleanup()

    def dialog(self, *, extra_paths=(), extra_labels=(), **options):
        paths = tuple(theme.artwork("cover") for theme in self.themes) + extra_paths
        labels = tuple(theme.name for theme in self.themes) + extra_labels
        defaults = {
            "stock_labels": labels,
            "stock_thumbnails": {
                theme.artwork("cover"): theme.thumbnail("cover") for theme in self.themes
            },
            "stock_themes": self.themes,
            "stock_categories": self.categories,
            "allow_browse": True,
            "start_source": "stock",
        }
        defaults.update(options)
        dialog = StockImageDialog("Cover", paths, **defaults)
        self.dialogs.append(dialog)
        return dialog

    @staticmethod
    def paths(dialog):
        return tuple(Path(dialog._images.item(row).data(QtCore.Qt.UserRole))
                     for row in range(dialog._images.count()))

    def identities(self, dialog):
        return tuple(path.parent.name for path in self.paths(dialog))

    @staticmethod
    def select_categories(dialog, *identities):
        for identity in identities:
            dialog.category_filters.buttons[identity].click()

    def personal_image(self, name):
        path = self.root / name
        image = QtGui.QImage(24, 36, QtGui.QImage.Format_RGB32)
        image.fill(QtGui.QColor("#547e91"))
        self.assertTrue(image.save(str(path)))
        return path

    def test_initial_catalog_and_collapsible_category_controls(self):
        dialog = self.dialog()
        filters = dialog.category_filters
        self.assertEqual(dialog._images.count(), 100)
        self.assertEqual(set(self.identities(dialog)), {f"{number:03d}" for number in range(1, 101)})
        self.assertEqual(filters.selected_categories, ())
        self.assertEqual(filters.match_mode, "all")
        self.assertEqual(filters.match_combo.currentData(), "all")
        self.assertTrue(filters.panel.isHidden())
        self.assertTrue(dialog.stock_empty.isHidden())
        self.assertRegex(dialog.stock_results.text(), r"\b100\b")

        filters.toggle_button.click()
        self.assertFalse(filters.panel.isHidden())
        changes = QtTest.QSignalSpy(filters.changed)
        self.select_categories(dialog, "techy")
        self.assertGreater(changes.count(), 0)
        count = dialog._images.count()
        filters.toggle_button.click()
        self.assertTrue(filters.panel.isHidden())
        self.assertEqual(filters.selected_categories, ("techy",))
        self.assertEqual(dialog._images.count(), count)

    def test_narrow_expanded_panel_fits_and_keeps_literal_accessible_category_names(self):
        dialog = self.dialog()
        dialog.setFont(QtGui.QFont("Segoe UI", 10))
        dialog.show()
        self.app.processEvents()
        filters = dialog.category_filters
        filters.toggle_button.click()
        dialog.resize(720, 640)
        self.app.processEvents()
        self.assertLessEqual(dialog.width(), 720)
        self.assertTrue(filters.panel.isVisible())
        scroll = filters.panel.findChild(QtWidgets.QScrollArea)
        self.assertIsNotNone(scroll)
        self.assertEqual(scroll.horizontalScrollBar().maximum(), 0)
        self.assertLessEqual(scroll.widget().width(), scroll.viewport().width())

        definitions = {category.identity: category for category in self.categories}
        self.assertIn("&", definitions["books-writing"].name)
        for identity, button in filters.buttons.items():
            with self.subTest(category=identity):
                name = definitions[identity].name
                self.assertEqual(button.accessibleName(), name)
                self.assertEqual(button.text(), name.replace("&", "&&"))
                left = button.mapTo(scroll.widget(), QtCore.QPoint()).x()
                self.assertGreaterEqual(left, 0)
                self.assertLessEqual(left + button.width(), scroll.viewport().width())

    def test_all_intersects_categories_and_any_unites_without_duplicates(self):
        dialog = self.dialog()
        self.select_categories(dialog, "techy", "botanical")
        self.assertEqual(set(dialog.category_filters.selected_categories), {"techy", "botanical"})
        self.assertEqual(self.identities(dialog), ("100",))
        self.assertTrue(dialog.apply_button.isEnabled())

        combo = dialog.category_filters.match_combo
        self.assertGreaterEqual(combo.findData("any"), 0)
        combo.setCurrentIndex(combo.findData("any"))
        self.assertEqual(dialog.category_filters.match_mode, "any")
        identities = self.identities(dialog)
        self.assertEqual(len(identities), 40)
        self.assertEqual(len(set(identities)), 40)
        self.assertIn("100", identities)

        combo.setCurrentIndex(combo.findData("all"))
        self.assertEqual(self.identities(dialog), ("100",))

    def test_search_combines_with_categories_and_clear_preserves_search(self):
        dialog = self.dialog()
        dialog.stock_search.setText("verdigris")
        self.select_categories(dialog, "techy")
        self.assertEqual(self.identities(dialog), ("100",))
        dialog.category_filters.clear_button.click()
        self.assertEqual(dialog.category_filters.selected_categories, ())
        self.assertEqual(dialog.stock_search.text(), "verdigris")
        self.assertEqual(self.identities(dialog), ("100",))
        dialog.stock_search.clear()
        self.assertEqual(dialog._images.count(), 100)

    def test_empty_results_show_recovery_message_and_disable_apply(self):
        dialog = self.dialog()
        self.select_categories(dialog, "techy")
        dialog.stock_search.setText("no-such-stock-theme-71943")
        self.assertEqual(dialog._images.count(), 0)
        self.assertIsNone(dialog._images.currentItem())
        self.assertIsNone(dialog._candidate)
        self.assertFalse(dialog.stock_empty.isHidden())
        self.assertTrue(dialog.stock_empty.text().strip())
        self.assertRegex(dialog.stock_results.text(), r"\b0\b")
        self.assertFalse(dialog.apply_button.isEnabled())

        dialog.category_filters.clear_button.click()
        self.assertEqual(dialog._images.count(), 0)
        self.assertFalse(dialog.apply_button.isEnabled())
        dialog.stock_search.clear()
        self.assertEqual(dialog._images.count(), 100)
        self.assertTrue(dialog.stock_empty.isHidden())
        self.assertTrue(dialog.apply_button.isEnabled())

    def test_narrowing_retains_a_selected_candidate_that_still_matches(self):
        dialog = self.dialog()
        theme = next(theme for theme in self.themes if theme.identity == "100")
        path = theme.artwork("cover")
        dialog._images.setCurrentRow(self.paths(dialog).index(path))
        self.assertEqual(dialog._candidate, path)
        for category in ("techy", "botanical"):
            self.select_categories(dialog, category)
            self.assertEqual(dialog._candidate, path)
            self.assertEqual(Path(dialog._images.currentItem().data(QtCore.Qt.UserRole)), path)
            self.assertEqual(dialog.fit_title.text(), theme.name)
            self.assertTrue(dialog.apply_button.isEnabled())

    def test_single_page_choice_still_filters_and_applies_without_theme_prompt(self):
        dialog = self.dialog(allow_complete_theme=False)
        self.select_categories(dialog, "techy", "botanical")
        self.assertEqual(self.identities(dialog), ("100",))
        path = self.paths(dialog)[0]
        with patch("Image_tab.LetterSmithConfirmationDialog.exec") as confirmation:
            dialog.apply_button.click()
        confirmation.assert_not_called()
        self.assertEqual(dialog.result(), QtWidgets.QDialog.Accepted)
        self.assertEqual(dialog.selected_path(), path)
        self.assertIsNone(dialog.selected_theme())

    def test_uncategorized_legacy_image_is_only_available_without_category_filters(self):
        legacy = self.resources / "images/cover/stock cover 1.png"
        self.assertTrue(legacy.is_file())
        dialog = self.dialog(extra_paths=(legacy,), extra_labels=("Legacy stock image",))
        self.assertEqual(dialog._images.count(), 101)
        self.assertIn(legacy, self.paths(dialog))
        self.select_categories(dialog, "techy")
        self.assertNotIn(legacy, self.paths(dialog))
        dialog.category_filters.clear_button.click()
        self.assertEqual(dialog._images.count(), 101)
        self.assertIn(legacy, self.paths(dialog))

    def test_stock_filters_do_not_change_recent_artwork_or_its_selection(self):
        recent = self.personal_image("recent.png")
        dialog = self.dialog(recent_paths=(recent,), recent_labels=("My recent artwork",),
                             start_source="recent")
        self.assertEqual([dialog.sources.tabText(index) for index in range(dialog.sources.count())],
                         ["Recent", "Stock", "Browse Files"])
        self.assertEqual(dialog._candidate, recent)
        self.select_categories(dialog, "techy", "botanical")
        dialog.stock_search.setText("no-such-stock-theme-71943")
        self.assertEqual(dialog._images.count(), 0)
        self.assertEqual(dialog._recent_images.count(), 1)
        self.assertEqual(dialog._recent_images.item(0).text(), "My recent artwork")
        self.assertEqual(dialog.sources.currentIndex(), 0)
        self.assertEqual(dialog._candidate, recent)
        self.assertTrue(dialog.apply_button.isEnabled())
        dialog.apply_button.click()
        self.assertEqual(dialog.selected_path(), recent)

    def test_stock_filters_do_not_limit_browsed_artwork(self):
        browsed = self.personal_image("browsed.png")
        with patch("Image_tab.QtWidgets.QFileDialog.getOpenFileName",
                   return_value=(str(browsed), "PNG image (*.png)")) as chooser:
            dialog = self.dialog(start_source="browse")
            self.select_categories(dialog, "techy", "botanical")
            dialog.stock_search.setText("no-such-stock-theme-71943")
            chooser.assert_not_called()
            dialog._browse_drop_target.click()
            chooser.assert_called_once()
        self.assertEqual(dialog._images.count(), 0)
        self.assertIs(dialog.sources.currentWidget(), dialog._browse_tab)
        self.assertEqual(dialog._candidate, browsed)
        self.assertTrue(dialog.apply_button.isEnabled())
        dialog.apply_button.click()
        self.assertEqual(dialog.selected_path(), browsed)
        self.assertIsNone(dialog.selected_theme())


if __name__ == "__main__":
    unittest.main()
