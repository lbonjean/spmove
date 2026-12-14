from unittest import TestCase
from unittest.mock import patch
from copy_timing import Delivery
from control_fixture import enroll


class DeliveryTests(TestCase):
    def test_compacted_counters_survive_next_lease_with_legacy_values_and_no_extra_headers(self):
        import json
        from job_worker import compact_metadata
        from copy_timing import DELIVERY_TOTALS
        totals=dict(activems="20000",reportedms="120000",deliveries="1",gapms="15",importgapms="10")
        evidence=dict(timing="stage=10",solo="stage=20",lastretry="HTTP503",syncpage="68",issue="Other")
        control=dict(kind="library",sync="current",packagephase="submitted",submitter="owner",phase="preparing",
                     dispatchseal="private",withheldslots="2",importactive="1",downloadsample="90",
                     pipelinestages="status,prepared",ratestart="10",ratewindow="sample")
        original=dict(control,diagnostics='{"selection":{"folderhold":true}}',**totals,**evidence)
        compact=dict(original)
        compact_metadata(compact)
        self.assertEqual(len(original)-len(compact),10)
        self.assertEqual({k:v for k,v in compact.items() if k!="diagnostics"},control)
        self.assertEqual(json.loads(compact["diagnostics"]),dict(selection=dict(folderhold=True),**totals,**evidence))
        with patch("time.time_ns",return_value=150_000_000_000),patch("copy_timing.perf_counter_ns",return_value=0):
            expected=Delivery(original).snapshot()
            self.assertEqual(Delivery(compact).snapshot(),expected)
            compact.update(expected)
            self.assertEqual(Delivery(compact).snapshot()["deliveries"],"3")
            compact_metadata(compact)
            compact_metadata(compact)
            self.assertTrue(set(DELIVERY_TOTALS).isdisjoint(compact))
            self.assertEqual(Delivery(compact).snapshot()["deliveries"],"3")
            self.assertEqual(Delivery(compact).snapshot()["importgapms"],"30010")

    def test_saves_and_retries_do_not_double_count_elapsed_time(self):
        with patch("time.time_ns",return_value=100_000_000_000),patch(
                "copy_timing.perf_counter_ns",side_effect=[0,5_000_000_000,20_000_000_000]):
            first=Delivery({})
            self.assertEqual(first.snapshot()["activems"],"5000")
            state=first.snapshot()
        self.assertEqual(state,dict(activems="20000",reportedms="120000",deliveries="1",gapms="0",importgapms="0"))
        with patch("time.time_ns",return_value=150_000_000_000),patch(
                "copy_timing.perf_counter_ns",side_effect=[0,3_000_000_000]):
            second=Delivery(dict(state,packagephase="submitted")).snapshot()
        self.assertEqual(second,dict(activems="23000",reportedms="153000",deliveries="2",
                                     gapms="30000",importgapms="30000"))

    def test_clock_skew_and_non_import_gap(self):
        with patch("time.time_ns",return_value=150_000_000_000):
            self.assertEqual(Delivery({"reportedms":"160000"}).snapshot()["gapms"],"0")
            sample=Delivery({"reportedms":"140000","importgapms":"300"}).snapshot()
            self.assertEqual(sample["gapms"],"10000")
            self.assertEqual(sample["importgapms"],"300")

    def test_only_progress_at_deadline_can_schedule_after_release(self):
        cases = [
            ({},True,True),({},False,False),({"created":"5"},True,False),
            ({"packagephase":"submitted"},True,False),({"phase":"completed"},True,False),
            ({"retryafter":"2027-01-01T00:00:00+00:00"},True,False),({"limited":"quota"},True,False)
        ]
        cases = [(dict({"created":"6"},**fields),ready,enqueue) for fields,ready,enqueue in cases]
        history_cases = [
            ({"skipped":"8"},True,True),({"updated":"2"},True,True),({"scannedfolders":"1"},True,True),
            ({"created":"5"},True,False),({"failed":"6"},True,False),({"conflicted":"1"},True,False),
            ({"pipelinestages":"verify","updated":"6"},True,False),({"phase":"indeterminate","updated":"6"},True,False),
            ({"packagephase":"dispatching","updated":"6"},True,False),({"skipped":"8"},False,False),
            ({"exclusions":True},True,True),({"low":True,"updated":"1"},True,False),
        ]
        for mode,tests in (("current",cases),("history",cases+history_cases),("changes",[({"created":"6"},True,False)])):
            for fields,ready,enqueue in tests:
                with self.subTest(mode=mode,fields=fields,ready=ready):
                    self.check_delivery(mode,fields,ready,enqueue)

    def check_delivery(self,mode,fields,ready,enqueue):
        from contextlib import contextmanager
        from unittest.mock import Mock
        from uuid import uuid4
        from function_app import process_job
        from library_job import LibraryJob
        from test_library_copy import Blobs
        uid=str(uuid4())
        blobs=Blobs()
        blobs.create_container("spmove-job-"+uid,metadata=dict(job=uid,kind="library",sync=mode,
            phase="preparing",site="https://target.sharepoint.com/sites/test",created="5",parallel="10"))
        control=blobs.get_container_client("spmove-job-"+uid)
        enroll(self,blobs,control.metadata)
        control.release=Mock()
        @contextmanager
        def clients():
            yield blobs,Mock()
        def attempt(job,save):
            job.continue_ready=ready
            if mode=="history":
                self.assertTrue(job.pipeline_enabled)
                self.assertIsNotNone(job.guard.pressure.source_reads)
                self.assertIsNotNone(job.guard.pressure.destination_reads)
                job.guard.pressure.low=fields.get("low",False)
                job.exclusion_continue=fields.get("exclusions",False)
            values=dict(phase="preparing")
            values.update({k:v for k,v in fields.items() if k not in ("low","exclusions")})
            save(**values)
        message,output=Mock(),Mock()
        message.get_body.return_value=uid.encode()
        output.set.side_effect=lambda value: control.release.assert_called_once()
        with patch.dict("os.environ",AzureWebJobsStorage__accountName="test"),patch(
                "job_worker.clients",clients),patch.object(LibraryJob,"step",autospec=True,side_effect=attempt):
            process_job(message,output)
        if enqueue:
            output.set.assert_called_once_with(uid)
        else:
            output.set.assert_not_called()
