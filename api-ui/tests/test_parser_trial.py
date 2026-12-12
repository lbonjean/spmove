from unittest import TestCase
from unittest.mock import Mock
from uuid import uuid4

import parser_trial
from trial_import import TrialError


class ParserTests(TestCase):
    def test_only_one_list_property_is_changed_and_read_back(self):
        job=Mock(site="https://target.sharepoint.com/sites/test")
        job.state={"destdrive":"drive","destname":"test"}
        listing={"id":str(uuid4())}
        fields={"Title":"test","BaseTemplate":101,"ParserDisabled":False}
        job.request.side_effect=[listing,fields,{},dict(fields,ParserDisabled=True)]
        self.assertTrue(parser_trial.parser(job,True))
        self.assertEqual(job.request.call_args_list[2].args[2],{"ParserDisabled":True})
        job.request.side_effect=[listing,dict(fields,Title="other")]
        with self.assertRaises(TrialError):
            parser_trial.parser(job,True)
