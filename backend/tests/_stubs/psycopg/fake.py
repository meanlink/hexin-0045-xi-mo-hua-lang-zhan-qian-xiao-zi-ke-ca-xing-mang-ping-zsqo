"""In-memory relational store emulating the subset of PostgreSQL the app uses.

It understands the project's migration DDL and the bounded set of DML shapes the
domain layer emits, including partial unique indexes, savepoint rollback and
row-level locks. It exists solely so the test suite can exercise real business
logic without a running PostgreSQL server.
"""
from __future__ import annotations

import copy
import re
import threading
import time
from datetime import datetime, timezone

from .errors import ForeignKeyViolation, UniqueViolation


class _Store:
    def __init__(self):
        self.tables: dict[str, dict] = {}
        self.indexes: list[dict] = []
        self.sequences: dict[str, int] = {}
        self.global_lock = threading.RLock()
        self.row_locks: dict[tuple, int] = {}
        self.row_cond = threading.Condition(self.global_lock)
        self.conn_seq = 0


STORE = _Store()


def reset_store():
    with STORE.global_lock:
        STORE.tables.clear()
        STORE.indexes.clear()
        STORE.sequences.clear()
        STORE.row_locks.clear()


def _now():
    return datetime.now(timezone.utc)


# --------------------------------------------------------------------------- DDL

def _split_top_level(text: str) -> list[str]:
    parts, depth, current = [], 0, []
    for ch in text:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if ch == "," and depth == 0:
            parts.append("".join(current).strip())
            current = []
        else:
            current.append(ch)
    if current:
        parts.append("".join(current).strip())
    return parts


def _parse_predicate(predicate: str):
    conditions = []
    for chunk in re.split(r"\bAND\b", predicate, flags=re.IGNORECASE):
        chunk = chunk.strip()
        m = re.match(r"([\w.]+)\s+IS\s+NULL$", chunk, re.IGNORECASE)
        if m:
            conditions.append(("isnull", m.group(1).split(".")[-1]))
            continue
        m = re.match(r"([\w.]+)\s+IS\s+NOT\s+NULL$", chunk, re.IGNORECASE)
        if m:
            conditions.append(("notnull", m.group(1).split(".")[-1]))
            continue
        m = re.match(r"([\w.]+)\s*=\s*'?(\w+)'?$", chunk)
        if m:
            conditions.append(("eq", m.group(1).split(".")[-1], m.group(2)))
            continue
        m = re.match(r"([\w.]+)\s+IN\s*\((.*)\)$", chunk, re.IGNORECASE)
        if m:
            values = [v.strip().strip("'") for v in m.group(2).split(",")]
            conditions.append(("in", m.group(1).split(".")[-1], values))
            continue
        raise NotImplementedError(f"predicate not supported in fake store: {chunk}")
    return conditions


def _eval_conditions(conditions, row):
    for condition in conditions:
        kind = condition[0]
        if kind == "isnull":
            if row.get(condition[1]) is not None:
                return False
        elif kind == "notnull":
            if row.get(condition[1]) is None:
                return False
        elif kind == "eq":
            if str(row.get(condition[1])) != condition[2]:
                return False
        elif kind == "in":
            if row.get(condition[1]) not in condition[2]:
                return False
    return True


