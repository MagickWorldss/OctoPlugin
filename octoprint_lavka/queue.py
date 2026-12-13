import json
import os
import re
import shutil
import uuid
from datetime import datetime, timezone
import urllib.error
import urllib.request
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from octoprint_lavka.i18n import t
from octoprint_lavka.pricing import (
    DEFAULT_SHIPPING_TEXT,
    build_estimate,
    customer_quote,
    density_for_name,
    exact_from_stored,
    gcode_grams_hours_from_path,
    model_volume_cm3,
    normalize_rates,
    owner_price_text,
    parse_shipping_lines,
    parse_spool_lines,
    stars_skip_reason,
)

MAX_BYTES = 50 * 1024 * 1024
MAX_OPEN = 30
ALLOWED = {".stl", ".3mf"}

DEFAULT_PLASTICS = "PLA\nPETG"
DEFAULT_COLORS = "белый\nчёрный\nсерый\nкрасный\nсиний"
# 0 значит «хозяин ещё не назвал цену». 1 XTR в Bot API — одна звезда, не цент.
STARS_PRICE_UNSET = 0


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


def _read_materials_file():
    path = _materials_path()
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
        if isinstance(data, dict):
            return data
    except (OSError, json.JSONDecodeError):
        pass
    return {}


def write_materials(plastics_text, colors_text, shipping_note="", shipping_text=None, rates=None):
    existing = _read_materials_file()
    rates = normalize_rates(existing if rates is None else rates)
    spools = parse_spool_lines(plastics_text, rates["euro_per_gram"])
    if shipping_text is None:
        shipping = existing.get("shipping") if isinstance(existing.get("shipping"), list) else None
    else:
        shipping = parse_shipping_lines(shipping_text)
    if not shipping:
        shipping = parse_shipping_lines(DEFAULT_SHIPPING_TEXT)
    data = {
        "plastics": [{"name": spool["name"], "in_stock": spool["in_stock"]} for spool in spools],
        "spools": spools,
        "colors": _parse_stock_lines(colors_text, DEFAULT_COLORS),
        "shipping_note": " ".join(str(shipping_note or "").split())[:500],
        "shipping": shipping,
        "fill_factor": rates["fill_factor"],
        "euro_per_gram": rates["euro_per_gram"],
        "labor_per_gram": rates["labor_per_gram"],
        "labor_per_hour": rates["labor_per_hour"],
        "minimum_eur": rates["minimum_eur"],
        "euro_per_star": rates["euro_per_star"],
        "updated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    path = _materials_path()
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)
    os.chmod(path, 0o666)
    return data


def read_materials():
    data = _read_materials_file()
    if data:
        return data
    return write_materials(DEFAULT_PLASTICS, DEFAULT_COLORS, "")


def _clean_spools(data, rates):
    spools = []
    raw = data.get("spools")
    if isinstance(raw, list):
        for row in raw:
            if not isinstance(row, dict):
                continue
            name = str(row.get("name") or "").strip()[:80]
            if not name:
                continue
            try:
                euro = float(row.get("euro_per_gram"))
            except (TypeError, ValueError):
                euro = rates["euro_per_gram"]
            try:
                density = float(row.get("density"))
            except (TypeError, ValueError):
                density = density_for_name(name)
            if euro < 0:
                euro = rates["euro_per_gram"]
            if density <= 0:
                density = density_for_name(name)
            spools.append(
                {
                    "name": name,
                    "euro_per_gram": round(euro, 4),
                    "density": round(density, 4),
                    "in_stock": bool(row.get("in_stock", True)),
                }
            )
    if spools:
        return spools
    for row in data.get("plastics") or []:
        if not isinstance(row, dict):
            continue
        name = str(row.get("name") or "").strip()[:80]
        if not name:
            continue
        spools.append(
            {
                "name": name,
                "euro_per_gram": rates["euro_per_gram"],
                "density": density_for_name(name),
                "in_stock": bool(row.get("in_stock", True)),
            }
        )
    return spools


