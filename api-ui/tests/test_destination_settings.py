from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

from destination_settings import restore_parser
from document_import import ImportFailure


class RestorationTests(TestCase):
    def setUp(self):
        self.job = Mock(site="https://target.sharepoint.com/sites/test")
        self.job.state = dict(kind="library",parserrestore="pending",destdrive="drive",destname="Test%20library")
        self.listing = dict(id=str(uuid4()))
        self.fields = dict(Title="Test library",BaseTemplate=101,ParserDisabled=True)
        self.fields["odata.etag"] = '"10"'

    def test_only_pending_setting_with_an_exact_tag_can_be_restored_and_is_verified(self):
        self.job.request.side_effect = [self.listing,self.fields,{},dict(self.fields,ParserDisabled=False)]
        restore_parser(self.job)
        change = self.job.request.call_args_list[2]
        self.assertIn(self.listing["id"], change.args[1])
        self.assertEqual(change.args[2], {"ParserDisabled":False})
        self.assertEqual(change.kwargs,dict(method="PATCH",etag='"10"'))
        self.assertEqual(self.job.request.call_args.args[0],"parser-readback")

    def test_no_new_change_or_unconditional_write(self):
        for change in (dict(parserrestore="done"),dict(kind="document"),dict(parent="other")):
            with patch.dict(self.job.state,change),self.assertRaises(ImportFailure):
                restore_parser(self.job)
        self.job.request.assert_not_called()
        for change in (dict(Title="other"),dict(BaseTemplate=100),{"odata.etag":"*"},{"odata.etag":None}):
            self.job.request.reset_mock()
            self.job.request.side_effect=[self.listing,dict(self.fields,**change)]
            with self.assertRaises(ImportFailure):
                restore_parser(self.job)
            self.assertEqual(self.job.request.call_count,2)
        self.job.request.reset_mock()
        self.job.request.side_effect=[self.listing,dict(self.fields,ParserDisabled=False)]
        restore_parser(self.job)
        self.assertEqual(self.job.request.call_count,2)