def _create_table(statement: str):
    head, body = re.match(
        r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?(\w+)\s*\((.*)\)\s*$", statement, re.S
    ).groups()
    if head in STORE.tables:
        return
    table = {"columns": [], "defaults": {}, "identity": None, "pk": [], "uniques": [], "checks": {}, "rows": []}
    for part in _split_top_level(body):
        token = part.split()[0].upper()
        if token == "PRIMARY":
            cols = re.search(r"\((.*)\)", part).group(1)
            table["pk"] = [c.strip() for c in cols.split(",")]
        elif token == "UNIQUE":
            cols = re.search(r"\((.*)\)", part).group(1)
            table["uniques"].append([c.strip() for c in cols.split(",")])
        elif token == "CHECK":
            match = re.search(r"CHECK\s*\(\s*(\w+)\s+IN\s*\((.*)\)\s*\)", part)
            if match:
                allowed = [v.strip().strip("'") for v in match.group(2).split(",")]
                table["checks"][match.group(1)] = allowed
        elif token == "FOREIGN":
            continue
        else:
            col = part.split()[0]
            table["columns"].append(col)
            if "GENERATED ALWAYS AS IDENTITY" in part.upper():
                table["identity"] = col
            default_match = re.search(r"DEFAULT\s+(.+?)(?:\s+CHECK|\s+REFERENCES|$)", part)
            if default_match:
                raw = default_match.group(1).strip()
                if raw.lower() == "now()":
                    table["defaults"][col] = lambda: _now()
                elif raw.lower() in {"true", "false"}:
                    table["defaults"][col] = raw.lower() == "true"
                else:
                    table["defaults"][col] = raw.strip("'")
            if re.search(r"\bPRIMARY KEY\b", part, re.IGNORECASE):
                table["pk"] = [col]
            if re.search(r"\bUNIQUE\b", part, re.IGNORECASE):
                table["uniques"].append([col])
    STORE.tables[head] = table
    STORE.sequences[head] = 1


def _create_index(statement: str):
    match = re.match(
        r"CREATE\s+(UNIQUE\s+)?INDEX\s+(?:IF\s+NOT\s+EXISTS\s+)?(\w+)\s+ON\s+(\w+)\s*\((.*?)\)"
        r"(?:\s+WHERE\s+(.*))?$",
        statement, re.S | re.IGNORECASE,
    )
    unique, name, table, cols_raw, predicate = match.groups()
    cols = [c.strip().split(".")[-1] for c in cols_raw.split(",")]
    index = {"name": name, "table": table, "unique": bool(unique), "cols": cols,
             "predicate": _parse_predicate(predicate) if predicate else []}
    STORE.indexes = [item for item in STORE.indexes if item["name"] != name]
    STORE.indexes.append(index)


def _alter_table(statement: str):
    match = re.match(r"ALTER\s+TABLE\s+(\w+)\s+ADD\s+COLUMN\s+(\w+)\s+(.+)$", statement, re.IGNORECASE)
    table_name, col, rest = match.groups()
    table = STORE.tables[table_name]
    table["columns"].append(col)
    default_match = re.search(r"DEFAULT\s+(.+?)(?:\s+REFERENCES|$)", rest)
    if default_match:
        raw = default_match.group(1).strip()
        table["defaults"][col] = (raw.lower() == "true") if raw.lower() in {"true", "false"} else raw.strip("'")
    for row in table["rows"]:
        row[col] = table["defaults"].get(col)


def _run_ddl(script: str):
    clean_lines = [line for line in script.splitlines() if not line.strip().startswith("--")]
    for statement in (s.strip() for s in "\n".join(clean_lines).split(";")):
        if not statement:
            continue
        head = statement.split()[0].upper()
        if head == "CREATE" and re.match(r"CREATE\s+TABLE", statement, re.IGNORECASE):
            _create_table(statement)
        elif head == "CREATE":
            _create_index(statement)
        elif head == "ALTER":
            _alter_table(statement)
        elif head == "DROP":
            match = re.match(r"DROP\s+INDEX\s+IF\s+EXISTS\s+(\w+)", statement, re.IGNORECASE)
            if match:
                STORE.indexes = [i for i in STORE.indexes if i["name"] != match.group(1)]


# ----------------------------------------------------------------------- predicates

class _Bindings:
    def __init__(self, params):
        self.values = list(params or [])
        self.cursor = 0

    def take(self):
        value = self.values[self.cursor]
        self.cursor += 1
        return value


def _atom(token: str, bindings: _Bindings):
    token = token.strip()
    if token == "%s":
        return bindings.take()
    if token.startswith("'") and token.endswith("'"):
        return token[1:-1]
    if token.lower() == "null":
        return None
    try:
        return int(token)
    except ValueError:
        return token