def _clean_shipping(data):
    shipping = []
    for row in data.get("shipping") or []:
        if not isinstance(row, dict):
            continue
        code = str(row.get("code") or "").strip().lower()
        title = str(row.get("title") or "").strip()[:80]
        try:
            euros = round(float(row.get("euros")), 2)
        except (TypeError, ValueError):
            continue
        if not code or not title or euros < 0:
            continue
        shipping.append(
            {
                "code": code,
                "euros": euros,
                "title": title,
                "hint": str(row.get("hint") or "")[:160],
            }
        )
    if shipping:
        return shipping
    return parse_shipping_lines(DEFAULT_SHIPPING_TEXT)


def tariff_state():
    data = read_materials()
    rates = normalize_rates(data)
    colors = data.get("colors") if isinstance(data.get("colors"), list) else []
    return {
        "spools": _clean_spools(data, rates),
        "shipping": _clean_shipping(data),
        "rates": rates,
        "colors": colors,
        "shipping_note": data.get("shipping_note") or "",
    }


def materials_for_public():
    state = tariff_state()
    return {
        "plastics": [spool["name"] for spool in state["spools"] if spool.get("in_stock")],
        "spools": [
            {
                "name": spool["name"],
                "euro_per_gram": spool["euro_per_gram"],
                "density": spool["density"],
            }
            for spool in state["spools"]
            if spool.get("in_stock")
        ],
        "colors": [
            row["name"]
            for row in state["colors"]
            if isinstance(row, dict) and row.get("in_stock") and row.get("name")
        ],
        "shipping": [
            {
                "id": row["code"],
                "label": row["title"],
                "price_eur": row["euros"],
                "hint": row.get("hint") or "",
            }
            for row in state["shipping"]
        ],
        "shipping_note": state["shipping_note"],
        "rates": state["rates"],
    }


