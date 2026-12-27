"""The four tools of the bonding work-order agent.

Every calculation happens here, not in the model. Each tool returns a dict that
can be sent as JSON; on a problem it returns {"error": "..."} and never crashes.
"""
import csv
import difflib
import functools
import os
from datetime import date
from pathlib import Path

MIN_QTY = 5
MAX_QTY = 16
DEFAULT_DATA_DIR = Path(__file__).resolve().parent.parent / "data"


class ToolError(Exception):
    """A problem the agent should see and explain to the user."""


def safe(func):
    """Turns any failure into {"error": "..."} instead of a crash."""
    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        try:
            return func(*args, **kwargs)
        except ToolError as e:
            return {"error": str(e)}
        except FileNotFoundError as e:
            return {"error": f"Data file missing: {Path(e.filename).name}. Run python data/generate.py"}
        except (KeyError, ValueError, TypeError, OSError) as e:
            return {"error": f"Tool failed: {type(e).__name__}: {e}"}
    return wrapper


# ---------- reading and writing the CSV files ----------

def _path(name):
    # BONDING_DATA_DIR lets tests and the evaluation work on a separate copy.
    return Path(os.environ.get("BONDING_DATA_DIR") or DEFAULT_DATA_DIR) / name


def _read(name):
    with open(_path(name), newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _write(name, rows, header):
    path = _path(name)
    temp = path.with_suffix(".tmp")
    with open(temp, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, header, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    os.replace(temp, path)


# ---------- checking the input ----------

def _check_item(item):
    known = [row["item"] for row in _read("stock.csv")]
    name = str(item).strip().upper()
    if name not in known:
        close = difflib.get_close_matches(name, known, n=3)
        hint = f" Similar items: {', '.join(close)}." if close else ""
        raise ToolError(f"Item '{item}' does not exist.{hint}")
    return name


def _check_whole(value, label):
    if isinstance(value, bool) or not isinstance(value, int):
        raise ToolError(f"{label} must be a whole number, got {value!r}.")
    return value


def _check_date(value):
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        raise ToolError(f"due_until must look like 2027-01-15, got {value!r}.") from None


# ---------- the rules ----------

def split_quantity(qty):
    """Fills orders of 16. A remainder of 5 or more is opened, a smaller one waits."""
    full, rest = divmod(qty, MAX_QTY)
    orders = [MAX_QTY] * full
    if rest >= MIN_QTY:
        return orders + [rest], 0
    return orders, rest


def _needs(item=None, due_until=None):
    """need = customer orders - stock - quantity already in open work orders."""
    limit = _check_date(due_until) if due_until else None
    result = {}
    for row in _read("stock.csv"):
        result[row["item"]] = {"item": row["item"], "ordered": 0, "stock": int(row["qty"]),
                               "in_open_work_orders": 0}
    for row in _read("orders.csv"):
        if limit is None or date.fromisoformat(row["due_date"]) <= limit:
            result[row["item"]]["ordered"] += int(row["qty"])
    for row in _read("work_orders.csv"):
        if row["status"] == "open":
            result[row["item"]]["in_open_work_orders"] += int(row["qty"])
    finished = {row["item"]: int(row["qty_finished"]) for row in _read("abrasive.csv")}
    for r in result.values():
        r["need"] = max(0, r["ordered"] - r["stock"] - r["in_open_work_orders"])
        r["finished_abrasive"] = finished.get(r["item"], 0)
        r["can_open_now"] = min(r["need"], r["finished_abrasive"])
    return [result[item]] if item else list(result.values())


def _plan(row):
    orders, remainder = split_quantity(row["can_open_now"])
    not_ready = row["need"] - row["can_open_now"]
    reasons = []
    if row["need"] == 0:
        reasons.append("nothing needed: stock and open work orders cover the customer orders")
    if not_ready:
        reasons.append(f"{not_ready} units did not finish Abrasive yet")
    if remainder:
        reasons.append(f"{remainder} ready units are below the minimum of {MIN_QTY}")
    return {"item": row["item"], "need": row["need"], "can_open_now": row["can_open_now"],
            "work_orders": orders, "waiting": not_ready + remainder,
            "why_waiting": "; ".join(reasons) or None}


# ---------- the four tools ----------

@safe
def get_abrasive_status(item=None):
    """Which items finished Abrasive, and how much of each is ready for bonding."""
    wanted = _check_item(item) if item else None
    items = []
    for row in _read("abrasive.csv"):
        if wanted and row["item"] != wanted:
            continue
        received, finished = int(row["qty_received"]), int(row["qty_finished"])
        if finished == 0:
            status = "not finished"
        elif finished < received:
            status = "partly finished"
        else:
            status = "finished"
        items.append({"item": row["item"], "received": received, "finished": finished,
                      "status": status, "finish_date": (row["finish_date"] or None) if finished else None})
    return {"items": items}


@safe
def calc_bonding_need(item=None, due_until=None):
    """How much bonding each item needs, with the numbers behind it."""
    wanted = _check_item(item) if item else None
    rows = _needs(wanted, due_until)
    if wanted:
        return {"items": rows}
    needed = [r for r in rows if r["need"] > 0]
    return {"items": needed, "items_with_no_need": len(rows) - len(needed)}


@safe
def split_work_orders(item=None, qty=None):
    """Splits into work orders of 5-16. With no qty, uses the real need of the item (or of all items)."""
    wanted = _check_item(item) if item else None
    if qty is not None:
        if _check_whole(qty, "qty") < 0:
            raise ToolError("qty cannot be negative.")
        orders, waiting = split_quantity(qty)
        result = {"item": wanted, "qty": qty, "work_orders": orders, "waiting": waiting}
        if wanted:
            result["can_open_now"] = _needs(wanted)[0]["can_open_now"]
            if qty > result["can_open_now"]:
                result["note"] = "This is only a calculation: qty is more than can be opened now."
        return result
    plans = [_plan(row) for row in _needs(wanted)]
    if wanted:
        return {"plans": plans}
    plans = [p for p in plans if p["need"] > 0]
    return {"plans": plans, "total_work_orders": sum(len(p["work_orders"]) for p in plans)}


@safe
def create_work_orders(item, quantities, approved=False):
    """Opens work orders for one item. Nothing is written until the user approves."""
    item = _check_item(item)
    if not isinstance(quantities, (list, tuple)) or not quantities:
        raise ToolError("quantities must be a non-empty list, for example [16, 16, 6].")
    for q in quantities:
        if not MIN_QTY <= _check_whole(q, "Each quantity") <= MAX_QTY:
            raise ToolError(f"Each work order must be {MIN_QTY}-{MAX_QTY} units, got {q}.")
    total = sum(quantities)
    row = _needs(item)[0]
    if row["finished_abrasive"] == 0:
        raise ToolError(f"{item} has no units that finished Abrasive, so bonding cannot be opened.")
    if total > row["can_open_now"]:
        raise ToolError(f"Only {row['can_open_now']} units of {item} can be opened now, got {total}.")
    expected, _ = split_quantity(total)
    if sorted(quantities, reverse=True) != expected:
        raise ToolError(f"Fill orders of {MAX_QTY} first. The split should be {expected}.")
    if approved is not True:
        return {"status": "needs_approval", "item": item, "quantities": list(quantities),
                "total": total, "message": "Not opened yet. The user must press Approve."}

    work_orders = _read("work_orders.csv")
    last = max((int(w["wo_id"].split("-")[1]) for w in work_orders), default=1000)
    created = [{"wo_id": f"WO-{last + i}", "item": item, "qty": q, "status": "open",
                "created_at": date.today().isoformat()} for i, q in enumerate(quantities, 1)]
    abrasive = _read("abrasive.csv")
    for a in abrasive:
        if a["item"] == item:  # these units moved on to bonding
            a["qty_received"] = int(a["qty_received"]) - total
            a["qty_finished"] = int(a["qty_finished"]) - total
    _write("work_orders.csv", work_orders + created, ["wo_id", "item", "qty", "status", "created_at"])
    _write("abrasive.csv", abrasive, ["item", "qty_received", "qty_finished", "finish_date"])
    return {"status": "created", "item": item, "total": total,
            "work_orders": [{"wo_id": c["wo_id"], "qty": c["qty"]} for c in created]}


# ---------- what the model sees ----------

def _schema(name, description, properties, required=()):
    return {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object", "properties": properties, "required": list(required)}}}


_ITEM = {"type": "string", "description": "Item code, for example A-101. Leave out for all items."}

TOOL_SCHEMAS = [
    _schema("get_abrasive_status",
            "Which items finished the Abrasive station, and how many units are ready for bonding.",
            {"item": _ITEM}),
    _schema("calc_bonding_need",
            "How many units need bonding: customer orders minus stock minus open work orders.",
            {"item": _ITEM, "due_until": {
                "type": "string", "description": "Only orders due up to this date, YYYY-MM-DD."}}),
    _schema("split_work_orders",
            "Splits quantities into work orders of 5-16 units and explains what waits. "
            "Call with no arguments for everything that can be opened today.",
            {"item": _ITEM, "qty": {
                "type": "integer", "description": "Only for a what-if question about a specific quantity."}}),
    _schema("create_work_orders",
            "Asks to open work orders for ONE item. The user must approve in the app before anything is written.",
            {"item": {"type": "string", "description": "Item code, for example A-101."},
             "quantities": {"type": "array", "items": {"type": "integer"},
                            "description": "Quantities from split_work_orders, for example [16, 16, 6]."}},
            ["item", "quantities"]),
]

_FUNCTIONS = {f.__name__: f for f in
              (get_abrasive_status, calc_bonding_need, split_work_orders, create_work_orders)}


def run_tool(name, arguments):
    """Runs a tool the MODEL asked for. The model can never approve by itself:
    `approved` is not in the schemas, so it is refused here. Only the app's
    Approve button calls create_work_orders(..., approved=True)."""
    if name not in _FUNCTIONS:
        return {"error": f"Unknown tool '{name}'. Available: {', '.join(_FUNCTIONS)}."}
    if not isinstance(arguments, dict):
        return {"error": "Tool arguments must be a JSON object."}
    schema = next(s for s in TOOL_SCHEMAS if s["function"]["name"] == name)["function"]["parameters"]
    unknown = set(arguments) - set(schema["properties"])
    if unknown:
        return {"error": f"Unknown arguments for {name}: {', '.join(sorted(unknown))}."}
    missing = set(schema["required"]) - set(arguments)
    if missing:
        return {"error": f"Missing arguments for {name}: {', '.join(sorted(missing))}."}
    return _FUNCTIONS[name](**arguments)
