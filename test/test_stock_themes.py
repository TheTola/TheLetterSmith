from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from PySide6 import QtCore, QtWidgets
from PIL import Image
from Image_tab import ImageTab, StockImageDialog
from forge_render import export_render
from page_artwork import PageArtworkController
from project_consumers import project_legacy_views
from project_model import PAGE_TYPES, create_project
from project_paths import application_paths
from project_session import get_project_session, release_project_session
from stock_theme_catalog import ROLES, load_stock_themes

class StockThemeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        cls.themes = load_stock_themes(Path(__file__).resolve().parents[1] / "resources/stock/themes", strict=True)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name).resolve()
        self.session = get_project_session(self.root)
        self.session.replace(create_project(), asset_root=self.root)
        self.pages = self.session.project.pages
        self.letter = self.pages[2]["id"]
        self.session.project.update_message(self.letter, {**self.session.project.get_message(self.letter), "html": "<p>Keep my message</p>"})
        project_legacy_views(self.session)
        self.session.save(sync_workspace=False)

    def tearDown(self):
        release_project_session(self.root)
        self.temp.cleanup()

    def test_actual_picker_search_and_apply_theme_then_export(self):
        tab = ImageTab(self.root)
        tab.resize(1000, 700)
        original = StockImageDialog.exec

        def picker(dialog):
            self.assertEqual(dialog._images.count(), 103)
            self.assertEqual(dialog._theme_images.count(), 100)
            dialog.sources.setCurrentWidget(dialog._themes_widget)
            search = next(edit for edit in dialog.findChildren(QtWidgets.QLineEdit)
                          if edit.accessibleName() == "Search complete themes")
            search.setText("verdigris")
            self.assertEqual(dialog._theme_images.count(), 1)
            self.assertTrue(dialog.apply_button.isEnabled())
            QtCore.QTimer.singleShot(0, dialog.accept)
            return original(dialog)

        before = self.session.project.to_dict()
        with patch("images_workspace.application_paths", return_value=application_paths()):
            with patch.object(StockImageDialog, "exec", picker):
                tab._stock_selected()
        after = self.session.project.to_dict()
        for old, page in zip(before["pages"], after["pages"]):
            self.assertEqual(old["id"], page["id"])
            self.assertEqual(old["message"], page["message"])
            self.assertEqual(old["design_overrides"], page["design_overrides"])
            role = PAGE_TYPES[page["type"]].artwork_template
            source = self.themes[-1].artwork(role)
            asset = tab.artwork.resolve_asset(page["id"])
            self.assertTrue(asset.resolve().is_relative_to(self.session.asset_root.resolve()) or asset.resolve().is_relative_to(self.root), str(asset))
            with Image.open(asset) as saved, Image.open(source) as expected:
                self.assertEqual(saved.size, (2048, 3072))
                self.assertEqual(saved.convert("RGB").tobytes(), expected.tobytes())
        self.assertEqual(before["sound"], after["sound"])
        import generate
        source_paths = application_paths()
        shutil.copytree(source_paths.app_resource_path("controls"),
                        self.root / generate.USER_CONTROLS_DIR, dirs_exist_ok=True)
        banner = self.root / generate.APP_BANNER_PATH
        banner.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source_paths.resource_path(generate.APP_BANNER_PATH), banner)
        shutil.copytree(source_paths.app_resource_path("sounds"), self.root / "gallery/app/sounds",
                        dirs_exist_ok=True)
        path = export_render(self.session, self.root / "test.zip")
        with zipfile.ZipFile(path) as exported:
            self.assertIsNone(exported.testzip())
            self.assertTrue(any(name.endswith("index.html") for name in exported.namelist()))
            self.assertGreaterEqual(sum(name.endswith("/artwork.png") for name in exported.namelist()), 4)
        tab.shutdown()
        tab.close()
        tab.deleteLater()
        QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)

    def test_corrupt_image_does_not_apply_partial_theme(self):
        controller = PageArtworkController(self.session)
        targets = [controller.capture_target(page["id"]) for page in self.pages]
        files = {page["id"]: self.themes[0].artwork(role) for page, role in zip(self.pages, ROLES)}
        bad = self.root / "corrupt.jpg"
        bad.write_bytes(b"not an image")
        files[self.pages[-1]["id"]] = bad
        before = self.session.project.to_dict()
        with self.assertRaises(OSError):
            controller.apply_stock_theme(targets, files)
        self.assertEqual(self.session.project.to_dict(), before)
        self.assertEqual(list(self.root.glob(".artwork-import-*")), [])
