from contextlib import contextmanager
from datetime import datetime, timezone, timedelta
from unittest import TestCase
from unittest.mock import patch, Mock
from urllib.error import HTTPError
from uuid import uuid4

from copy_pressure import choose, width, Pressure
from job_worker import run_job
from library_job import LibraryJob
from test_library_copy import Blobs
from trial_import import TrialError


class PressureTests(TestCase):
    def test_only_the_lowest_numeric_quota_fraction_is_retained(self):
        pressure=Pressure()
        for remaining,limit,reset in (("100","1250","20"),("50","2500;w=60","2"),
                                      ("4","100","bad"),("3","5000","bad")):
            pressure.observe(200,{"RateLimit-Remaining":remaining,"RateLimit-Limit":limit,
                                  "RateLimit-Reset":reset,"Location":"private"},"source-info")
        pressure.observe(200,{"RateLimit-Limit":"200","RateLimit-Remaining":"100"},"source-content")
        pressure.observe(302,{"RateLimit-Limit":"100","RateLimit-Remaining":"12",
                              "RateLimit-Reset":"21"},"source-content")
        self.assertEqual(pressure.minimum,{"source-info":[3,5000,None],"source-content":[12,100,21]})

    def test_only_raise_after_a_complete_sample_and_never_raise_after_backoff(self):
        state=dict(sync="current",created="500")
        state.update(choose(state))
        for n in (6,8,10):
            self.assertEqual(width(state),n)
            state["created"]=str(int(state["created"])+95)
            self.assertFalse(choose(state))
            state["created"]=str(int(state["created"])+1)
            self.assertFalse(choose(dict(state,limited="quota")))
            state.update(choose(state))
        self.assertEqual(width(state),10)
        self.assertEqual(choose(dict(state,parallel="12"))["parallel"],"10")
        self.assertEqual(width(dict(state,sync="history")),4)

    def test_stop_new_calls_and_take_longest_delay(self):
        limit=Pressure()
        limit.observe(200,{"RateLimit-Limit":"100","RateLimit-Remaining":"20"})
        self.assertTrue(limit.low)
        limit.observe(429,{"Retry-After":"125"})
        limit.observe(503,{"Retry-After":"61"})
        with self.assertRaises(HTTPError) as error:
            limit.check()
        self.assertEqual(error.exception.headers["Retry-After"],"125")

    def test_only_successful_coordinator_source_warnings_preserve_import_capacity(self):
        import json
        low={"RateLimit-Limit":"100","RateLimit-Remaining":"18","RateLimit-Reset":"27"}
        for extra,expected in [(None,""),((200,"destination-info"),"quota"),((403,"source-info"),"quota")]:
            state=dict(sync="current",phase="preparing",kind="library",job=str(uuid4()),
                       site="https://target.sharepoint.com/sites/test",parallel="8",created="7")
            blobs=Blobs()
            blobs.create_container("spmove-job-"+state["job"],metadata=state)
            @contextmanager
            def clients():
                yield blobs,Mock()
            def attempt(job,save):
                for _ in range(8):
                    job.guard.pressure.observe(200,low,"source-info")
                if extra:
                    job.guard.pressure.observe(extra[0],low,extra[1])
                self.assertTrue(job.download_paused)
                job.continue_ready=job.pipeline_continue=job.prepared_notice=True
                save("preparing",importlimit="4")
            with patch.dict("os.environ",AzureWebJobsStorage__accountName="test"),patch(
                    "pipeline_store.throttle",return_value=10**11) as throttle,patch(
                    "job_worker.clients",clients),patch.object(LibraryJob,"step",autospec=True,side_effect=attempt):
                self.assertEqual(bool(run_job(state["job"])),not extra)
            throttle.assert_called_once()
            self.assertEqual(throttle.call_args.args[1:],(28,"download-pressure"))
            self.assertEqual(throttle.call_args.args[0].job,state["job"])
            saved=blobs.get_container_client("spmove-job-"+state["job"]).metadata
            self.assertEqual(saved.get("limited",""),expected)
            self.assertEqual(saved["parallel"],"4" if expected else "8")
            self.assertEqual(json.loads(saved["diagnostics"])["parentpressure"]["source-info-low"],
                             9 if extra and extra[0]==403 else 8)

    def test_coordinator_scopes_only_successful_graph_target_warnings_in_a_live_pipeline(self):
        low={"RateLimit-Limit":"100","RateLimit-Remaining":"18","RateLimit-Reset":"27"}
        for active,extra,expected in [(False,None,"quota"),(True,None,""),(True,(200,"source-info"),"quota"),
                                       (True,(403,"destination-info"),"quota"),(True,(200,"destination-sharepoint"),"quota")]:
            state=dict(sync="current",phase="preparing",kind="library",job=str(uuid4()),
                       site="https://target.sharepoint.com/sites/test",parallel="8",created="7")
            blobs=Blobs()
            blobs.create_container("spmove-job-"+state["job"],metadata=state)
            @contextmanager
            def clients():
                yield blobs,Mock()
            def attempt(job,save):
                job.queue_coordinator=active
                job.guard.pressure.observe(200,low,"destination-info")
                job.guard.pressure.observe(201,low,"destination-write")
                if extra:
                    job.guard.pressure.observe(extra[0],low,extra[1])
                self.assertEqual(vars(job).get("destination_paused",False),active)
                save("preparing",importlimit="4")
            with patch.dict("os.environ",AzureWebJobsStorage__accountName="test"),patch(
                    "pipeline_store.throttle",return_value=10**11) as throttle,patch(
                    "job_worker.clients",clients),patch.object(LibraryJob,"step",autospec=True,side_effect=attempt):
                run_job(state["job"])
            if active:
                self.assertEqual(throttle.call_args_list[0].args[1:],(28,"publication-pressure"))
            else:
                throttle.assert_not_called()
            saved=blobs.get_container_client("spmove-job-"+state["job"]).metadata
            self.assertEqual(saved.get("limited",""),expected)
            self.assertEqual(saved["parallel"],"4" if expected else "8")

    def test_job_backs_off_and_stops_promotion_for_both_sides(self):
        for code in (429,503):
            with self.subTest(code=code):
                state=dict(sync="current",phase="preparing",kind="library",job=str(uuid4()),
                           site="https://target.sharepoint.com/sites/test",parallel="8",created="7")
                blobs=Blobs()
                blobs.create_container("spmove-job-"+state["job"],metadata=state)
                @contextmanager
                def clients():
                    yield blobs,Mock()
                def attempt(job,save):
                    self.assertIs(job.guard.pressure.destination_reads,reads.return_value)
                    job.guard.pressure.observe(200,{"RateLimit-Limit":"100","RateLimit-Remaining":"5"},"destination-info")
                    job.guard.pressure.observe(code,{"Retry-After":"225"})
                    job.guard.pressure.check()
                before=datetime.now(timezone.utc)
                with patch.dict("os.environ",AzureWebJobsStorage__accountName="test"),patch(
                        "pipeline_store.throttle") as throttle,patch("job_worker.clients",clients),patch(
                        "graph_metadata.DestinationReads") as reads,patch.object(
                        LibraryJob,"step",autospec=True,side_effect=attempt) as step:
                    run_job(state["job"])
                    run_job(state["job"])
                    step.assert_called_once()
                    reads.return_value.close.assert_called_once()
                    self.assertFalse(hasattr(step.call_args.args[0].guard.pressure,"destination_reads"))
                    throttle.assert_called_once_with(step.call_args.args[0],225)
                saved=blobs.get_container_client("spmove-job-"+state["job"]).metadata
                self.assertEqual(saved["parallel"],"4")
                self.assertEqual(saved["limited"],"HTTP"+str(code))
                self.assertEqual(saved["throttles"],"1")
                self.assertGreaterEqual(datetime.fromisoformat(saved["retryafter"]),before+timedelta(seconds=225))

    def test_only_allowlisted_throttle_counts_are_kept(self):
        pressure=Pressure()
        pressure.observe(200,{},"source-content")
        self.assertEqual(pressure.signals,{})
        pressure.observe(200,{"RateLimit-Limit":"100","RateLimit-Remaining":"4"},"source-info")
        pressure.observe(429,{"Retry-After":"83"},"destination-write")
        pressure.observe(429,{},"destination-write")
        pressure.observe(503,{},"private-document-url")
        self.assertEqual(pressure.signals,{"source-info-low":1,"destination-write-429":2,"other-503":1})
        self.assertEqual(pressure.delay,83)
