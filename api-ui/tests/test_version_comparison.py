import unittest

from version_comparison import compare_versions, compare_selected


class ComparisonTests(unittest.TestCase):
    def setUp(self):
        self.source = [{"label": "1.1", "authorId": "source-user", "utc": "2026-01-01T10:00:00.1000000Z",
                        "bytes": 7, "sha256": "abc"}]
        self.target = [dict(self.source[0], authorId="submitter", utc="2026-01-01T11:00:00.1+01:00")]
        self.resolved = {"1.1": {"destinationAuthorId": "submitter"}}

    def test_verifies_resolved_user_and_equal_utc_instant(self):
        self.assertTrue(compare_versions(self.source, self.target, self.resolved)["verified"])

    def test_reports_duplicate_hash_and_submicrosecond_timestamp_mismatch(self):
        changed = dict(self.target[0], sha256="wrong", utc="2026-01-01T10:00:00.1000001Z")
        result = compare_versions(self.source, [changed, changed], self.resolved)
        self.assertFalse(result["verified"])
        self.assertEqual({d["field"] for d in result["differences"]}, {"count", "duplicate", "sha256", "utc"})

    def test_reports_unexpected_and_missing_labels(self):
        result = compare_versions(self.source, [dict(self.target[0], label="2.0")], self.resolved)
        self.assertEqual({d["field"] for d in result["differences"]}, {"missing", "unexpected"})

    def test_current_only_allows_native_numbering_but_still_checks_content_author_time_and_count(self):
        native = dict(self.target[0],label="1.0")
        self.assertTrue(compare_selected(self.source,[native],self.resolved,"current")["verified"])
        self.assertFalse(compare_selected(self.source,[dict(native,sha256="changed")],self.resolved,"current")["verified"])
        self.assertFalse(compare_selected(self.source,[native,native],self.resolved,"current")["verified"])
