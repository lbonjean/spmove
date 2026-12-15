"""SPMove operator, copy pipeline and independent file log projection."""
import json
import logging
from typing import List

import azure.functions as func
from azure.core.exceptions import AzureError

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


@app.timer_trigger(schedule="*/30 * * * * *", arg_name="timer", use_monitor=False)
def project_file_logs(timer: func.TimerRequest):
    from file_log import synchronize
    from job_worker import clients
    try:
        with clients() as (blobs, credential):
            synchronize(blobs, credential)
    except Exception:
        logging.warning("The file log is temporarily unavailable.")


@app.timer_trigger(schedule="0 */1 * * * *", arg_name="timer", use_monitor=True)
@app.queue_output(arg_name="work", queue_name="work", connection="AzureWebJobsStorage")
def dispatch_jobs(timer: func.TimerRequest, work: func.Out[List[str]]):
    from job_worker import clients
    from job_overview import dispatch
    with clients() as (blobs, _):
        pending = dispatch(blobs)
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
