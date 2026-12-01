import unittest
from project_status import project_status_text

class ProjectStatusTests(unittest.TestCase):
    def test_local_save_is_not_publication(self):
        self.assertEqual(project_status_text({}, unsaved=False), "Saved on this computer · Not published")
        self.assertEqual(project_status_text({}, unsaved=True), "Unsaved changes · Not published")

    def test_manual_link_is_not_verified_publication(self):
        self.assertIn("publication unverified", project_status_text({"published_page_url": "https://example.com"}, unsaved=False))

    def test_test_never_claims_persistence(self):
        self.assertEqual(project_status_text({"recipient_name": "TEST"}, unsaved=False), "TEST · temporary")

    def test_verified_publication_is_independent_of_local_save(self):
        state = {"published_page_url": "https://ada.github.io/letter/", "published_public_path": "letter",
                 "published_at": "2026-11-24T12:00:00+00:00", "publication_provider": "github_pages",
                 "publication_verified": True, "published_source_fingerprint": "fingerprint",
                 "published_github_owner": "ada", "published_github_repository": "ada.github.io"}
        self.assertEqual(project_status_text(state, unsaved=True), "Unsaved changes · Published online")
