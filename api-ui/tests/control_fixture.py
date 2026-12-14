"""Install private control state against the in-memory storage fixture."""
from unittest.mock import patch
from uuid import uuid4

import job_control


def enroll(test, blobs, state, *, actions=True):
    settings = patch.dict("os.environ", SPMOVE_INSTANCE="test",
                          DESTINATION_TENANT_ID=state.get("desttenant", "target"),
                          SPMOVE_JOB_ACTIONS="true" if actions else "false")
    settings.start()
    test.addCleanup(settings.stop)
    state.setdefault("submitter", str(uuid4()))
    return job_control.initialize(blobs, state)
