from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

import parser_trial
from trial_import import TrialError


class ParserTests(TestCase):
    def test_continuation_records_restore_before_reenabling_the_original_migration_setting(self):
        state=dict(sync="current",phase="preparing",sealedpackage="fixture",parserretry="done",parserrestore="done")
        job=Mock(state=state)
        log=[]
        def apply(job,desired=None):
            if desired:
                self.assertEqual(job.state["parserrestore"],"pending")
                self.assertEqual(log[-1]["parsercontinuation"],"starting")
            return bool(desired)
        def save(phase,**fields):
            log.append(fields)
        with patch.object(parser_trial,"parser",side_effect=apply) as parser:
            parser_trial.continue_parser(job,save)
            parser_trial.continue_parser(job,save)
            self.assertEqual(parser.call_count,2)
            self.assertEqual(log,[dict(parserrestore="pending",parsercontinuation="starting"),
                                  dict(parsercontinuation="active")])
            log.pop()  # Simulate interruption after the list change but before the final save.
            state["parsercontinuation"]="starting"
            parser_trial.continue_parser(job,Mock())
            self.assertEqual(parser.call_count,3)

    def test_no_parser_change_without_original_scope_or_for_external_setting(self):
        state=dict(sync="current",phase="preparing",sealedpackage="fixture",parserretry="done",parserrestore="done")
        job=Mock(state=state)
        save=Mock()
        with patch.object(parser_trial,"parser",return_value=True) as parser:
            for change in (dict(sync="history"),dict(sealedpackage=""),dict(phase="completed"),
                           dict(parserretry=""),dict(parserrestore="")):
                with patch.dict(state,change):
                    parser_trial.continue_parser(job,save)
            parser.assert_not_called()
            save.assert_not_called()
            parser_trial.continue_parser(job,save)
            parser.assert_called_once_with(job)
            save.assert_called_once_with("preparing",parsercontinuation="external")

    def test_history_waits_for_verified_exclusions_and_records_restoration_before_write(self):
        previous=str(uuid4())
        job=Mock(state=dict(job=str(uuid4()),sync="history",phase="requested"))
        index=dict(job=previous,parserOrigin=previous,ready=True)
        progress=dict(sync=dict(mode="history",exclusions=index))
        saves=[]
        def save(phase,**values):
            self.assertEqual(phase,"preparing")
            saves.append(values)
        def change(owner,desired=None):
            if desired:
                self.assertEqual(saves[-1],dict(parserrestore="pending",parsercontinuation="starting"))
                self.assertEqual(owner.state["parserrestore"],"pending")
                raise TimeoutError
            return False
        with patch.object(parser_trial,"parser",side_effect=change) as parser:
            for fields in (dict(ready=False),dict(parserOrigin="other"),dict(job=job.state["job"])):
                with patch.dict(index,fields):
                    parser_trial.prepare_history(job,save,progress)
            for fields in (dict(phase="completed"),dict(sync="changes"),dict(sync="current")):
                with patch.dict(job.state,fields):
                    parser_trial.prepare_history(job,save,progress)
            parser.assert_not_called()
            with self.assertRaises(TimeoutError):
                parser_trial.prepare_history(job,save,progress)
        with patch.object(parser_trial,"parser",return_value=True) as parser:
            job.state["phase"]="preparing"
            parser_trial.prepare_history(job,save,progress)
            parser_trial.prepare_history(job,save,progress)
            parser.assert_called_once_with(job,True)
            self.assertEqual(saves[-1],dict(parsercontinuation="active"))

    def test_history_leaves_an_existing_external_parser_setting_alone(self):
        job=Mock(state=dict(job="next",sync="history",phase="preparing"))
        progress=dict(sync=dict(mode="history",exclusions=dict(job="old",parserOrigin="old",ready=True)))
        save=Mock()
        with patch.object(parser_trial,"parser",return_value=True) as parser:
            parser_trial.prepare_history(job,save,progress)
            parser_trial.prepare_history(job,save,progress)
            parser.assert_called_once_with(job)
        save.assert_called_once_with("preparing",parsercontinuation="external")
        self.assertNotIn("parserrestore",job.state)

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
