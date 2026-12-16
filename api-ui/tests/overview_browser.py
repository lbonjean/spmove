"""Exercise the API and Worker offline via the browser test's JSON line protocol."""
from contextlib import nullcontext
import json
import sys
from unittest.mock import Mock, patch
from uuid import uuid4

import file_log
import job_overview
import job_control
import job_worker
from overview_fixture import ended_review, login, request
from selection_fixtures import FixtureDrive
from worker_stop_fixture import WorkerStopFixture
from test_file_log import Table


def configure_selection(fixture):
    fixture.policy["selection"] = "profiles"
    fixture.blobs.get_container_client("spmove-ui").set_container_metadata(dict(policy=json.dumps(fixture.policy)))
    source, target = Mock(session="source"), Mock(session="destination")
    sites = []
    for session, side, drive in ((source, "source", "src"), (target, "destination", "dst")):
        site = fixture.policy[side]
        sites.append(dict(id=side + "-site", webUrl=site))
        session.collection.return_value = [dict(id=drive, name=drive, webUrl=site + "/Docs")]
    graph = FixtureDrive()
    source.request.side_effect = lambda operation, url: graph.metadata(url)
    fixture.enterContext(patch("operator_api.verified_sites", return_value=(source, target, sites)))
    fixture.enterContext(patch("operator_api.grant_plans", return_value=[dict(ready=True), dict(ready=True)]))


def exercise(fixture):
    configure_selection(fixture)
    fixture.create(sync="current", stage="sync", sourceclient="fixture", sourcename="Berichten",
                   destname="Archief", created="250", updated="0", writtenbytes="40568822",
                   failed="0", conflicted="0", skipped="0")
    store = fixture.blobs
    done = store.add(phase="completed", sourcename="Afdeling", destname="Test", created="702",
                     writtenbytes="812038554", failed="2", conflicted="0", upn="owner@example.test", cleaned="yes",
                     filelog="1", reported="1", metadataonly="701", metadatabytes="812038354", versionmode="current")
    table = Table()
    fixture.enterContext(patch("file_log.client",return_value=nullcontext(table)))
    key = done.metadata["job"]
    items = {"a":"Notities  Project/Sectie.one","b":"Dossier/Brief.docx","c":"Oud/" + "x"*80 + ".pdf"}
    outcomes = dict(a=dict(outcome="created", observation=dict(fields="bytes",staged=170,destination=170)),
                    b=dict(outcome="failed",reason="ImportErrors"),c=dict(outcome="failed",reason="HTTP403"))
    data = dict(outcomes=outcomes, documents={k:dict(id=k,path=v,versions=[dict(bytes=200)]) for k,v in items.items()})
    store.get_blob_client("jobs", key+"/library-progress.json").upload_blob(json.dumps(data).encode())
    other = str(uuid4())
    store.add(other, phase="verified", kind="document", file="individueel-prive.docx", upn="andere@example.test")
    users = dict(owner=fixture.owner, admin=login(store, fixture.admin_id, "Administrator", "Operator", label="admin@example.test"),
                 second=login(store, other, label="andere@example.test"),
                 norole=login(store, str(uuid4()), "legacy"))
    job_overview.reconcile(store, store.list_containers())
    file_log.synchronize(store,fixture.credential)
    for line in sys.stdin:
        obj = json.loads(line)
        if obj["action"] == "settle":
            job_worker.run_job(fixture.uid)
            result = 200, dict(phase=job_control.phase(fixture.state,fixture.decision()))
        elif obj["action"] == "ended-review":
            ended_review(store, fixture.policy, counts=dict(FilesCreated=36, FilesCreatedIrrespectiveOfVersions=8,
                                                           TotalErrors=0, TotalWarnings=1))
            job_overview.reconcile(store, store.list_containers())
            result = 200, {}
        elif obj["action"] == "final-log-row":
            data["documents"]["late"] = dict(id="late", path="Laatste melding.docx")
            data["outcomes"]["late"] = dict(outcome="failed", reason="HTTP403")
            store.get_blob_client("jobs", key+"/library-progress.json").upload_blob(json.dumps(data).encode(), overwrite=True)
            done.set_container_metadata(dict(done.metadata, failed="3"))
            job_overview.refresh_job(store, key)
            file_log.synchronize(store,fixture.credential)
            result = 200, {}
        else:
            result = request(store, users[obj["user"]], obj["action"], obj.get("data"), viewer=obj.get("viewer"), **obj.get("query", {}))
        print(json.dumps(result), flush=True)
    fixture.send.assert_not_called()


if __name__ == "__main__":
    test = WorkerStopFixture()
    with patch("socket.socket.connect", side_effect=AssertionError("Unexpected network access")):
        try:
            test.setUp()
            exercise(test)
        finally:
            test.doCleanups()
