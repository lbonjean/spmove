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
    if not hasattr(blobs, "list_containers"):
        # Minimal unit fixtures have no summary index. The integrated Worker
        # and upgrade tests use the full Store and exercise the real hook.
        test.enterContext(patch("job_overview.publish_progress"))
    state.setdefault("submitter", str(uuid4()))
    return job_control.initialize(blobs, state)
