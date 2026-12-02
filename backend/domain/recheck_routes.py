from fastapi import APIRouter, Depends

from core.access import allow
from core.db import transaction
from domain import rechecks
from domain.contracts import JudgeRecheckIn

router = APIRouter(prefix="/judge-rechecks", tags=["Judge recheck"])


@router.post("", status_code=201)
def register(body: JudgeRecheckIn, user=Depends(allow("admin"))):
    with transaction() as conn:
        return rechecks.register(conn, body, user["id"])


@router.get("/{recheck_id}")
def detail(recheck_id: int, _user=Depends(allow())):
    with transaction() as conn:
        return rechecks.recheck_detail(conn, recheck_id)