def _parse_where(clause: str, bindings: _Bindings):
    if not clause:
        return []
    conditions = []
    for chunk in re.split(r"\bAND\b", clause, flags=re.IGNORECASE):
        chunk = chunk.strip()
        m = re.match(r"([\w.]+)\s+IS\s+NULL$", chunk, re.IGNORECASE)
        if m:
            conditions.append(("isnull", m.group(1).split(".")[-1]))
            continue
        m = re.match(r"([\w.]+)\s+IS\s+NOT\s+NULL$", chunk, re.IGNORECASE)
        if m:
            conditions.append(("notnull", m.group(1).split(".")[-1]))
            continue
        m = re.match(r"([\w.]+)\s+IN\s*\((.*)\)$", chunk, re.IGNORECASE)
        if m:
            col = m.group(1).split(".")[-1]
            values = [_atom(v.strip(), bindings) for v in m.group(2).split(",")]
            conditions.append(("in", col, values))
            continue
        m = re.match(r"([\w.]+)\s*(<>|=|<=|>=|<|>)\s*('?[\w %-]*'?|%s)$", chunk)
        if m:
            col, operator, raw = m.group(1).split(".")[-1], m.group(2), m.group(3)
            conditions.append(("cmp", operator, col, _atom(raw, bindings)))
            continue
        raise NotImplementedError(f"WHERE clause not supported: {chunk}")
    return conditions


def _row_matches(conditions, row):
    for condition in conditions:
        kind = condition[0]
        if kind == "isnull" and row.get(condition[1]) is not None:
            return False
        if kind == "notnull" and row.get(condition[1]) is None:
            return False
        if kind == "in" and row.get(condition[1]) not in condition[2]:
            return False
        if kind == "cmp":
            _, operator, col, expected = condition
            actual = row.get(col)
            if operator == "=" and not (actual == expected):
                return False
            if operator == "<>" and not (actual != expected):
                return False
            if operator in {"<", "<=", ">", ">="} and not (
                actual is not None and _compare(actual, operator, expected)
            ):
                return False
    return True


def _compare(actual, operator, expected):
    return {"<": actual < expected, "<=": actual <= expected,
            ">": actual > expected, ">=": actual >= expected}[operator]


def _order_key(order_cols):
    def key(row):
        return tuple((row.get(col) is None, row.get(col)) for col in order_cols)
    return key


# --------------------------------------------------------------------------- result

class FakeResult:
    def __init__(self, rows):
        self._rows = rows

    def __iter__(self):
        return iter(self._rows)

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return list(self._rows)


class FakeCursor:
    def __init__(self, conn):
        self.conn = conn
        self._result = FakeResult([])

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        self._result = self.conn.execute(sql, params)
        return self

    def executemany(self, sql, seq):
        for params in seq:
            self.conn.execute(sql, params)
        self._result = FakeResult([])

    def fetchone(self):
        return self._result.fetchone()

    def fetchall(self):
        return self._result.fetchall()


# --------------------------------------------------------------------------- connection

