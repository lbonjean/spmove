"""Exercise the API and Worker offline via the browser test's JSON line protocol."""
import json
import sys
from unittest.mock import Mock, patch
from uuid import uuid4

import job_overview
import job_worker
from overview_fixture import login, request
from selection_fixtures import FixtureDrive
from worker_stop_fixture import WorkerStopFixture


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
    store.add(phase="completed", sourcename="Afdeling", destname="Test", created="702",
              writtenbytes="812038554", failed="2", conflicted="0", upn="owner@example.test", cleaned="yes")
    other = str(uuid4())
    store.add(other, phase="verified", kind="document", file="individueel-prive.docx", upn="andere@example.test")
    users = dict(owner=fixture.owner, admin=fixture.admin,
                 second=login(store, other, label="andere@example.test"),
                 norole=login(store, str(uuid4()), "legacy"))
    job_overview.reconcile(store, store.list_containers())
    for line in sys.stdin:
        obj = json.loads(line)
        if obj["action"] == "settle":
            job_worker.run_job(fixture.uid)
            result = 200, dict(phase=fixture.state["phase"])
        else:
            result = request(store, users[obj["user"]], obj["action"], obj.get("data"), **obj.get("query", {}))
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
