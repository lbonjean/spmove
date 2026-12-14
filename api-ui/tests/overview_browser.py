"""Exercise the API and Worker offline via the browser test's JSON line protocol."""
import json
import sys
from unittest.mock import patch
from uuid import uuid4

import job_overview
import job_worker
from overview_fixture import login, request
from worker_stop_fixture import WorkerStopFixture


def exercise(fixture):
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