class FakeConn:
    def __init__(self):
        STORE.conn_seq += 1
        self.id = STORE.conn_seq
        self._snapshots = []
        self._locks: list[tuple] = []
        self._lock_depths = []

    def __enter__(self):
        self._push_snapshot()
        return self

    def __exit__(self, exc_type, *_):
        if exc_type is not None:
            self._rollback_to(0)
        else:
            self._snapshots.pop()
        self._release_locks(0)
        return False

    def transaction(self):
        return _Savepoint(self)

    def cursor(self):
        return FakeCursor(self)

    def _push_snapshot(self):
        with STORE.global_lock:
            self._snapshots.append(copy.deepcopy(STORE.tables))
            self._lock_depths.append(len(self._locks))

    def _rollback_to(self, index):
        with STORE.global_lock:
            snapshot = self._snapshots[index]
            STORE.tables.clear()
            STORE.tables.update(copy.deepcopy(snapshot))
            self._snapshots = self._snapshots[:index]

    def _release_locks(self, depth):
        with STORE.global_lock:
            remaining, released = self._locks[:depth], self._locks[depth:]
            for key in released:
                if STORE.row_locks.get(key) == self.id:
                    del STORE.row_locks[key]
            self._locks = remaining
            if released:
                STORE.row_cond.notify_all()

    def _lock_row(self, table, pk_value, timeout=1):
        key = (table, pk_value)
        deadline = time.monotonic() + timeout
        with STORE.global_lock:
            while key in STORE.row_locks and STORE.row_locks[key] != self.id:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError(f"row lock wait timed out: {key}")
                STORE.row_cond.wait(remaining)
            STORE.row_locks[key] = self.id
            if key not in self._locks:
                self._locks.append(key)

    # ------------------------------------------------------------- enforcement
    def _check_unique(self, table_name, row, replacing_id=None, replacing_row=None):
        table = STORE.tables[table_name]

        def is_self(other):
            if replacing_row is not None:
                return other is replacing_row
            if replacing_id is not None and table["identity"]:
                return other.get(table["identity"]) == replacing_id
            return False

        for cols in table["uniques"]:
            for other in table["rows"]:
                if is_self(other):
                    continue
                if all(other.get(col) == row.get(col) for col in cols):
                    raise UniqueViolation(f"unique constraint on {table_name}({cols})")
        pk = table["pk"]
        if pk:
            for other in table["rows"]:
                if is_self(other):
                    continue
                if all(other.get(col) == row.get(col) for col in pk) and any(
                    row.get(col) is not None for col in pk
                ):
                    raise UniqueViolation(f"primary key on {table_name}")
        for index in STORE.indexes:
            if not index["unique"] or index["table"] != table_name:
                continue
            if not _eval_conditions(index["predicate"], row):
                continue
            for other in table["rows"]:
                if is_self(other):
                    continue
                if not _eval_conditions(index["predicate"], other):
                    continue
                if all(other.get(col) == row.get(col) for col in index["cols"]):
                    raise UniqueViolation(f"unique index {index['name']}")
        for col, allowed in table["checks"].items():
            if row.get(col) is not None and row[col] not in allowed:
                raise ValueError(f"check violation on {table_name}.{col}")

    # ------------------------------------------------------------- execute
    def execute(self, sql, params=None):
        clean_sql = "\n".join(
            line for line in sql.splitlines() if not line.strip().startswith("--")
        )
        text = re.sub(r"\s+", " ", clean_sql.strip())
        bindings = _Bindings(params)
        first = text.split()[0].upper()
        with STORE.global_lock:
            if first == "CREATE" or first == "ALTER" or first == "DROP":
                _run_ddl(text)
                return FakeResult([])
            if first == "INSERT":
                return self._insert(text, bindings)
            if first == "UPDATE":
                return self._update(text, bindings)
            if first == "DELETE":
                return self._delete(text, bindings)
            if first in {"SELECT", "WITH"}:
                return self._select(text, bindings)
            raise NotImplementedError(text)

    def _insert(self, text, bindings):
        match = re.match(
            r"INSERT INTO (\w+)\s*\((.*?)\)\s*VALUES\s*\((.*?)\)\s*"
            r"(?:ON CONFLICT(?:\s*\((.*?)\))?\s+DO\s+NOTHING\s*)?(RETURNING .*)?$",
            text,
        )
        table_name, cols_raw, values_raw, conflict_col, returning = match.groups()
        table = STORE.tables[table_name]
        cols = [c.strip() for c in cols_raw.split(",")]
        values = [_atom(v.strip(), bindings) for v in values_raw.split(",")]
        if conflict_col:
            conflict_value = dict(zip(cols, values)).get(conflict_col.strip())
            if any(row.get(conflict_col.strip()) == conflict_value for row in table["rows"]):
                return FakeResult([])
        row = {}
        for col in table["columns"]:
            default = table["defaults"].get(col)
            row[col] = default() if callable(default) else default
        if table["identity"] and table["identity"] not in cols:
            row[table["identity"]] = STORE.sequences[table_name]
            STORE.sequences[table_name] += 1
        row.update(dict(zip(cols, values)))
        if table["identity"] and table["identity"] in cols:
            STORE.sequences[table_name] = max(
                STORE.sequences[table_name], int(row[table["identity"]]) + 1
            )
        self._check_unique(table_name, row)
        table["rows"].append(row)
        if returning:
            return FakeResult([copy.deepcopy(row)])
        return FakeResult([])

    def _update(self, text, bindings):
        match = re.match(r"UPDATE (\w+)\s+SET\s+(.*?)\s+WHERE\s+(.*)$", text)
        table_name, assignments, where = match.groups()
        table = STORE.tables[table_name]
        # Parameters are positioned SET-first, then WHERE; consume them in that order.
        assignment_parts = assignments.split(",")
        changes = []
        for assignment in assignment_parts:
            col, raw = assignment.split("=", 1)
            changes.append((col.strip(), _atom(raw.strip(), bindings)))
        conditions = _parse_where(where, bindings)
        returned = []
        for row in table["rows"]:
            if not _row_matches(conditions, row):
                continue
            candidate = dict(row)
            candidate.update(changes)
            self._check_unique(table_name, candidate, replacing_row=row)
            row.update(changes)
            returned.append(row)
        return FakeResult(copy.deepcopy(returned))

    def _delete(self, text, bindings):
        match = re.match(r"DELETE FROM (\w+)(?:\s+WHERE\s+(.*))?$", text)
        table_name, where = match.groups()
        table = STORE.tables[table_name]
        if where:
            conditions = _parse_where(where, bindings)
            table["rows"] = [row for row in table["rows"] if not _row_matches(conditions, row)]
        else:
            table["rows"].clear()
        return FakeResult([])

    # ------------------------------------------------------------- selects
    def _select(self, text, bindings):
        if "pg_advisory_xact_lock" in text:
            return FakeResult([{"lock": True}])
        for handler in SPECIAL_SELECTS:
            match = handler.pattern.match(text)
            if match:
                return handler.func(self, match, bindings)
        return _generic_select(self, text, bindings)