def read_public_status():
    try:
        with open(_public_status_path(), encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, json.JSONDecodeError):
        return {
            "state": "offline",
            "state_label": "No data",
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
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        try:
            os.chown(_queue_path(), 1000, 1000)
        except OSError:
            pass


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


def same_model(left, right):
    a = stem(left)
    b = stem(right)
    if not a or not b:
        return False
    if a == b:
        return True
    return a.endswith("_" + b) or b.endswith("_" + a)


def status_key(order):
    order = order or {}
    if order.get("status") == "cancelled":
        return "cancelled"
    if order.get("delivered_at"):
        return "delivered"
    if order.get("shipped_at") or order.get("status") == "shipped":
        return "shipped"
    if order.get("paid_at"):
        return "paid"
    return {"new": "accepted", "printing": "printing", "done": "printed"}.get(
        order.get("status"), order.get("status") or ""
    )


def status_label(order, lang="en"):
    key = status_key(order)
    named = {
        "cancelled": "status_cancelled",
        "delivered": "status_delivered",
        "shipped": "status_shipped",
        "paid": "status_paid",
        "accepted": "status_accepted",
        "printing": "status_printing",
        "printed": "status_printed",
    }.get(key)
    if not named:
        return key
    return t(lang, named)


def order_ref(order):
    """Короткий номер для комментария к переводу. У старых заказов остаётся id."""
    order = order or {}
    try:
        if str(order.get("number") or "").strip() != "":
            return str(int(order.get("number")))
    except (TypeError, ValueError):
        pass
    return str(order.get("id") or "")


def _next_number(orders):
    highest = 0
    for order in orders:
        try:
            highest = max(highest, int(order.get("number") or 0))
        except (TypeError, ValueError):
            continue
    return highest + 1


def revolut_payment_url(base_url, total_eur, ref):
    """Ссылка Revolut с суммой в центах и номером заказа в note. Чужой https не переписывается."""
    raw = str(base_url or "").strip()
    if not raw.startswith("https://"):
        return ""
    parts = urlparse(raw)
    host = parts.netloc.lower()
    if not host.endswith("revolut.me"):
        return raw
    try:
        cents = int(round(float(total_eur) * 100))
    except (TypeError, ValueError):
        cents = 0
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    if cents > 0:
        query["amount"] = str(cents)
        query["currency"] = "EUR"
    note = str(ref or "").strip()
    if note:
        query["note"] = note[:40]
    segs = [seg for seg in (parts.path or "").split("/") if seg]
    path = "/" + segs[0] if segs else "/"
    return urlunparse((parts.scheme, parts.netloc, path, "", urlencode(query), ""))


def for_owner():
    rows = []
    for order in list_orders():
        item = dict(order)
        item["status_key"] = status_key(order)
        item["status_label"] = status_label(order, "en")
        item["price_text"] = owner_price_text(order)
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


def _shipping_row(shipping_id):
    key = (shipping_id or "pickup").strip().lower()
    for row in tariff_state()["shipping"]:
        if row["code"] == key:
            return row
    raise ValueError("Выберите доставку из списка")


def _spool_row(name):
    chosen = " ".join(str(name or "").split())[:80]
    for spool in tariff_state()["spools"]:
        if spool.get("in_stock") and spool["name"].casefold() == chosen.casefold():
            return spool
    raise ValueError("Этой катушки нет в наличии")


def _validate_shipping(shipping_id):
    return _shipping_row(shipping_id)


def _check_stock(plastic, color):
    mats = materials_for_public()
    plastics = {item.casefold(): item for item in mats.get("plastics") or []}
    colors = {item.casefold(): item for item in mats.get("colors") or []}
    chosen_plastic = " ".join(str(plastic or "").split())[:80]
    chosen_color = " ".join(str(color or "").split())[:40]
    if plastics and chosen_plastic.casefold() not in plastics:
        raise ValueError("Этого пластика нет в наличии")
    if colors and chosen_color.casefold() not in colors:
        raise ValueError("Этого цвета нет в наличии")
    return plastics.get(chosen_plastic.casefold(), chosen_plastic), colors.get(chosen_color.casefold(), chosen_color)


def _place(shipping, address):
    text = " ".join(str(address or "").split())[:200]
    euros = float(shipping.get("euros") or 0) if isinstance(shipping, dict) else 0
    if euros > 0 and len(text) < 3:
        raise ValueError("Напишите город и постамат или адрес")
    return text


def _pricing_for(filename, payload, plastic, shipping):
    spool = _spool_row(plastic)
    return build_estimate(
        model_volume_cm3(filename, payload or b""),
        spool,
        shipping,
        tariff_state()["rates"],
    )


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
    allow_empty=False,
):
    ext = os.path.splitext(original_name or "")[1].lower()
    if payload:
        if ext not in ALLOWED:
            raise ValueError("Нужен файл STL или 3MF")
        if len(payload) > MAX_BYTES:
            raise ValueError("Файл больше 50 МБ")
    elif not allow_empty:
        raise ValueError("Нужен файл STL или 3MF")
    contact = _normalize_telegram(telegram)
    if not contact or len(contact) > 64:
        raise ValueError("Напишите Telegram, куда ответить")
    ship = _validate_shipping(shipping)
    plastic, color = _check_stock(plastic, color)
    place = _place(ship, address)
    pricing = _pricing_for(original_name, payload, plastic, ship)
    linked = str(chat_id).strip() if str(chat_id).strip().isdigit() else ""
    stored = ""
    path = ""
    if payload:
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
        "shipping": ship["code"],
        "address": place,
        "chat_id": linked,
        "status": "new",
        "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "print_name": "",
        "copied_from": source_order_id or "",
    }
    order.update(pricing)

    def mutate(orders):
        open_count = sum(1 for item in orders if item.get("status") in ("new", "printing"))
        if open_count >= MAX_OPEN:
            raise ValueError("Очередь заполнена")
        order["number"] = _next_number(orders)
        orders.append(order)
        return order

    try:
        saved = _with_queue(mutate)
    except Exception:
        if path:
            try:
                os.remove(path)
            except OSError:
                pass
        raise
    announce_order(saved)
    return saved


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
        with open(src_path, "rb") as handle:
            payload = handle.read()
        pricing = _pricing_for(source.get("original_name") or "", payload, plastic, ship)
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
            "shipping": ship["code"],
            "address": place,
            "status": "new",
            "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "print_name": "",
            "copied_from": source.get("id") or "",
        }
        new_order.update(pricing)
        open_count = sum(1 for item in orders if item.get("status") in ("new", "printing"))
        if open_count >= MAX_OPEN:
            try:
                os.remove(dst_path)
            except OSError:
                pass
            raise ValueError("Очередь заполнена")
        new_order["number"] = _next_number(orders)
        orders.append(new_order)
        return new_order

    saved = _with_queue(mutate)
    announce_order(saved)
    return saved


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
            if same_model(print_name, order.get("original_name")):
                order["status"] = "printing"
                order["print_name"] = os.path.basename(print_name)[:120]
                return order
        return None

    return _with_queue(mutate)


