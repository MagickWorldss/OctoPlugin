"""Витрина уже напечатанного. Цена вещи фиксируется в новом заказе вместе с доставкой."""

import json
import os
import uuid

from octoprint_lavka.queue import (
    add_order,
    data_dir,
    pin_showcase_price,
)


def _path():
    return os.path.join(data_dir(), "showcase.json")


def _media_dir():
    path = os.path.join(data_dir(), "showcase")
    os.makedirs(path, exist_ok=True)
    return path


def _load():
    try:
        with open(_path(), encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, list) else []
    except (OSError, json.JSONDecodeError):
        return []


def _save(items):
    path = _path()
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(items, handle, ensure_ascii=False, indent=2)
    os.chmod(path, 0o644)


def _own(path):
    try:
        os.chmod(path, 0o644)
    except OSError:
        pass
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        try:
            os.chown(path, 1000, 1000)
        except OSError:
            pass


def public_items():
    rows = []
    for item in _load():
        if not item.get("photo"):
            continue
        rows.append(
            {
                "id": item.get("id"),
                "title": item.get("title") or "Model",
                "price_eur": item.get("price_eur") or 0,
                "note": item.get("note") or "",
                "has_model": bool(item.get("model")),
            }
        )
    return rows


def get_item(item_id):
    wanted = str(item_id or "")
    for item in _load():
        if item.get("id") == wanted:
            return item
    return None


def media_file(item_id):
    item = get_item(item_id)
    if not item or not item.get("photo"):
        return ""
    path = os.path.join(_media_dir(), os.path.basename(item["photo"]))
    return path if os.path.isfile(path) else ""


def add_item(title, price_eur, note, photo, photo_name, model=b"", model_name=""):
    title = " ".join(str(title or "").split())[:80]
    if len(title) < 2:
        raise ValueError("Напишите название")
    try:
        price = round(float(str(price_eur).replace(",", ".")), 2)
    except (TypeError, ValueError):
        raise ValueError("Напишите цену в евро")
    if price < 0:
        raise ValueError("Цена не может быть меньше нуля")
    if not photo or len(photo) > 8 * 1024 * 1024:
        raise ValueError("Нужно фото до 8 МБ")
    ext = os.path.splitext(photo_name or "")[1].lower()
    if ext not in (".jpg", ".jpeg", ".png", ".webp"):
        ext = ".jpg"
    item_id = uuid.uuid4().hex[:8]
    photo_file = item_id + ext
    photo_path = os.path.join(_media_dir(), photo_file)
    with open(photo_path, "wb") as handle:
        handle.write(photo)
    _own(photo_path)
    model_file = ""
    if model:
        model_ext = os.path.splitext(model_name or "")[1].lower()
        if model_ext not in (".stl", ".3mf"):
            raise ValueError("Модель нужна в STL или 3MF")
        if len(model) > 50 * 1024 * 1024:
            raise ValueError("Файл больше 50 МБ")
        model_file = item_id + model_ext
        model_path = os.path.join(_media_dir(), model_file)
        with open(model_path, "wb") as handle:
            handle.write(model)
        _own(model_path)
    item = {
        "id": item_id,
        "title": title,
        "price_eur": price,
        "note": " ".join(str(note or "").split())[:280],
        "photo": photo_file,
        "model": model_file,
        "model_name": os.path.basename(model_name or "")[:120],
    }
    items = _load()
    items.insert(0, item)
    _save(items[:80])
    return item


def order_item(item_id, telegram, note, plastic, color, shipping, address="", chat_id=""):
    item = get_item(item_id)
    if not item:
        raise ValueError("Этой вещи уже нет на витрине")
    payload = b""
    filename = (item.get("title") or "model") + ".stl"
    if item.get("model"):
        path = os.path.join(_media_dir(), os.path.basename(item["model"]))
        if not os.path.isfile(path):
            raise ValueError("Файл модели не найден")
        with open(path, "rb") as handle:
            payload = handle.read()
        filename = item.get("model_name") or os.path.basename(path)
    text = " ".join(str(note or "").split())
    if not text:
        text = "Хочу такой же: %s" % item.get("title")
    order = add_order(
        filename,
        telegram,
        text,
        payload,
        plastic,
        color,
        shipping,
        address=address,
        chat_id=chat_id,
        allow_empty=not payload,
    )
    pinned = pin_showcase_price(order.get("id"), item.get("price_eur") or 0, item.get("title"))
    return pinned or order


def delete_item(item_id):
    wanted = str(item_id or "")
    items = _load()
    kept = []
    removed = None
    for item in items:
        if item.get("id") == wanted and removed is None:
            removed = item
            continue
        kept.append(item)
    if not removed:
        return False
    for key in ("photo", "model"):
        name = removed.get(key)
        if not name:
            continue
        path = os.path.join(_media_dir(), os.path.basename(name))
        try:
            os.remove(path)
        except OSError:
            pass
    _save(kept)
    return True
