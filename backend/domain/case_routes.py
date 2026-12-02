from fastapi import APIRouter, Depends

from core.access import allow
from core.db import transaction
from domain import cabinet, intake, marks, rechecks, reviews
from domain.contracts import CaseIn, IssueIn, MarkIn, StockIn

router = APIRouter(prefix="/wipe-cases", tags=["Blind wipe assessment"])


@router.post("", status_code=201)
def open_case(body: CaseIn, user=Depends(allow("operator"))):
    with transaction() as conn:
        return intake.open_case(conn, body, user["id"])


@router.get("/{item}")
def detail(item: int, _user=Depends(allow())):
    with transaction() as conn:
        return reviews.detail(conn, item)


@router.get("/{item}/receipt-basis")
def receipt_basis(item: int, _user=Depends(allow())):
    with transaction() as conn:
        return rechecks.case_basis(conn, item)


@router.post("/{item}/strips/{strip}/marks", status_code=201)
def mark(item: int, strip: str, body: MarkIn, _user=Depends(allow("operator"))):
    with transaction() as conn:
        return marks.record(conn, reviews.case(conn, item, lock=True), strip, body)


@router.post("/{item}/score", status_code=202)
def score(item: int, _user=Depends(allow("operator"))):
    with transaction() as conn:
        return intake.submit(conn, reviews.case(conn, item, lock=True))


@router.post("/{item}/stock")
def stock(item: int, body: StockIn, user=Depends(allow("admin"))):
    with transaction() as conn:
        return cabinet.stock(conn, reviews.case(conn, item, lock=True), body, user["id"])


@router.post("/{item}/issue")
def issue(item: int, body: IssueIn, user=Depends(allow("operator"))):
    with transaction() as conn:
        return cabinet.issue(conn, reviews.case(conn, item, lock=True), body.display_ref, user["id"])