def _stars_path():
    return os.path.join(data_dir(), "stars_price.txt")


def parse_stars_price(value):
    if value is None or str(value).strip() == "":
        return STARS_PRICE_UNSET
    try:
        number = int(value)
    except (TypeError, ValueError):
        try:
            number = int(float(str(value).strip()))
        except (TypeError, ValueError):
            return STARS_PRICE_UNSET
    if number < 0:
        return STARS_PRICE_UNSET
    return number


def read_stars_price():
    try:
        with open(_stars_path(), encoding="utf-8") as handle:
            return parse_stars_price(handle.read())
    except OSError:
        return STARS_PRICE_UNSET


def write_stars_price(value):
    number = parse_stars_price(value)
    path = _stars_path()
    with open(path, "w", encoding="utf-8") as handle:
        handle.write("%s\n" % number)
    os.chmod(path, 0o644)
    return number


def find_order(order_id):
    oid = str(order_id or "").strip()
    if not oid or len(oid) > 64:
        return None
    for order in list_orders():
        if order.get("id") == oid:
            return dict(order)
    return None


def order_is_paid(order):
    return bool((order or {}).get("paid_at"))


def order_is_shipped(order):
    order = order or {}
    return bool(order.get("shipped_at")) or order.get("status") == "shipped"


def advance_order(order_id, step):
    """paid после печати, shipped после оплаты, delivered после отправки."""
    wanted = str(order_id or "").strip()
    if step not in ("paid", "shipped", "delivered") or not wanted:
        return None

    def mutate(orders):
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        for order in orders:
            if order.get("id") != wanted:
                continue
            if order.get("status") == "cancelled":
                return None
            if step == "paid":
                if order.get("status") != "done" or order.get("paid_at"):
                    return None
                order["paid_at"] = now
                order["payment_method"] = "transfer"
                return dict(order)
            if step == "shipped":
                if not order.get("paid_at") or order.get("shipped_at"):
                    return None
                order["shipped_at"] = now
                return dict(order)
            if not order.get("shipped_at") or order.get("delivered_at"):
                return None
            order["delivered_at"] = now
            return dict(order)
        return None

    return _with_queue(mutate)


def order_owned_by(order, user_id, username):
    order = order or {}
    uid = str(user_id or "")
    if not uid.isdigit():
        return False
    chat = str(order.get("chat_id") or "")
    if chat and chat == uid:
        return True
    contact = str(order.get("telegram") or "").strip().lstrip("@").lower()
    handle = str(username or "").strip().lstrip("@").lower()
    if handle and contact == handle:
        return True
    return contact == "id" + uid


def quote_preview(filename, payload, plastic, shipping, lang="en"):
    ext = os.path.splitext(filename or "")[1].lower()
    if ext not in ALLOWED:
        raise ValueError("Нужен файл STL или 3MF")
    payload = payload or b""
    if len(payload) > MAX_BYTES:
        raise ValueError("Файл больше 50 МБ")
    ship = _validate_shipping(shipping)
    spool = _spool_row(plastic)
    pricing = _pricing_for(filename, payload, spool["name"], ship)
    return customer_quote(pricing, lang)


def quote_printing(plastic, shipping, lang="en"):
    source = find_printing_order()
    if not source or not source.get("stored_name"):
        raise ValueError("Сейчас ничего не печатается")
    path = os.path.join(data_dir(), "uploads", source["stored_name"])
    if not os.path.isfile(path):
        raise ValueError("Файл текущей печати не найден")
    with open(path, "rb") as handle:
        payload = handle.read()
    return quote_preview(source.get("original_name") or "model.stl", payload, plastic, shipping, lang)


