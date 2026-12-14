"""One-document operator trial. A private control container is the submission boundary."""
import json
import logging
import os
from typing import List

import azure.functions as func
from azure.core import MatchConditions
from azure.core.exceptions import AzureError, ResourceModifiedError, ResourceNotFoundError
from azure.identity import ManagedIdentityCredential
from azure.storage.blob import BlobServiceClient

from trial_import import Trial, TrialError

from operator_api import ui
from operator_identity import assign_roles

app = func.FunctionApp()
app.register_functions(ui)


@app.route(route="roles", methods=["POST"], auth_level=func.AuthLevel.ANONYMOUS)
def operator_roles(req: func.HttpRequest):
    """Reserved by SWA auth.rolesSource. The linked provider blocks direct access."""
    from job_worker import clients

    roles = []
    # Also deny browser traffic during the transition from the old SWA routes.
    if not (req.headers.get("Origin") or req.headers.get("X-MS-CLIENT-PRINCIPAL")):
        try:
            payload = req.get_json()
            if isinstance(payload, dict):
                payload.pop("accessToken", None)
                with clients() as (blobs, _):
                    roles = assign_roles(blobs, payload)
        except (AzureError, KeyError, ValueError, RecursionError):
            # Never include callback contents or transport errors in logs.
            logging.warning("SWA role assignment unavailable")
    return func.HttpResponse(json.dumps({"roles": roles}), mimetype="application/json",
                             headers={"Cache-Control": "no-store"})


@app.timer_trigger(schedule="0 */1 * * * *", arg_name="timer", use_monitor=True)
def process_trial(timer: func.TimerRequest):
    account = os.environ["AzureWebJobsStorage__accountName"]
    credential = ManagedIdentityCredential(client_id=os.environ["AZURE_CLIENT_ID"])
    blobs = BlobServiceClient(f"https://{account}.blob.core.windows.net", credential=credential)
    control = blobs.get_container_client("spmove-trial")
    try:
        try:
            properties = control.get_container_properties()
        except ResourceNotFoundError:
            return
        state = properties.metadata
        if state.get("phase") not in ("requested", "submitted"):
            return

        def save(phase, **details):
            nonlocal properties, state
            state = dict(state, phase=phase, **details)
            control.set_container_metadata(state, etag=properties.etag,
                                           match_condition=MatchConditions.IfNotModified)
            properties = control.get_container_properties()

        trial = Trial(state, blobs, credential)
        try:
            if state["phase"] == "requested":
                save("preparing")
                trial.submit(save)
            else:
                trial.verify(save)
        except ResourceModifiedError:
            return
        except Exception as error:
            operation = trial.operation
            code = error.code if isinstance(error, TrialError) else type(error).__name__
            # After dispatch, a lost response must never produce a second import.
            phase = "indeterminate" if state["phase"] == "dispatching" else "failed"
            save(phase, operation=operation, error=str(code))
            logging.error("Trial %s stopped during %s (%s)", trial.job, operation, code)
    except ResourceModifiedError:
        return
    finally:
        blobs.close()
        credential.close()


@app.timer_trigger(schedule="0 */1 * * * *", arg_name="timer", use_monitor=True)
@app.queue_output(arg_name="work", queue_name="work", connection="AzureWebJobsStorage")
def dispatch_jobs(timer: func.TimerRequest, work: func.Out[List[str]]):
    from datetime import datetime, timezone
    from pilot_check import due
    import retired_stage
    import sync_recovery
    from job_worker import ACTIVE, cleanup_due, clients, recheck_inventory
    with clients() as (blobs, _):
        pending = [row.metadata["job"] for row in blobs.list_containers(
            name_starts_with="spmove-job-", include_metadata=True)
                   if row.metadata.get("phase") in ACTIVE or row.metadata.get("parserrestore") == "pending" or sync_recovery.due(row.metadata) or retired_stage.due(row.metadata) or due(row.metadata) or recheck_inventory(row.metadata) or cleanup_due(row.metadata, datetime.now(timezone.utc))]
        if pending:
            work.set(pending)


@app.queue_trigger(arg_name="message", queue_name="work", connection="AzureWebJobsStorage")
@app.queue_output(arg_name="continuation", queue_name="work", connection="AzureWebJobsStorage")
def process_job(message: func.QueueMessage, continuation: func.Out[str]):
    from uuid import UUID
    from job_worker import run_job
    job = str(UUID(message.get_body().decode()))
    if run_job(job) is True:
        continuation.set(job)


def register_stage(stage):
    @app.function_name(name="copy_"+stage)
    @app.queue_trigger(arg_name="message",queue_name="copy-"+stage,connection="AzureWebJobsStorage")
    def handle(message: func.QueueMessage):
        from pipeline_worker import consume
        consume(stage,message.get_body())


for stage in ("download","package","import","status","verify"):
    register_stage(stage)
