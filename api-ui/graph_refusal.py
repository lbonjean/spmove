"""Classify bounded Graph error responses without retaining request or identity data."""
from http.client import HTTPException
import json


BUSY_CODES=("activityLimitReached","serviceNotAvailable","serviceUnavailable","tooManyRequests",
            "throttledRequest","internalServerError","generalException","temporarilyUnavailable",
            "notAllowed","accessDenied","quotaLimitReached","resourceLocked","timeout")


def category(response,known):
    """Keep only the most specific known code. A malformed body cannot change recovery."""
    result="unknown"
    try:
        detail=json.loads(response.read(8192)).get("error")
        for _ in range(6):
            if not isinstance(detail,dict):
                break
            code=detail.get("code")
            if isinstance(code,str):
                result=next((k for k in known if k.casefold()==code.casefold()),result)
            detail=detail.get("innerError",detail.get("innererror"))
    except (ValueError,TypeError,AttributeError,OSError,HTTPException,RecursionError):
        pass
    return result


def observe_move(pressure,error,delay):
    """One bounded sample per invocation, even if a different lane raises first."""
    reason=category(error,BUSY_CODES)
    value=str(delay)
    seconds=int(value) if len(value)<=5 and value.isdecimal() and int(value)<=86400 else None
    with pressure.lock:
        pressure.move_refusal=(error.code,reason,seconds)


def record_move(data,pressure,wait):
    """Replace the last sample on the normal package checkpoint after workers have joined."""
    sample=vars(pressure).get("move_refusal")
    if not sample or data["step"]!="verify":
        return
    status,reason,delay=sample
    finished=sum(row.get("outcome")=="created" for row in data["local"].get("outcomes",{}).values())
    prior=data.get("publicationPause")
    before=prior.get("finished") if isinstance(prior,dict) else None
    progress=finished-before if type(before) is int and 0<=before<=finished else None
    data["publicationPause"]=dict(status=status,reason=reason,retryAfter=delay,finished=finished,
                                  progress=progress,wait=wait if 0<=wait<=86400 else None)