def orders_awaiting_exact(print_name):
    target = stem(print_name)
    if not target:
        return []
    rows = []
    for order in list_orders():
        names = [order.get("original_name"), order.get("print_name")]
        if not any(same_model(print_name, name) for name in names):
            continue
        if order.get("pricing_mode") == "exact" or order.get("paid_at"):
            continue
        if order.get("status") not in ("new", "printing", "done"):
            continue
        if "euro_per_gram" not in order or "labor_per_hour" not in order:
            continue
        rows.append(dict(order))
    return rows


def apply_exact_pricing(order_id, grams, hours):
    def mutate(orders):
        for order in orders:
            if order.get("id") != order_id:
                continue
            updated = exact_from_stored(order, grams, hours)
            if not updated:
                return dict(order)
            order.update(updated)
            return dict(order)
        return None

    return _with_queue(mutate)


def stars_checkout_error(order, user_id, username, currency, total_amount, price=None):
    """Пустая строка, если pre_checkout можно подтвердить. Иначе текст для клиента.

    Сумма счёта — поле stars заказа. Аргумент price не читается, чтобы живой
    курс не подменил уже записанную цену.
    """
    del price
    try:
        stars = int((order or {}).get("stars") or 0)
    except (TypeError, ValueError):
        stars = 0
    if order and not order_owned_by(order, user_id, username):
        return "Этот счёт не для этого чата."
    if stars < 1:
        return stars_skip_reason(order) or "Курс звезды не задан."
    if not order:
        return "Заказ не найден."
    if order_is_shipped(order):
        return "Заказ уже отмечен к отправке."
    if order.get("status") != "done":
        return "Оплатить можно только готовую печать."
    if order_is_paid(order):
        return "Этот заказ уже оплачен."
    if currency != "XTR":
        return "Нужны звёзды Telegram."
    try:
        amount = int(total_amount)
    except (TypeError, ValueError):
        return "Сумма счёта нечитаема."
    if amount != stars:
        return "Сумма устарела. Запросите счёт ещё раз."
    return ""


