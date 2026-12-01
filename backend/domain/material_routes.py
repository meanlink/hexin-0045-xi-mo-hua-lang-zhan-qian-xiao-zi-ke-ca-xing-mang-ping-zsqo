from fastapi import APIRouter, Depends

from core.access import allow
from core.db import transaction
from domain import cabinet, materials

router = APIRouter(tags=["Gallery labels and reuse cabinet"])


@router.get("/faces")
def faces(_user=Depends(allow())):
    with transaction() as conn:
        return materials.inventory(conn)


@router.get("/panel")
def panels(_user=Depends(allow())):
    with transaction() as conn:
        return conn.execute("SELECT * FROM scoring_panels ORDER BY code").fetchall()


@router.get("/cabinet")
def cabinet_contents(_user=Depends(allow())):
    with transaction() as conn:
        return cabinet.shelves(conn)
