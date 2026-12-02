import os
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
STUBS = Path(__file__).resolve().parent / "_stubs"

# The in-memory psycopg double must shadow the real driver before app imports.
sys.path.insert(0, str(STUBS))
sys.path.insert(0, str(BACKEND))

os.environ.setdefault("DATABASE_URL", "postgresql://test:test@localhost/test")
os.environ.setdefault("REDIS_URL", "redis://localhost:6399/0")
os.environ.setdefault("PROJECT_ID", "hexin-test")
os.environ.setdefault("JWT_SECRET", "test-secret-0123456789abcdef0123456789")

import psycopg  # noqa: E402,F401  (the test double)
import pytest  # noqa: E402

from core.bootstrap import migrate  # noqa: E402
from core.db import transaction  # noqa: E402
from domain.seed import seed  # noqa: E402

JUDGES = ["J-CENTER", "J-RICH", "J-SLOW"]


@pytest.fixture()
def fresh_db():
    psycopg.reset_store()
    migrate()
    with transaction() as conn:
        seed(conn)
        conn.execute(
            "INSERT INTO users(id,username,password,role) VALUES (1,'admin','x','admin'),"
            "(2,'operator','x','operator'),(3,'viewer','x','viewer')"
        )
    yield
    psycopg.reset_store()


def make_stocked_case(conn, case_ref, face_code, slot, marks_by_strip, actor=2, verifier=1):
    """Open a case, record strips/marks, score it, and stock it in one transaction."""
    from domain import cabinet, intake, marks, reviews, scoring

    # Independent verification: the verifier must not be the operator who opened it.
    assert verifier != actor
    strip_codes = list(marks_by_strip)
    opened = intake.open_case(conn, _CaseIn(face_code, case_ref, strip_codes), actor)
    case_id = opened["id"]
    for strip_code, entries in marks_by_strip.items():
        for judge, ordinal in entries:
            marks.record(conn, reviews.case(conn, case_id, lock=True), strip_code,
                         _MarkIn(judge, ordinal))
    intake.submit(conn, reviews.case(conn, case_id, lock=True))
    result = scoring.evaluate(conn, case_id)
    assert result["state"] == "reusable", result
    cabinet.stock(conn, reviews.case(conn, case_id, lock=True), _StockIn(slot, "verified reuse"), verifier)
    return case_id


class _CaseIn:
    def __init__(self, face_code, case_ref, strip_codes):
        self.face_code = face_code
        self.case_ref = case_ref
        self.strips = [_Strip(code) for code in strip_codes]


class _Strip:
    def __init__(self, code):
        self.strip_code = code
        self.medium = "chalk"
        self.passes = 3


class _MarkIn:
    def __init__(self, judge, ordinal):
        self.judge = judge
        self.ordinal = ordinal


class _StockIn:
    def __init__(self, slot, note):
        self.cabinet_slot = slot
        self.note = note


class _RecheckIn:
    def __init__(self, judge, note):
        self.judge = judge
        self.note = note
