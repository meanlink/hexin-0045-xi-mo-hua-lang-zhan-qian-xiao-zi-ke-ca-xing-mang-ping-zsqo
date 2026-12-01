from core.errors import DomainError
from domain.scoring import evaluate


def run(conn, kind, payload):
    if kind == "adjust_blind_wipe_marks":
        return evaluate(conn, payload["case_id"])
    raise DomainError(400, "Unknown worker calculation")
