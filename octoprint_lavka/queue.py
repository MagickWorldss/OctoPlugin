import json
import os
import re
import shutil
import uuid
from datetime import datetime, timezone

MAX_BYTES = 50 * 1024 * 1024
MAX_OPEN = 30
ALLOWED = {".stl", ".3mf"}

SHIPPING_OPTIONS = {
    "pickup": {"label": "Самовывоз, Вильнюс", "price_eur": 0.0},
    "lp_xs": {"label": "LP Express Lietuva, XS", "price_eur": 2.05},
    "lp_s": {"label": "LP Express Lietuva, S", "price_eur": 2.55},
    "lp_m": {"label": "LP Express Lietuva, M", "price_eur": 3.60},
    "lp_l": {"label": "LP Express Lietuva, L", "price_eur": 4.55},
    "lp_xl": {"label": "LP Express Lietuva, XL", "price_eur": 6.95},
    "lp_door_m": {"label": "LP Express до двери, XS–M", "price_eur": 8.99},
    "lp_door_l": {"label": "LP Express до двери, L", "price_eur": 10.99},
    "lp_door_xl": {"label": "LP Express до двери, XL", "price_eur": 12.99},
}

DEFAULT_PLASTICS = "PLA\nPETG"
DEFAULT_COLORS = "белый\nчёрный\nсерый\nкрасный\nсиний"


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


def _bot_username_path():
    return os.path.join(data_dir(), "bot_username.txt")


def _materials_path():
    return os.path.join(data_dir(), "materials.json")


def _events_path():
    return os.path.join(data_dir(), "events.json")


def _public_status_path():
    return os.path.join(data_dir(), "public_status.json")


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
    os.chmod(path, 0o644)


def read_bot_username():
    env = os.environ.get("LAVKA_BOT_USERNAME", "").strip().lstrip("@")
    if env:
        return env[:64]
    try:
        with open(_bot_username_path(), encoding="utf-8") as handle:
            return " ".join(handle.read().split()).lstrip("@")[:64]
    except OSError:
        return ""


def _owner_id_path():
    return os.path.join(data_dir(), "owner_user_id.txt")


def read_owner_user_id():
    try:
        with open(_owner_id_path(), encoding="utf-8") as handle:
            return " ".join(handle.read().split())[:32]
    except OSError:
        return ""


def write_owner_user_id(value):
    value = " ".join(str(value or "").split())[:32]
    path = _owner_id_path()
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(value)
    os.chmod(path, 0o600)


def write_bot_username(value):
    value = " ".join(str(value or "").split()).lstrip("@")[:64]
    if not value:
        return
    path = _bot_username_path()
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(value)
    os.chmod(path, 0o644)


def _parse_stock_lines(text, default):
    source = (text or "").strip() or default
    items = []
    for raw in source.splitlines():
        line = raw.strip()
        if not line:
            continue
        in_stock = True
        if line.startswith("- "):
            in_stock = False
            line = line[2:].strip()
        elif line.startswith("#"):
            in_stock = False
            line = line.lstrip("#").strip()
        name = line[:80]
        if name:
            items.append({"name": name, "in_stock": in_stock})
    return items


def write_materials(plastics_text, colors_text, shipping_note=""):
    data = {
        "plastics": _parse_stock_lines(plastics_text, DEFAULT_PLASTICS),
        "colors": _parse_stock_lines(colors_text, DEFAULT_COLORS),
        "shipping_note": " ".join(str(shipping_note or "").split())[:500],
        "updated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    path = _materials_path()
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)
    os.chmod(path, 0o666)
    return data


def read_materials():
    path = _materials_path()
    if not os.path.exists(path):
        return write_materials(DEFAULT_PLASTICS, DEFAULT_COLORS, "")
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
        if isinstance(data, dict):
            return data
    except (OSError, json.JSONDecodeError):
        pass
    return write_materials(DEFAULT_PLASTICS, DEFAULT_COLORS, "")


def materials_for_public():
    data = read_materials()
    return {
        "plastics": [p["name"] for p in data.get("plastics", []) if p.get("in_stock")],
        "colors": [c["name"] for c in data.get("colors", []) if c.get("in_stock")],
        "shipping": [
            {"id": key, "label": opt["label"], "price_eur": opt["price_eur"]}
            for key, opt in SHIPPING_OPTIONS.items()
        ],
        "shipping_note": data.get("shipping_note") or "",
    }


def read_public_status():
    try:
        with open(_public_status_path(), encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, json.JSONDecodeError):
        return {
            "state": "offline",
            "state_label": "Нет данных",
            "progress": 0,
            "filename": "",
            "printing": False,
        }


def write_public_status(payload):
    path = _public_status_path()
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
    os.chmod(path, 0o666)


