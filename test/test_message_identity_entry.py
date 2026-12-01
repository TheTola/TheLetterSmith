import tempfile
import time
import threading
import unittest
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from PySide6 import QtCore, QtTest, QtWidgets
from Message_tab import MessageTab
from project_state import ProjectStateController
from project_session import release_project_session
from settings_store import SettingsStore
from url_reachability import UrlReachabilityChecker


class IdentityEntryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    @contextmanager
    def message(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            state = ProjectStateController(root)
            state.initialize()
            state.establish_project("Recipient", custom_capitalization=True)
            message = MessageTab(str(root), project_state=state)
            try:
                yield message, SettingsStore(root)
            finally:
                message._url_checker.cancel()
                message.deleteLater()
                self.app.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)
                self.app.processEvents()
                release_project_session(root)

    def test_fields_are_visible_without_button_and_enter_locks_all(self):
        with self.message() as (message, store):
            self.assertFalse(hasattr(message, "project_details_toggle"))
            self.assertFalse(message.title_recipient_container.isHidden())
            message.title_input.setText("A new title")
            message.title_input.editingFinished.emit()
            self.assertNotEqual(store.get("recipient_title"), "A new title")
            message.title_input.returnPressed.emit()
            self.assertEqual(store.get("recipient_title"), "A new title")
            self.assertTrue(message.title_input.isReadOnly())
            self.assertTrue(message.name_input.isReadOnly())
            self.assertFalse(message.url_input.isReadOnly())

    def test_detached_fields_commit_and_lock_together(self):
        with self.message() as (message, store):
            panel = message.create_identity_panel(None)
            from Message_tab import IdentityLineEdit
            fields = panel.findChildren(IdentityLineEdit)
            self.assertEqual(len(fields), 3)
            fields[0].setText("Detached title")
            fields[0].editingFinished.emit()
            self.assertNotEqual(store.get("recipient_title"), "Detached title")
            fields[0].returnPressed.emit()
            self.assertEqual(store.get("recipient_title"), "Detached title")
            self.assertTrue(fields[0].isReadOnly())
            self.assertTrue(fields[1].isReadOnly())
            fields[0].double_clicked.emit()
            self.assertFalse(fields[0].isReadOnly())
            self.assertFalse(message.title_input.isReadOnly())
            fields[2].setText("invalid link")
            fields[2].returnPressed.emit()
            feedback = panel.findChild(QtWidgets.QLabel, "IdentityFeedback")
            self.assertIn("valid HTTP", feedback.text())
            panel.deleteLater()
            self.app.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)
            self.assertEqual(message.title_input._identity_mirrors, [])
            message.set_published_page_url("https://example.com/published")

    def test_invalid_or_unreachable_url_does_not_replace_saved_link(self):
        with self.message() as (message, store):
            message.set_published_page_url("https://example.com/original")
            message._unlock_identity_field(message.url_input, "published_url")
            message.url_input.setText("not a URL")
            message.url_input.returnPressed.emit()
            self.assertEqual(store.get("published_page_url"), "https://example.com/original")
            self.assertFalse(message.url_input.isReadOnly())
            message.url_input.setText("https://example.com/missing")
            with mock.patch.object(message._url_checker, "check"):
                message.url_input.returnPressed.emit()
                self.assertFalse(message._save_settings())
                message._url_checker.finished.emit("https://example.com/missing", False)
            self.assertEqual(store.get("published_page_url"), "https://example.com/original")
            self.assertFalse(message.url_input.isReadOnly())

    def test_publication_corrects_draft_and_locks_confirmed_url(self):
        with self.message() as (message, store):
            message.url_input.setText("https://example.com/typo")
            with mock.patch.object(message._url_checker, "check"):
                message.url_input.returnPressed.emit()
                store.update_fields(published_page_url="https://example.com/published", publication_verified=True)
                message.set_published_page_url("https://example.com/published", persist=False)
                message._url_checker.finished.emit("https://example.com/typo", True)
            self.assertEqual(message.url_input.text(), "https://example.com/published")
            self.assertTrue(message.url_input.isReadOnly())
            self.assertTrue(store.get("publication_verified"))

    def test_late_validation_cannot_save_newer_edits(self):
        with self.message() as (message, store):
            message.url_input.setText("https://example.com/first")
            with mock.patch.object(message._url_checker, "check"):
                message.url_input.returnPressed.emit()
                message.url_input.setText("https://example.com/second")
                message._url_checker.finished.emit("https://example.com/first", True)
            self.assertFalse(store.get("published_page_url"))
            self.assertFalse(message.url_input.isReadOnly())

    def test_reachability_accepts_success_rejects_404_and_falls_back_to_get(self):
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass
            def do_HEAD(self):
                self.send_response(405 if self.path == "/fallback" else 404 if self.path == "/missing" else 200)
                self.end_headers()
            def do_GET(self):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"ok")
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        checker = UrlReachabilityChecker()
        try:
            for route, accepted in (("/ok", True), ("/missing", False), ("/fallback", True)):
                spy = QtTest.QSignalSpy(checker.finished)
                checker.check(f"http://127.0.0.1:{server.server_port}{route}")
                deadline = time.monotonic() + 4
                while not spy.count() and time.monotonic() < deadline:
                    self.app.processEvents()
                    time.sleep(0.01)
                self.assertEqual(spy.count(), 1)
                self.assertEqual(spy.at(0)[1], accepted)
        finally:
            checker.cancel()
            checker.deleteLater()
            server.shutdown()
            server.server_close()
            thread.join()
