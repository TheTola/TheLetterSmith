from pathlib import Path
import shutil
import tempfile
import time
import unittest
from unittest.mock import patch
import zipfile

from PySide6 import QtCore, QtGui, QtTest, QtWidgets
from PIL import Image
from Image_tab import ImageTab, StockImageDialog
from forge_render import export_render
from page_artwork import PageArtworkController
from project_consumers import project_legacy_views
from project_model import PAGE_TYPES, create_project
from project_paths import application_paths
from project_session import get_project_session, release_project_session
from recent_media import recent_type_images
from stock_theme_catalog import ROLES, load_stock_themes
from ui_dialogs import LetterSmithConfirmationDialog

class StockThemeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        cls.themes = load_stock_themes(Path(__file__).resolve().parents[1] / "resources/stock/themes", strict=True)

    def setUp(self):
        self.tab = None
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
        if self.tab is not None:
            self.tab.shutdown(timeout_ms=20000)
            self.tab.close()
            self.tab.deleteLater()
            QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)
        release_project_session(self.root)
        self.temp.cleanup()

    def _wait_for_import(self, tab):
        timer = QtCore.QDeadlineTimer(20000)
        while tab._image_import_thread is not None and not timer.hasExpired():
            self.app.processEvents()
            time.sleep(0.01)
        self.assertIsNone(tab._image_import_thread, tab.status.text())

    def test_actual_picker_search_and_apply_theme_then_export(self):
        originals = {}
        for index, page in enumerate(self.pages):
            asset_name = f"original-{page['type']}.png"
            source = self.root / asset_name
            Image.new("RGB", (24, 36), (40 + 25 * index, 60, 120)).save(source)
            self.session.project.update_artwork(page["id"], {"asset": asset_name, "media_type": "image/png"})
            originals[page["id"]] = source.read_bytes()
        self.session.save(sync_workspace=False)
        self.tab = tab = ImageTab(self.root)
        tab.resize(1000, 700)

        def choose_complete_theme(prompt):
            self.assertEqual(prompt.primary_button.text(), "This image")
            self.assertEqual(prompt.secondary_button.text(), "Complete theme")
            prompt.secondary_button.click()
            return prompt.result()

        before = self.session.project.to_dict()
        with patch("images_workspace.application_paths", return_value=application_paths()):
            tab._stock_selected()
            picker = tab._artwork_picker
            tab._stock_selected()
            self.assertIs(tab._artwork_picker, picker)
        self.app.processEvents()
        self.assertTrue(picker.isVisible())
        self.assertEqual(picker._images.count(), 100)
        self.assertEqual([picker.sources.tabText(i) for i in range(picker.sources.count())],
                         ["Recent", "Stock", "Browse Files"])
        view = picker._images
        number_role = view.itemDelegate().number_role
        self.assertEqual([theme.identity for theme in self.themes[:6]], ["001", "002", "006", "003", "004", "010"])
        self.assertEqual([view.item(index).data(number_role) for index in range(100)], list(range(1, 101)))
        self.assertEqual(view.item(2).text(), self.themes[2].name)
        rects = [view.visualItemRect(view.item(index)) for index in range(4)]
        self.assertEqual(len({rect.top() for rect in rects}), 1, rects)
        self.assertEqual(len({rect.left() for rect in rects}), 4, rects)
        self.assertTrue(all(view.viewport().rect().contains(rect) for rect in rects), rects)
        self.assertLess(picker.fit_preview.width(), view.width() // 2)
        self.assertEqual(picker.height(), min(475, picker.screen().availableGeometry().height() - 60))
        search = next(edit for edit in picker.findChildren(QtWidgets.QLineEdit)
                      if edit.accessibleName() == "Search stock images")
        search.setText("verdigris")
        self.assertEqual(view.count(), 1)
        self.assertEqual(view.item(0).data(number_role), 100)
        self.assertEqual(picker.fit_title.text(), self.themes[-1].name)
        self.assertTrue(picker.apply_button.isEnabled())
        with patch("Image_tab.LetterSmithConfirmationDialog.exec", choose_complete_theme):
            picker.apply_button.click()
        self.assertIsNone(tab._artwork_picker)
        self.assertIsNotNone(tab._image_import_thread)
        self._wait_for_import(tab)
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
            recent = recent_type_images(self.root, page["type"])
            self.assertEqual(Path(recent[0][0]).read_bytes(), originals[page["id"]])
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
        for page in after["pages"]:
            self.assertTrue(tab.restore_page_image(page["id"]))
            self.assertEqual(tab.artwork.resolve_asset(page["id"]).read_bytes(), originals[page["id"]])

    def test_stock_choice_can_apply_only_the_selected_role(self):
        theme = self.themes[0]
        path = theme.artwork("wall")
        dialog = StockImageDialog("Letter", (path,), stock_themes=(theme,), start_source="stock")
        try:
            with patch("Image_tab.LetterSmithConfirmationDialog.exec", return_value=QtWidgets.QDialog.Rejected):
                dialog.apply_button.click()
                self.assertIsNone(dialog.selected_path())

            def choose_single(prompt):
                prompt.primary_button.click()
                return prompt.result()

            with patch("Image_tab.LetterSmithConfirmationDialog.exec", choose_single):
                dialog.apply_button.click()
            self.assertEqual(dialog.selected_path(), path)
            self.assertIsNone(dialog.selected_theme())
        finally:
            dialog.close()

    def test_modeless_browse_keeps_outside_app_click_and_accepts_file_drop(self):
        path = self.root / "dropped.png"
        Image.new("RGB", (120, 180)).save(path)
        window = QtWidgets.QWidget()
        window.setGeometry(self.app.primaryScreen().availableGeometry())
        outside = QtWidgets.QPushButton("An action in the main window", window)
        outside.move(8, 8)
        clicks = QtTest.QSignalSpy(outside.clicked)
        window.show()
        dialog = StockImageDialog("Cover", (), window, allow_browse=True, start_source="browse")
        try:
            with patch("Image_tab.QtWidgets.QFileDialog.getOpenFileName") as browse:
                dialog.show()
                self.app.processEvents()
                browse.assert_not_called()
            self.assertEqual(dialog.windowType(), QtCore.Qt.Dialog)
            self.assertIsNone(self.app.activeModalWidget())
            self.assertTrue(dialog.fit_title.isHidden())
            point = outside.mapTo(window, outside.rect().center())
            self.assertFalse(dialog.frameGeometry().contains(window.mapToGlobal(point)))
            QtTest.QTest.mouseClick(window.windowHandle(), QtCore.Qt.LeftButton, pos=point)
            self.assertEqual(clicks.count(), 1)
            self.assertTrue(dialog.isVisible())
            target = dialog._browse_drop_target
            mime = QtCore.QMimeData()
            mime.setUrls([QtCore.QUrl.fromLocalFile(str(path))])
            pos = target.rect().center()
            drag = QtGui.QDragEnterEvent(pos, QtCore.Qt.CopyAction, mime, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier)
            QtWidgets.QApplication.sendEvent(target, drag)
            self.assertTrue(drag.isAccepted())
            drop = QtGui.QDropEvent(QtCore.QPointF(pos), QtCore.Qt.CopyAction, mime, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier)
            QtWidgets.QApplication.sendEvent(target, drop)
            self.assertTrue(drop.isAccepted())
            self.assertEqual(dialog.fit_title.text(), path.stem)
            dialog.apply_button.click()
            self.assertEqual(dialog.selected_path(), path)
        finally:
            dialog.close()
            window.close()

    def test_project_restore_and_shutdown_close_the_live_picker(self):
        self.tab = tab = ImageTab(self.root)
        tab._browse_selected()
        picker = tab._artwork_picker
        self.assertTrue(picker.isVisible())
        self.session.replace(create_project(), asset_root=self.root)
        self.assertFalse(picker.isVisible())
        self.assertIsNone(tab._artwork_picker)

        with patch("images_workspace.application_paths", return_value=application_paths()):
            tab._stock_selected()
        picker = tab._artwork_picker
        original = LetterSmithConfirmationDialog.exec

        def restore_with_choice_open(choice):
            QtCore.QTimer.singleShot(0, choice, tab.prepare_for_project_restore)
            return original(choice)

        with patch.object(LetterSmithConfirmationDialog, "exec", restore_with_choice_open):
            picker.apply_button.click()
        self.assertFalse(picker.isVisible())
        self.assertIsNone(tab._artwork_picker)
        self.assertIsNone(tab._image_import_thread)

        tab._browse_selected()
        picker = tab._artwork_picker
        self.assertTrue(tab.shutdown())
        self.assertFalse(picker.isVisible())
        self.assertIsNone(tab._artwork_picker)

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
