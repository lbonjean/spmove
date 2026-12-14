from unittest import TestCase
from unittest.mock import MagicMock, Mock
from uuid import uuid4

from copy_pressure import LocalBackoff
from trial_import import Trial, TrialError


class DispatchGuardTests(TestCase):
    def setUp(self):
        state = dict(job=str(uuid4()), site="https://target.sharepoint.com/sites/test")
        self.trial = Trial(state, Mock(), Mock())
        self.trial.credential.get_token.return_value.token = "local-placeholder"
        self.trial.guard = Mock(pressure=Mock())
        self.trial.http = MagicMock()
        self.trial.http.open.return_value.__enter__.return_value.status = 204
        self.url = self.trial.site + "/_api/site/CreateMigrationJobEncrypted"
        self.save = Mock()

    def request(self):
        return self.trial.request("create-migration-job", self.url, {"gWebId":"test"}, dispatch=self.save)

    def test_only_send_after_both_local_checks_and_durable_intent(self):
        events = []
        self.trial.guard.pressure.check.side_effect = lambda: events.append("gate")
        self.trial.guard.side_effect = lambda: events.append("lease")
        self.save.side_effect = events.append
        self.trial.http.open.side_effect = lambda *a, **k: events.append("post") or self.trial.http.open.return_value
        self.assertEqual(self.request(), {})
        self.assertEqual(events, ["gate", "lease", "gate", "dispatching", "lease", "post"])
        self.assertEqual(self.trial.http.open.call_args.args[0].get_method(), "POST")

    def test_shared_backoff_before_or_during_token_acquisition_creates_no_intent(self):
        for before in ([], [None]):
            with self.subTest(before=before):
                pause = LocalBackoff("https://graph.microsoft.com", 429, "Backoff", {}, None)
                self.trial.guard.pressure.check.side_effect = [*before, pause]
                with self.assertRaises(LocalBackoff):
                    self.request()
                self.save.assert_not_called()
                self.trial.http.open.assert_not_called()

    def test_credential_or_initial_lease_error_is_pre_dispatch(self):
        for check in (self.trial.credential.get_token, self.trial.guard):
            check.side_effect = RuntimeError
            with self.assertRaises(RuntimeError):
                self.request()
            check.side_effect = None
            self.save.assert_not_called()
            self.trial.http.open.assert_not_called()

    def test_intent_is_required_and_only_bound_to_the_exact_post(self):
        for op, url, body, save, kwargs in (
                ("create-migration-job", self.url, {}, None, {}),
                ("other", self.url, {}, self.save, {}),
                ("other", self.url, {}, None, {}),
                ("create-migration-job", self.url+"Other", {}, self.save, {}),
                ("create-migration-job", self.url, None, self.save, {}),
                ("create-migration-job", self.url, {}, self.save, {"method":"GET"}),
                ("create-migration-job", self.url, {}, self.save, {"etag":"tag"})):
            with self.assertRaisesRegex(TrialError, "InvalidDispatchState"):
                self.trial.request(op, url, body, dispatch=save, **kwargs)
        self.save.assert_not_called()
        self.trial.http.open.assert_not_called()

    def test_checkpoint_failure_or_lost_lease_prevents_transport(self):
        self.save.side_effect = RuntimeError
        with self.assertRaises(RuntimeError):
            self.request()
        self.save.side_effect = None
        self.trial.guard.side_effect = [None, RuntimeError]
        with self.assertRaises(RuntimeError):
            self.request()
        self.trial.http.open.assert_not_called()

    def test_transport_timeout_remains_ambiguous_without_replay(self):
        self.trial.http.open.side_effect = TimeoutError
        with self.assertRaises(TimeoutError):
            self.request()
        self.save.assert_called_once_with("dispatching")
        self.trial.http.open.assert_called_once()
