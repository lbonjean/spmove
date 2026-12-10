import unittest
from unittest.mock import Mock
from uuid import uuid4

from author_resolution import DirectoryUnavailable, resolve_revisions


class AuthorTests(unittest.TestCase):
    def setUp(self):
        self.tenant = str(uuid4())
        self.submitter = {"systemId": "1234567890abcdef", "login": "submitter", "id": str(uuid4())}
        self.mapped = {"systemId": "1234567890abcdef", "login": "mapped", "id": str(uuid4())}
        self.rows = [{"label": "2.0", "authorId": "two"}, {"label": "1.1", "authorId": "one"},
                     {"label": "1.0", "authorId": "one"}]
        self.mapping = {self.tenant: {"one": self.mapped}}

    def resolve(self, lookup):
        return resolve_revisions(self.rows, self.tenant, self.mapping, self.submitter, lookup, lambda _: None)

    def test_reuses_site_resolution_for_revisions_and_records_unmapped_author(self):
        lookup = Mock(return_value=self.mapped)
        result = self.resolve(lookup)
        lookup.assert_called_once_with(self.mapped)
        self.assertEqual(result["1.0"]["destinationAuthorId"], self.mapped["id"])
        self.assertEqual(result["1.1"], result["1.0"])
        self.assertEqual(result["2.0"]["substitution"], "unmapped")
        self.assertEqual(result["2.0"]["destinationAuthorId"], self.submitter["id"])

    def test_confirmed_absent_target_uses_original_submitter(self):
        result = self.resolve(Mock(return_value=None))
        self.assertEqual(result["1.1"]["substitution"], "missing-target")
        self.assertEqual(result["1.1"]["sourceAuthorId"], "one")
        self.assertEqual(result["1.1"]["destinationAuthorId"], self.submitter["id"])

    def test_transient_error_cannot_become_substitution(self):
        lookup = Mock(side_effect=DirectoryUnavailable())
        with self.assertRaises(DirectoryUnavailable):
            self.resolve(lookup)
        self.assertEqual(lookup.call_count, 3)

    def test_tenant_mismatch_and_deleted_mapping_do_not_reuse_an_identity(self):
        other = str(uuid4())
        lookup = Mock(return_value=None)
        result = resolve_revisions(self.rows, other, self.mapping, self.submitter, lookup)
        lookup.assert_not_called()
        self.assertEqual(result["1.0"]["substitution"], "unmapped")
        removed = self.resolve(lookup)
        self.assertEqual(removed["1.0"]["substitution"], "missing-target")