class _Savepoint:
    def __init__(self, conn):
        self.conn = conn

    def __enter__(self):
        self.conn._push_snapshot()
        self.depth = len(self.conn._locks)
        return self

    def __exit__(self, exc_type, *_):
        if exc_type is not None:
            self.conn._rollback_to(len(self.conn._snapshots) - 1)
            self.conn._release_locks(self.depth)
        else:
            self.conn._snapshots.pop()
        return False


# ----------------------------------------------------------------- generic select

def _generic_select(conn, text, bindings):
    match = re.match(
        r"SELECT\s+(.*?)\s+FROM\s+(\w+)(?:\s+\w+)?(?:\s+WHERE\s+(.*?))?"
        r"(?:\s+ORDER BY\s+(.*?))?(?:\s+LIMIT\s+(\d+))?(?:\s+FOR UPDATE(?:\s+OF\s+\w+)?)?$",
        text,
    )
    if not match:
        raise NotImplementedError(f"select not supported: {text}")
    select_cols, table_name, where, order, limit = match.groups()
    table = STORE.tables[table_name]
    conditions = _parse_where(where or "", bindings)
    rows = [copy.deepcopy(row) for row in table["rows"] if _row_matches(conditions, row)]
    if order:
        order_cols = [c.strip().split(".")[-1] for c in order.split(",")]
        rows.sort(key=_order_key(order_cols))
    if limit:
        rows = rows[: int(limit)]
    wants_lock = "FOR UPDATE" in text
    if wants_lock and table["pk"]:
        for row in rows:
            conn._lock_row(table_name, row.get(table["pk"][0]))
    if select_cols.strip() == "*":
        return FakeResult(rows)
    cols = [c.strip().split(".")[-1] for c in select_cols.split(",")]
    projected = [{col: row.get(col) for col in cols} for row in rows]
    return FakeResult(projected)


# ----------------------------------------------------------------- special selects

class _Special:
    def __init__(self, pattern, func):
        self.pattern = re.compile(pattern, re.S | re.IGNORECASE)
        self.func = func


def _queued_jobs(conn, match, bindings):
    table = STORE.tables["jobs"]
    rows = [row for row in table["rows"] if row["status"] == "queued"]
    rows.sort(key=lambda r: r["id"])
    rows = rows[:1]
    for row in rows:
        conn._lock_row("jobs", row["id"])
    cols = ["id", "kind", "payload"]
    return FakeResult([{col: copy.deepcopy(row.get(col)) for col in cols} for row in rows])