def mark_order_paid(order_id, charge_id, stars_amount):
    charge = str(charge_id or "").strip()[:128]
    if not charge:
        return None
    try:
        stars = int(stars_amount)
    except (TypeError, ValueError):
        return None

    def mutate(orders):
        for order in orders:
            if order.get("id") != order_id:
                continue
            previous = str(order.get("telegram_payment_charge_id") or "")
            if order.get("paid_at") and previous == charge:
                return {"order": dict(order), "fresh": False, "extra": False}
            if order.get("paid_at"):
                order["extra_payment_charge_id"] = charge
                return {"order": dict(order), "fresh": False, "extra": True}
            order["paid_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
            order["telegram_payment_charge_id"] = charge
            order["stars_amount"] = stars
            return {"order": dict(order), "fresh": True, "extra": False}
        return None

    return _with_queue(mutate)


def queue_board(order_id=None, username="", chat_id=""):
    """Счётчик очереди и место человека. Чужие имена сюда не входят."""
    grams_per_hour = 12.0
    try:
        raw = tariff_state()["rates"]
        grams_per_hour = float(raw.get("grams_per_hour") or 12) or 12.0
    except (TypeError, ValueError, KeyError):
        grams_per_hour = 12.0
    progress = 0.0
    try:
        progress = float(read_public_status().get("progress") or 0)
    except (TypeError, ValueError):
        progress = 0.0
    open_orders = [item for item in list_orders() if item.get("status") in ("new", "printing")]
    open_orders.sort(key=lambda item: (0 if item.get("status") == "printing" else 1, item.get("created") or ""))
    hours = 0.0
    unknown = 0
    for item in open_orders:
        piece = _order_hours(item, grams_per_hour)
        if piece is None:
            unknown += 1
            piece = 0.0
        if item.get("status") == "printing":
            piece *= max(0.0, 1.0 - min(progress, 100.0) / 100.0)
        hours += piece
    position = None
    matched = None
    wanted = str(order_id or "")
    uname = str(username or "").strip().lstrip("@").lower()
    linked = str(chat_id or "").strip()
    for index, item in enumerate(open_orders, 1):
        if wanted and item.get("id") == wanted:
            position = index
            matched = item
            break
        contact = str(item.get("telegram") or "").strip().lstrip("@").lower()
        same_chat = linked and linked == str(item.get("chat_id") or "")
        same_name = uname and contact == uname
        if position is None and (same_chat or same_name):
            position = index
            matched = item
    if matched is None:
        for item in list_orders():
            if wanted and item.get("id") == wanted:
                matched = item
                break
            contact = str(item.get("telegram") or "").strip().lstrip("@").lower()
            same_chat = linked and linked == str(item.get("chat_id") or "")
            same_name = uname and contact == uname
            if same_chat or same_name:
                matched = item
    return {
        "count": len(open_orders),
        "hours": round(hours, 1),
        "unknown": unknown,
        "position": position,
        "ref": order_ref(matched) if matched else "",
        "status_key": status_key(matched) if matched else "",
        "status_label": status_label(matched) if matched else "",
        "paid": bool(matched and matched.get("paid_at")),
    }


def _order_hours(order, grams_per_hour):
    del grams_per_hour
    hours = (order or {}).get("hours")
    try:
        if hours:
            return max(0.0, float(hours))
    except (TypeError, ValueError):
        return None
    return None


def format_queue_wait(board, lang="en"):
    count = int(board.get("count") or 0)
    unknown = int(board.get("unknown") or 0)
    hours = float(board.get("hours") or 0)
    if count <= 0:
        return t(lang, "wait_unknown")
    if unknown or hours <= 0:
        return t(lang, "wait_calculating")
    if hours < 1:
        return t(lang, "wait_min", n=max(1, int(round(hours * 60))))
    return t(lang, "wait_hours", n=("%.1f" % hours))


def place_message(order_id=None, username="", chat_id="", lang="en"):
    board = queue_board(order_id, username, chat_id)
    count = int(board.get("count") or 0)
    status = status_label({"status": board.get("status_key")}, lang) if board.get("status_key") else ""
    if board.get("status_key"):
        status = t(lang, "status_" + board["status_key"]) if board["status_key"] in (
            "accepted",
            "printing",
            "printed",
            "paid",
            "shipped",
            "delivered",
            "cancelled",
        ) else status
    lines = [t(lang, "place_count", n=count), format_queue_wait(board, lang)]
    if board.get("position"):
        lines.insert(0, t(lang, "place_pos", n=int(board["position"])))
    if board.get("ref"):
        lines.insert(0, t(lang, "place_order", ref=board["ref"], status=status))
        if not board.get("paid") and board.get("status_key") != "cancelled":
            lines.append(t(lang, "place_note", ref=board["ref"]))
    return " ".join(lines), board


def pin_showcase_price(order_id, price_eur, title):
    from octoprint_lavka.pricing import stars_for_total

    price = round(float(price_eur), 2)

    def mutate(orders):
        for order in orders:
            if order.get("id") != order_id:
                continue
            ship = round(float(order.get("shipping_eur") or 0), 2)
            total = round(price + ship, 2)
            rate = float(order.get("euro_per_star") or 0)
            order["plastic_eur"] = price
            order["labor_eur"] = 0.0
            order["total_eur"] = total
            order["stars"] = stars_for_total(total, rate)
            order["pricing_mode"] = "showcase"
            order["pricing_label"] = "цена с витрины"
            order["showcase_title"] = str(title or "")[:80]
            return dict(order)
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


def remember_print_time(order_id, hours, source=""):
    try:
        hours = round(float(hours), 4)
    except (TypeError, ValueError):
        return None
    if hours <= 0:
        return None

    def mutate(orders):
        for order in orders:
            if order.get("id") != order_id:
                continue
            order["hours"] = hours
            if source:
                order["slice_name"] = os.path.basename(source)[:120]
            return dict(order)
        return None

    return _with_queue(mutate)


def sync_known_slices():
    folders = []
    for path in ("/octoprint/octoprint/uploads", "/opt/stacks/octoprint/octoprint/uploads"):
        if os.path.isdir(path) and path not in folders:
            folders.append(path)
    updated = 0
    for order in list_orders():
        if order.get("status") not in ("new", "printing"):
            continue
        if order.get("hours"):
            continue
        found = None
        found_hours = None
        for folder in folders:
            try:
                names = os.listdir(folder)
            except OSError:
                continue
            for name in names:
                if not name.lower().endswith((".gcode", ".bgcode")):
                    continue
                if not same_model(name, order.get("original_name")):
                    continue
                _grams, hours = gcode_grams_hours_from_path(os.path.join(folder, name))
                if hours and hours > 0:
                    found = name
                    found_hours = hours
                    break
            if found:
                break
        if not found_hours:
            continue
        remember_print_time(order.get("id"), found_hours, found)
        updated += 1
    return updated


def _octo_filename(order):
    number = order.get("number") or order.get("id") or "x"
    original = os.path.basename(order.get("original_name") or "model.stl")
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", original).strip("._")[:80] or "model.stl"
    return "%s_%s" % (number, safe)


def _read_api_key():
    path = "/opt/stacks/octoprint/octoprint/config.yaml"
    try:
        with open(path, encoding="utf-8") as handle:
            in_api = False
            for line in handle:
                if line.startswith("api:"):
                    in_api = True
                    continue
                if in_api and line.startswith(" ") and line.strip().startswith("key:"):
                    return line.split(":", 1)[1].strip().strip("'\"")
                if in_api and line and not line.startswith(" "):
                    break
    except OSError:
        return ""
    return ""


def _patch_order(order_id, **fields):
    def mutate(orders):
        for order in orders:
            if order.get("id") != order_id:
                continue
            order.update(fields)
            return dict(order)
        return None

    return _with_queue(mutate)


def publish_order_file(order):
    order = order or {}
    stored = os.path.basename(order.get("stored_name") or "")
    src = os.path.join(data_dir(), "uploads", stored) if stored else ""
    if not src or not os.path.isfile(src):
        return ""
    key = _read_api_key()
    if not key:
        return ""
    filename = order.get("octo_name") or _octo_filename(order)
    boundary = "----LavkaFile7f3c"
    with open(src, "rb") as handle:
        content = handle.read()
    body = b""
    for field, value in (("select", "false"), ("print", "false")):
        body += (
            "--%s\r\nContent-Disposition: form-data; name=\"%s\"\r\n\r\n%s\r\n" % (boundary, field, value)
        ).encode()
    body += (
        "--%s\r\nContent-Disposition: form-data; name=\"file\"; filename=\"%s\"\r\n"
        "Content-Type: application/octet-stream\r\n\r\n" % (boundary, filename)
    ).encode()
    body += content + ("\r\n--%s--\r\n" % boundary).encode()
    req = urllib.request.Request(
        "http://127.0.0.1:5000/api/files/local",
        data=body,
        headers={"Content-Type": "multipart/form-data; boundary=" + boundary, "X-Api-Key": key},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            resp.read()
    except urllib.error.HTTPError as exc:
        if exc.code != 409:
            return ""
    except (urllib.error.URLError, TimeoutError, OSError):
        return ""
    patched = _patch_order(order.get("id"), octo_name=filename)
    if patched:
        order["octo_name"] = filename
    return filename


def _ping_octoprint(order):
    key = _read_api_key()
    if not key or not order:
        return
    body = json.dumps({"command": "arrived", "id": order.get("id") or ""}).encode()
    req = urllib.request.Request(
        "http://127.0.0.1:5000/api/plugin/lavka",
        data=body,
        headers={"Content-Type": "application/json", "X-Api-Key": key},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            resp.read()
    except (urllib.error.URLError, TimeoutError, OSError):
        return


def announce_order(order):
    order = order or {}
    if not order.get("id") or order.get("notified"):
        return order
    octo_name = publish_order_file(order) or order.get("octo_name") or ""
    push_event(
        "order_new",
        {
            "order_id": order.get("id"),
            "number": order_ref(order),
            "name": order.get("original_name") or "",
            "stored_name": order.get("stored_name") or "",
            "octo_name": octo_name,
            "plastic": order.get("plastic") or "",
            "color": order.get("color") or "",
            "telegram": order.get("telegram") or "",
            "chat_id": order.get("chat_id") or "",
        },
    )
    fresh = find_order(order.get("id")) or order
    _ping_octoprint(fresh)
    return _patch_order(order.get("id"), notified=True, octo_name=octo_name) or fresh


def announce_pending():
    sent = []
    for order in list_orders():
        if order.get("notified"):
            continue
        if order.get("status") not in ("new", "printing"):
            continue
        sent.append(announce_order(order))
    return sent