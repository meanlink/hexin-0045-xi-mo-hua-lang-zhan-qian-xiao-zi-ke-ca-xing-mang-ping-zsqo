from core.db import transaction
from domain import reviews
from tests.conftest import make_stocked_case

STRIPS = ["S-1", "S-2", "S-3"]


def test_smoke_full_pipeline(fresh_db):
    marks_map = {
        strip: [("J-CENTER", 4), ("J-RICH", 4), ("J-SLOW", 3)] for strip in STRIPS
    }
    with transaction() as conn:
        case_id = make_stocked_case(conn, "GALLERY-SMOKE", "FACE-LAM-07", "CAB-SMOKE", marks_map)
        row = reviews.case(conn, case_id)
        assert row["state"] == "stocked"
        assert row["excluded_judge"] is None
        detail = reviews.detail(conn, case_id)
        assert detail["cabinet"]["cabinet_slot"] == "CAB-SMOKE"
