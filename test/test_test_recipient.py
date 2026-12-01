from pathlib import Path
import tempfile
import unittest
from unittest import mock

from recipient_identity import normalize_recipient_display_name
from recipient_registry import RecipientRegistry
from project_model import create_project
from project_repository import ProjectRepository
from settings_store import SettingsStore
from curtain_color import curtain_variant_rgbs, curtain_display_palette, _contrast_ratio


class TestRecipientBehavior(unittest.TestCase):
    def test_only_uppercase_test_is_preserved(self):
        self.assertEqual(normalize_recipient_display_name("TEST"), "TEST")
        for value in ("test", "Test", "tEsT"):
            self.assertEqual(normalize_recipient_display_name(value), "Test")

    def test_test_identity_does_not_collide_or_write_registry(self):
        with tempfile.TemporaryDirectory() as temp:
            registry = RecipientRegistry(temp)
            ordinary = registry.get_or_create("Test")
            before = registry.path.read_bytes()
            transient = registry.get_or_create("TEST")
            self.assertEqual(transient.display_name, "TEST")
            self.assertNotEqual(transient.recipient_id, ordinary.recipient_id)
            self.assertEqual(registry.path.read_bytes(), before)
            self.assertEqual(registry.get_or_create("test").display_name, "Test")

    def test_settings_are_shared_in_memory_and_can_resume_normal_saving(self):
        with tempfile.TemporaryDirectory() as temp:
            first = SettingsStore(temp)
            first.update_fields(recipient_name="Alice")
            before = first.path.read_bytes()
            second = SettingsStore(temp)
            first.update_fields(recipient_name="TEST", recipient_title="Trial")
            self.assertEqual(second.snapshot()["recipient_name"], "TEST")
            second.update_fields(recipient_title="Changed")
            self.assertEqual(first.snapshot()["recipient_title"], "Changed")
            self.assertEqual(first.path.read_bytes(), before)
            second.update_fields(recipient_name="Bob")
            self.assertEqual(first.snapshot()["recipient_name"], "Bob")
            self.assertIn('"Bob"', first.path.read_text())

    def test_repository_never_writes_test_and_preserves_previous_save(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            repository = ProjectRepository(root / "saved")
            project = create_project(("letter", "letter", "letter"), metadata={"recipient_name": "TEST"})
            result = repository.save(project, asset_root=root)
            self.assertEqual(result.revision, "")
            self.assertFalse(repository.directory.exists())
            project.update_project_data("metadata", {"recipient_name": "Test"})
            saved = repository.save(project, asset_root=root)
            before = {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()}
            project.update_project_data("metadata", {"recipient_name": "TEST"})
            repository.save(project, asset_root=root, expected_revision=saved.revision)
            after = {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()}
            self.assertEqual(after, before)

    def test_save_service_suppresses_manual_copy_and_autosave(self):
        from project_state import ProjectStateController
        from project_save import ProjectSaveService, ProjectNotReadyError
        from project_session import get_project_session, release_project_session
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            state = ProjectStateController(root)
            state.initialize()
            state.establish_project("TEST")
            service = ProjectSaveService(root, state)
            try:
                session = get_project_session(root)
                # Editor autosaves can skip workspace synchronization; settings
                # must still veto persistence before model metadata catches up.
                session.project.update_project_data("metadata", {"recipient_name": "Alice"})
                self.assertEqual(session.save(sync_workspace=False).revision, "")
                capture = service.capture_editable_save(copy=True)
                stored = service.commit_editable_save(capture)
                self.assertEqual(stored.revision, "")
                self.assertFalse(capture.directory.exists())
                self.assertFalse(service.complete_editable_save(capture, stored))
                self.assertFalse(service.can_save())
                with self.assertRaises(ProjectNotReadyError):
                    service.save_workspace_snapshot(reason="test")
                self.assertEqual(service.save_project(root / "export").revision, "")
                self.assertFalse((root / "export").exists())
                self.assertTrue(service.has_unsaved_editable_changes())
            finally:
                release_project_session(root)
                SettingsStore._transient_settings.pop(service.settings.path, None)

    def test_every_gray_curtain_label_has_readable_contrast(self):
        for gray in (0, 64, 112, 128, 148, 192, 255):
            variants = {style: (gray, gray, gray) for style in curtain_variant_rgbs(None)}
            for colors in curtain_display_palette(variants).values():
                self.assertGreaterEqual(_contrast_ratio(colors.background, colors.foreground), 4.5)

    def test_startup_menu_actions_follow_project_readiness(self):
        from Nexus import Nexus
        window = mock.Mock()
        window.project_lifecycle.busy = False
        for ready in (False, True, False):
            Nexus._update_project_menu_availability(window, ready)
            window.title_bar.new_project_action.setEnabled.assert_called_with(ready)
            window.title_bar.save_project_action.setEnabled.assert_called_with(ready)
            window.title_bar.curtain_menu.menuAction().setEnabled.assert_called_with(ready)


if __name__ == "__main__":
    unittest.main()