def _held_stocked_cases(conn, match, bindings):
    judge = bindings.take()
    marked_case_ids = {row["case_id"] for row in STORE.tables["blind_marks"]["rows"] if row["judge"] == judge}
    rows = []
    for row in STORE.tables["wipe_cases"]["rows"]:
        if row["state"] == "stocked" and row["id"] in marked_case_ids:
            conn._lock_row("wipe_cases", row["id"])
            rows.append(copy.deepcopy(row))
    rows.sort(key=lambda r: r["id"])
    return FakeResult(rows)


def _shelves(conn, match, bindings):
    receipts = STORE.tables["cabinet_receipts"]["rows"]
    cases = {row["id"]: row for row in STORE.tables["wipe_cases"]["rows"]}
    rows = []
    for receipt in receipts:
        if receipt["issued_at"] is None and receipt["released_at"] is None:
            case = cases[receipt["case_id"]]
            rows.append({"cabinet_slot": receipt["cabinet_slot"], "case_id": receipt["case_id"],
                         "face_code": case["face_code"], "booked_at": receipt["booked_at"]})
    rows.sort(key=lambda r: r["cabinet_slot"])
    return FakeResult(rows)


def _inventory(conn, match, bindings):
    faces = STORE.tables["gallery_faces"]["rows"]
    active = {"collecting", "queued", "recheck", "reusable", "stocked"}
    current = {}
    for case in STORE.tables["wipe_cases"]["rows"]:
        if case["state"] in active:
            current[case["face_code"]] = case
    rows = []
    for face in sorted(faces, key=lambda r: r["code"]):
        case = current.get(face["code"])
        rows.append({"code": face["code"], "surface": face["surface"], "label": face["label"],
                     "current_case": case["id"] if case else None,
                     "review_state": case["state"] if case else None})
    return FakeResult(rows)


def _strip_detail(conn, match, bindings):
    case_id = bindings.take()
    strips = sorted(
        (row for row in STORE.tables["wipe_strips"]["rows"] if row["case_id"] == case_id),
        key=lambda r: r["strip_code"],
    )
    estimates = {(row["case_id"], row["strip_code"]): row
                 for row in STORE.tables["wipe_estimates"]["rows"] if row["case_id"] == case_id}
    marks = [row for row in STORE.tables["blind_marks"]["rows"] if row["case_id"] == case_id]
    rows = []
    for strip in strips:
        estimate = estimates.get((case_id, strip["strip_code"]))
        mark_count = sum(1 for mark in marks
                         if mark["strip_code"] == strip["strip_code"])
        rows.append({
            "strip_code": strip["strip_code"], "medium": strip["medium"], "passes": strip["passes"],
            "neutral_probability": estimate["neutral_probability"] if estimate else None,
            "latent_quality": estimate["latent_quality"] if estimate else None,
            "marks": mark_count,
        })
    return FakeResult(rows)


def _join(t1, t2, on_left, on_right, cols, where_conditions, order_cols):
    left_rows = STORE.tables[t1]["rows"]
    right_by_key = {}
    for row in STORE.tables[t2]["rows"]:
        right_by_key.setdefault(row[on_right], []).append(row)
    joined = []
    for left in left_rows:
        matches = right_by_key.get(left[on_left], [])
        if not matches:
            merged = dict(left)
            merged.update({col: None for col in cols if col not in merged})
            matches = [merged]
        for right in matches:
            candidate = dict(right)
            candidate.update(left)
            if _row_matches(where_conditions, candidate):
                joined.append({col: candidate.get(col) for col in cols})
    if order_cols:
        joined.sort(key=_order_key(order_cols))
    return joined


def _recheck_holds(conn, match, bindings):
    recheck_id = bindings.take()
    conditions = _parse_where(f"h.recheck_id = {recheck_id}", _Bindings([]))
    rows = _join(
        "judge_recheck_holds", "wipe_cases", "case_id", "id",
        ["id", "case_id", "face_code", "cabinet_slot", "outcome", "hold_reason",
         "evidence", "created_at", "decided_at"],
        conditions, ["id"],
    )
    return FakeResult(rows)