def push_event(event_type, payload=None):
    row = {
        "id": uuid.uuid4().hex[:12],
        "type": event_type,
        "payload": payload or {},
        "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    path = _events_path()
    events = []
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as handle:
                events = json.load(handle)
            if not isinstance(events, list):
                events = []
        except (OSError, json.JSONDecodeError):
            events = []
    events.append(row)
    events = events[-200:]
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(events, handle, ensure_ascii=False, indent=2)
    os.chmod(path, 0o666)
    return row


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
    os.chmod(_queue_path(), 0o600)


def _with_queue(mutator):
    path = _queue_path()
    if not os.path.exists(path):
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("[]")
        os.chmod(path, 0o600)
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


def _normalize_telegram(value):
    contact = " ".join(str(value or "").split())
    if not contact:
        return ""
    if not contact.startswith("@") and contact.isdigit() is False:
        if re.match(r"^[A-Za-z][A-Za-z0-9_]{4,31}$", contact.lstrip("@")):
            contact = "@" + contact.lstrip("@")
    return contact[:64]


def _validate_shipping(shipping_id):
    key = (shipping_id or "pickup").strip().lower()
    if key not in SHIPPING_OPTIONS:
        raise ValueError("Выберите доставку из списка")
    return key


def _check_stock(plastic, color):
    mats = materials_for_public()
    plastics = {item.casefold(): item for item in mats.get("plastics") or []}
    colors = {item.casefold(): item for item in mats.get("colors") or []}
    chosen_plastic = " ".join(str(plastic or "").split())[:40]
    chosen_color = " ".join(str(color or "").split())[:40]
    if plastics and chosen_plastic.casefold() not in plastics:
        raise ValueError("Этого пластика нет в наличии")
    if colors and chosen_color.casefold() not in colors:
        raise ValueError("Этого цвета нет в наличии")
    return plastics.get(chosen_plastic.casefold(), chosen_plastic), colors.get(chosen_color.casefold(), chosen_color)


def _place(shipping, address):
    text = " ".join(str(address or "").split())[:200]
    if shipping != "pickup" and len(text) < 3:
        raise ValueError("Напишите город и постамат или адрес")
    return text


def add_order(
    original_name,
    telegram,
    note,
    payload,
    plastic="",
    color="",
    shipping="pickup",
    source_order_id="",
    address="",
    chat_id="",
):
    ext = os.path.splitext(original_name or "")[1].lower()
    if ext not in ALLOWED:
        raise ValueError("Нужен файл STL или 3MF")
    if len(payload) > MAX_BYTES:
        raise ValueError("Файл больше 50 МБ")
    contact = _normalize_telegram(telegram)
    if not contact or len(contact) > 64:
        raise ValueError("Напишите Telegram, куда ответить")
    ship = _validate_shipping(shipping)
    plastic, color = _check_stock(plastic, color)
    place = _place(ship, address)
    linked = str(chat_id).strip() if str(chat_id).strip().isdigit() else ""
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
        "plastic": plastic,
        "color": color,
        "shipping": ship,
        "shipping_label": SHIPPING_OPTIONS[ship]["label"],
        "shipping_eur": SHIPPING_OPTIONS[ship]["price_eur"],
        "address": place,
        "chat_id": linked,
        "status": "new",
        "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "print_name": "",
        "copied_from": source_order_id or "",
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


def duplicate_order_from_printing(
    telegram, note="", plastic="", color="", shipping="pickup", address="", chat_id=""
):
    contact = _normalize_telegram(telegram)
    if not contact:
        raise ValueError("Напишите Telegram, куда ответить")
    ship = _validate_shipping(shipping)
    plastic, color = _check_stock(plastic, color)
    place = _place(ship, address)
    linked = str(chat_id).strip() if str(chat_id).strip().isdigit() else ""

    def mutate(orders):
        source = None
        for order in orders:
            if order.get("status") == "printing":
                source = order
                break
        if not source:
            raise ValueError("Сейчас ничего не печатается")
        stored_name = source.get("stored_name")
        if not stored_name:
            raise ValueError("У текущей печати нет файла заказа")
        src_path = os.path.join(data_dir(), "uploads", stored_name)
        if not os.path.isfile(src_path):
            raise ValueError("Файл текущей печати не найден")
        safe = re.sub(r"[^A-Za-z0-9._-]+", "_", source.get("original_name") or "copy.stl")[:80]
        new_stored = uuid.uuid4().hex[:10] + "_" + safe
        dst_path = os.path.join(data_dir(), "uploads", new_stored)
        shutil.copy2(src_path, dst_path)
        os.chmod(dst_path, 0o600)
        new_order = {
            "id": uuid.uuid4().hex[:8],
            "original_name": source.get("original_name") or "копия.stl",
            "stored_name": new_stored,
            "telegram": contact,
            "chat_id": linked,
            "note": " ".join(str(note or "").split())[:280],
            "plastic": plastic,
            "color": color,
            "shipping": ship,
            "shipping_label": SHIPPING_OPTIONS[ship]["label"],
            "shipping_eur": SHIPPING_OPTIONS[ship]["price_eur"],
            "address": place,
            "status": "new",
            "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "print_name": "",
            "copied_from": source.get("id") or "",
        }
        open_count = sum(1 for item in orders if item.get("status") in ("new", "printing"))
        if open_count >= MAX_OPEN:
            try:
                os.remove(dst_path)
            except OSError:
                pass
            raise ValueError("Очередь заполнена")
        orders.append(new_order)
        return new_order

    return _with_queue(mutate)


def attach_chat(username, chat_id):
    uname = str(username or "").strip().lstrip("@").lower()
    if not uname or not str(chat_id).isdigit():
        return []

    def mutate(orders):
        linked = []
        for order in orders:
            if order.get("chat_id"):
                continue
            contact = str(order.get("telegram") or "").strip().lstrip("@").lower()
            if contact and contact == uname:
                order["chat_id"] = str(int(chat_id))
                linked.append(order)
        return linked

    return _with_queue(mutate)


def find_printing_order():
    for order in list_orders():
        if order.get("status") == "printing":
            return order
    return None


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