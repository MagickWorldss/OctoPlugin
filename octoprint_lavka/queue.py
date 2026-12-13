import json
import os
import re
import uuid
from datetime import datetime, timezone

MAX_BYTES = 50 * 1024 * 1024
MAX_OPEN = 30
ALLOWED = {".stl", ".3mf"}


def data_dir():
    override = os.environ.get("LAVKA_DATA")
    if override:
        path = override
    elif os.path.isdir("/octoprint"):
        path = "/octoprint/lavka-data"
    else:
        path = "/opt/stacks/octoprint/lavka-data"
    os.makedirs(path, exist_ok=True)
    os.makedirs(os.path.join(path, "uploads"), exist_ok=True)
    return path


def _queue_path():
    return os.path.join(data_dir(), "queue.json")


def _name_path():
    return os.path.join(data_dir(), "display_name.txt")


def clean_name(value):
    value = " ".join(str(value or "").split())
    value = "".join(ch for ch in value if ch.isalnum() or ch in " -_'’«».")
    value = value[:40].strip(" .-")
    return value or "Лавка"


def read_display_name():
    try:
        with open(_name_path(), encoding="utf-8") as handle:
            return clean_name(handle.read())
    except OSError:
        return "Лавка"


def write_display_name(value):
    path = _name_path()
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(clean_name(value))
    os.chmod(path, 0o666)


def _load(handle):
    handle.seek(0)
    raw = handle.read()
    if not raw.strip():
        return []
    data = json.loads(raw)
    return data if isinstance(data, list) else []


def _save(handle, orders):
    handle.seek(0)
    handle.truncate()
    json.dump(orders, handle, ensure_ascii=False, indent=2)
    handle.flush()
    os.chmod(_queue_path(), 0o666)


def _with_queue(mutator):
    path = _queue_path()
    if not os.path.exists(path):
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("[]")
        os.chmod(path, 0o666)
    with open(path, "r+", encoding="utf-8") as handle:
        import fcntl

        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            orders = _load(handle)
            result = mutator(orders)
            _save(handle, orders)
            return result
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def list_orders():
    path = _queue_path()
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as handle:
        import fcntl

        fcntl.flock(handle, fcntl.LOCK_SH)
        try:
            return _load(handle)
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def stem(name):
    base = os.path.basename(name or "").lower()
    for ext in (".gcode", ".bgcode", ".stl", ".3mf"):
        if base.endswith(ext):
            base = base[: -len(ext)]
    return base.strip()


def _label(status):
    return {
        "new": "ждёт",
        "printing": "печатается",
        "done": "готово",
        "cancelled": "отменено",
    }.get(status, status)


def for_owner():
    rows = []
    for order in list_orders():
        item = dict(order)
        item["status_label"] = _label(order.get("status"))
        rows.append(item)
    rows.sort(key=lambda row: row.get("created") or "", reverse=True)
    return rows


def for_public():
    rows = []
    for order in for_owner():
        if order.get("status") == "cancelled":
            continue
        rows.append(
            {
                "original_name": order.get("original_name") or "",
                "status_label": order.get("status_label") or "",
            }
        )
    return rows


def add_order(original_name, telegram, note, payload):
    ext = os.path.splitext(original_name or "")[1].lower()
    if ext not in ALLOWED:
        raise ValueError("Нужен файл STL или 3MF")
    if len(payload) > MAX_BYTES:
        raise ValueError("Файл больше 50 МБ")
    contact = " ".join(str(telegram or "").split())
    if not contact or len(contact) > 64:
        raise ValueError("Напишите Telegram, куда ответить")
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", os.path.basename(original_name))[:80]
    stored = uuid.uuid4().hex[:10] + "_" + safe
    path = os.path.join(data_dir(), "uploads", stored)
    with open(path, "wb") as handle:
        handle.write(payload)
    os.chmod(path, 0o644)
    order = {
        "id": uuid.uuid4().hex[:8],
        "original_name": os.path.basename(original_name)[:120],
        "stored_name": stored,
        "telegram": contact,
        "note": " ".join(str(note or "").split())[:280],
        "status": "new",
        "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "print_name": "",
    }

    def mutate(orders):
        open_count = sum(1 for item in orders if item.get("status") in ("new", "printing"))
        if open_count >= MAX_OPEN:
            raise ValueError("Очередь заполнена")
        orders.append(order)
        return order

    try:
        return _with_queue(mutate)
    except Exception:
        try:
            os.remove(path)
        except OSError:
            pass
        raise


def mark_printing(order_id, print_name):
    def mutate(orders):
        for order in orders:
            if order.get("id") == order_id and order.get("status") == "new":
                order["status"] = "printing"
                order["print_name"] = os.path.basename(print_name or "")[:120]
                return order
        return None

    return _with_queue(mutate)


def match_print(print_name):
    target = stem(print_name)
    if not target:
        return None

    def mutate(orders):
        for order in orders:
            if order.get("status") != "new":
                continue
            if stem(order.get("original_name")) == target:
                order["status"] = "printing"
                order["print_name"] = os.path.basename(print_name)[:120]
                return order
        return None

    return _with_queue(mutate)


def finish_print(print_name, status):
    target = os.path.basename(print_name or "")

    def mutate(orders):
        found = None
        for order in orders:
            if order.get("status") == "printing" and order.get("print_name") == target:
                order["status"] = status
                found = order
        return found

    return _with_queue(mutate)