def _active_hold(conn, match, bindings):
    case_id = bindings.take()
    holds = [row for row in STORE.tables["judge_recheck_holds"]["rows"] if row["case_id"] == case_id]
    rechecks = {row["id"]: row for row in STORE.tables["judge_rechecks"]["rows"]}
    live = [hold for hold in holds if hold["outcome"] in {"held", "fit_failed"}]
    live.sort(key=lambda r: r["id"], reverse=True)
    rows = []
    for hold in live[:1]:
        conn._lock_row("judge_recheck_holds", hold["id"])
        recheck = rechecks[hold["recheck_id"]]
        rows.append({"id": hold["id"], "recheck_id": hold["recheck_id"],
                     "cabinet_slot": hold["cabinet_slot"], "outcome": hold["outcome"],
                     "hold_reason": hold["hold_reason"], "evidence": copy.deepcopy(hold["evidence"]),
                     "created_at": hold["created_at"], "decided_at": hold["decided_at"],
                     "excluded_judge": recheck["judge"]})
    return FakeResult(rows)


def _case_holds(conn, match, bindings):
    case_id = bindings.take()
    holds = [row for row in STORE.tables["judge_recheck_holds"]["rows"] if row["case_id"] == case_id]
    rechecks = {row["id"]: row for row in STORE.tables["judge_rechecks"]["rows"]}
    rows = []
    for hold in sorted(holds, key=lambda r: r["id"]):
        recheck = rechecks[hold["recheck_id"]]
        rows.append({"id": hold["id"], "recheck_id": hold["recheck_id"],
                     "excluded_judge": recheck["judge"], "cabinet_slot": hold["cabinet_slot"],
                     "outcome": hold["outcome"], "hold_reason": hold["hold_reason"],
                     "evidence": copy.deepcopy(hold["evidence"]),
                     "created_at": hold["created_at"], "decided_at": hold["decided_at"]})
    return FakeResult(rows)


SPECIAL_SELECTS = [
    _Special(r"SELECT id, kind, payload FROM jobs WHERE status = 'queued'.*", _queued_jobs),
    _Special(r"SELECT w\.\* FROM wipe_cases w WHERE w\.state\s*=\s*'stocked' AND EXISTS.*"
             r"ORDER BY w\.id FOR UPDATE OF w", _held_stocked_cases),
    _Special(r"SELECT c\.cabinet_slot.*FROM cabinet_receipts c JOIN wipe_cases w.*", _shelves),
    _Special(r"SELECT f\.\*,c\.id AS current_case.*FROM gallery_faces f LEFT JOIN wipe_cases c.*", _inventory),
    _Special(r"SELECT s\.strip_code.*FROM wipe_strips s LEFT JOIN wipe_estimates e.*", _strip_detail),
    _Special(r"SELECT h\.id,h\.recheck_id,h\.cabinet_slot,h\.outcome.*FROM judge_recheck_holds h "
             r"JOIN judge_rechecks r ON r\.id=h\.recheck_id.*", _active_hold),
    _Special(r"SELECT h\.id,h\.recheck_id,r\.judge AS excluded_judge.*FROM judge_recheck_holds h "
             r"JOIN judge_rechecks r ON r\.id=h\.recheck_id.*", _case_holds),
    _Special(r"SELECT h\.id,h\.case_id,w\.face_code.*FROM judge_recheck_holds h "
             r"JOIN wipe_cases w ON w\.id=h\.case_id.*", _recheck_holds),
    _Special(r"SELECT h\.id.*FROM judge_recheck_holds h JOIN wipe_cases w ON w\.id = h\.case_id.*",
             _recheck_holds),
    _Special(r"SELECT h\.id.*FROM judge_recheck_holds h JOIN judge_rechecks r ON r\.id = h\.recheck_id.*",
             _case_holds),
]


def connect(dsn=None, row_factory=None, connect_timeout=None):
    return FakeConn()
