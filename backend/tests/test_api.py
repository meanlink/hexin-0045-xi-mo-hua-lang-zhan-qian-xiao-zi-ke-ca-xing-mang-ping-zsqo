import pytest

from core.access import identity
from core.errors import DomainError
from core.db import transaction
from domain import recheck_routes, case_routes
from main import app
from tests.conftest import _RecheckIn, make_stocked_case

STRIPS = ["S-1", "S-2", "S-3"]
ADMIN = {"id": 1, "username": "admin", "role": "admin"}
OPERATOR = {"id": 2, "username": "operator", "role": "operator"}
VIEWER = {"id": 3, "username": "viewer", "role": "viewer"}


def _as(user):
    app.dependency_overrides[identity] = lambda: user


@pytest.fixture(autouse=True)
def _clear_overrides():
    yield
    app.dependency_overrides.clear()


def _high_marks():
    return {s: [("J-CENTER", 4), ("J-RICH", 4), ("J-SLOW", 3)] for s in STRIPS}


def _drain_jobs():
    from domain.tasks import run
    with transaction() as conn:
        jobs = conn.execute("SELECT id,kind,payload FROM jobs WHERE status='queued' ORDER BY id").fetchall()
    for job in jobs:
        with transaction() as conn:
            run(conn, job["kind"], job["payload"])


def test_register_requires_admin(fresh_db):
    from core.access import allow
    permission = allow("admin")
    # The dependency enforces the role before the endpoint body runs.
    with pytest.raises(DomainError) as exc:
        permission(OPERATOR)
    assert exc.value.status == 403
    assert permission(ADMIN) == ADMIN


def test_register_endpoint_holds_and_basis_reports_outcome(fresh_db):
    with transaction() as conn:
        case_id = make_stocked_case(conn, "GALLERY-API", "FACE-LAM-07", "CAB-API", _high_marks())

    _as(ADMIN)
    body = recheck_routes.register(_RecheckIn("J-SLOW", "scale reversed"), ADMIN)
    assert body["held_case_ids"] == [case_id]
    recheck_id = body["recheck_id"]

    _drain_jobs()

    _as(VIEWER)
    detail = recheck_routes.detail(recheck_id, VIEWER)
    assert detail["holds"][0]["outcome"] == "retained"

    basis = case_routes.receipt_basis(case_id, VIEWER)
    assert basis["cabinet_receipt"]["cabinet_slot"] == "CAB-API"
    assert basis["recheck_holds"][0]["outcome"] == "retained"
    assert "strip_probabilities" in basis["recheck_holds"][0]["evidence"]

    case_detail = case_routes.detail(case_id, VIEWER)
    assert case_detail["state"] == "stocked"
    assert case_detail["recheck_hold"] is None


def test_issue_refused_while_held(fresh_db):
    with transaction() as conn:
        case_id = make_stocked_case(conn, "GALLERY-API2", "FACE-LAM-07", "CAB-API2", _high_marks())
    _as(ADMIN)
    recheck_routes.register(_RecheckIn("J-SLOW", "scale reversed"), ADMIN)

    _as(OPERATOR)
    with pytest.raises(DomainError) as exc:
        with transaction() as conn:
            from domain import cabinet, reviews
            cabinet.issue(conn, reviews.case(conn, case_id, lock=True), "SHOW-API-01", OPERATOR["id"])
    assert exc.value.status == 409


def test_openapi_documents_new_routes(fresh_db):
    schema = app.openapi()
    paths = schema["paths"]
    assert "/judge-rechecks" in paths
    assert "/judge-rechecks/{recheck_id}" in paths
    assert "/wipe-cases/{item}/receipt-basis" in paths
    # Registration is an admin-only write.
    post = paths["/judge-rechecks"]["post"]
    assert post["tags"] == ["Judge recheck"]
