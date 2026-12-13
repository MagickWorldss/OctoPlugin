#!/usr/bin/env python3
"""Telegram-бот Лавки. Токен читается из lavka-data/telegram.env и в репозиторий не входит."""

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

from octoprint_lavka.i18n import normalize_lang, t, terr
from octoprint_lavka.pricing import customer_plain
from octoprint_lavka.queue import (
    attach_chat,
    duplicate_order_from_printing,
    find_order,
    find_printing_order,
    mark_order_paid,
    materials_for_public,
    order_owned_by,
    order_ref,
    place_message,
    read_public_status,
    revolut_payment_url,
    stars_checkout_error,
)


def stars_invoice_fields(chat_id, order, amount):
    """Поля sendInvoice для XTR. Сумма — число звёзд, не центы: XTR нет в currencies.json."""
    stars = int(amount)
    if stars < 1:
        raise ValueError("Цена в звёздах ещё не задана")
    oid = str((order or {}).get("id") or "").strip()
    if not oid or len(oid.encode("utf-8")) > 128:
        raise ValueError("Некорректный заказ")
    start = "pay" + "".join(ch for ch in oid if ch.isalnum() or ch in "_-")[:50]
    description = "Номер заказа %s. Оплата звёздами за готовую печать, перед отправкой." % order_ref(order)
    return {
        "chat_id": chat_id,
        "title": "Напечатан",
        "description": description[:255],
        "payload": oid,
        "provider_token": "",
        "currency": "XTR",
        "prices": json.dumps([{"label": "XTR", "amount": stars}], separators=(",", ":")),
        "start_parameter": start,
    }

POLL_TIMEOUT = 20
API_ROOT = "https://api.telegram.org/bot{token}/{method}"
OCTO_BASE = "http://127.0.0.1:5000"
WEBCAM_SNAPSHOT = "http://127.0.0.1:5000/webcam/?action=snapshot"
TOKEN_FILE = os.environ.get(
    "LAVKA_TELEGRAM_TOKEN_FILE", "/opt/stacks/octoprint/lavka-data/telegram.env"
)
SECRETUTKA_ENV = "/opt/stacks/secretutka/.env"
OCTO_CONFIG = "/opt/stacks/octoprint/octoprint/config.yaml"


def _data_dir():
    return os.environ.get("LAVKA_DATA", "/opt/stacks/octoprint/lavka-data")


def _state_path():
    return os.path.join(_data_dir(), "telegram_state.json")


def _users_path():
    return os.path.join(_data_dir(), "telegram_users.json")


def _events_path():
    return os.path.join(_data_dir(), "events.json")


def read_token():
    direct = os.environ.get("LAVKA_TELEGRAM_TOKEN", "").strip() or os.environ.get("LAVKA_BOT_TOKEN", "").strip()
    if direct:
        return direct
    path = TOKEN_FILE if os.path.isfile(TOKEN_FILE) else os.path.join(_data_dir(), "telegram.env")
    try:
        with open(path, encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if line.startswith("LAVKA_TELEGRAM_TOKEN=") or line.startswith("BOT_TOKEN="):
                    return line.split("=", 1)[1].strip()
    except OSError:
        return ""
    return ""


def read_owner_id():
    for path in (os.path.join(_data_dir(), "owner_user_id.txt"), os.path.join(_data_dir(), "admin_id")):
        try:
            value = open(path, encoding="utf-8").read().strip()
        except OSError:
            value = ""
        if value.isdigit():
            return value
    try:
        with open(SECRETUTKA_ENV, encoding="utf-8") as handle:
            for line in handle:
                if line.startswith("OWNER_USER_ID="):
                    value = line.split("=", 1)[1].strip().strip("\"'")
                    if value.isdigit():
                        return value
    except OSError:
        pass
    return ""


def read_octoprint_key():
    try:
        with open(OCTO_CONFIG, encoding="utf-8") as handle:
            in_api = False
            for line in handle:
                if line.startswith("api:"):
                    in_api = True
                    continue
                if in_api and line.startswith(" ") and line.strip().startswith("key:"):
                    return line.split(":", 1)[1].strip().strip("\"'")
                if in_api and line and not line.startswith(" "):
                    break
    except OSError:
        pass
    return ""


def read_public_url():
    try:
        return open(os.path.join(_data_dir(), "public_url.txt"), encoding="utf-8").read().strip()
    except OSError:
        return ""


def _load_json(path, default):
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
        return data
    except (OSError, json.JSONDecodeError, TypeError):
        return default


def _save_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)
    os.chmod(path, 0o600)


def _contact(user):
    username = (user or {}).get("username") or ""
    if username:
        return "@" + username
    return "id" + str((user or {}).get("id") or "")


class LavkaTelegramBot:
    def __init__(self, token):
        self.token = token
        self.owner_id = read_owner_id()
        self.octo_key = read_octoprint_key()
        self.offset = 0
        self.drafts = {}
        state = _load_json(_state_path(), {})
        events = _load_json(_events_path(), [])
        if "last_event_index" in state:
            self.last_event_index = int(state.get("last_event_index") or 0)
        else:
            self.last_event_index = len(events) if isinstance(events, list) else 0
        self.user_langs = _load_json(os.path.join(_data_dir(), "user_langs.json"), {})
        if not isinstance(self.user_langs, dict):
            self.user_langs = {}

    def lang_of(self, user):
        uid = str((user or {}).get("id") or "")
        saved = self.user_langs.get(uid)
        if saved:
            return normalize_lang(saved)
        return normalize_lang((user or {}).get("language_code"))

    def set_lang(self, user, lang):
        uid = str((user or {}).get("id") or "")
        if not uid:
            return
        self.user_langs[uid] = normalize_lang(lang)
        _save_json(os.path.join(_data_dir(), "user_langs.json"), self.user_langs)

    def _safe(self, error):
        return str(error).replace(self.token, "***")

    def api(self, method, payload=None, files=None):
        url = API_ROOT.format(token=self.token, method=method)
        if files:
            boundary = "----LavkaBoundary7f3c"
            body = b""
            for key, value in (payload or {}).items():
                body += (
                    ("--%s\r\n" % boundary).encode()
                    + ('Content-Disposition: form-data; name="%s"\r\n\r\n' % key).encode()
                    + str(value).encode()
                    + b"\r\n"
                )
            for key, (fname, content, ctype) in files.items():
                body += (
                    ("--%s\r\n" % boundary).encode()
                    + ('Content-Disposition: form-data; name="%s"; filename="%s"\r\n' % (key, fname)).encode()
                    + ("Content-Type: %s\r\n\r\n" % ctype).encode()
                    + content
                    + b"\r\n"
                )
            body += ("--%s--\r\n" % boundary).encode()
            req = urllib.request.Request(
                url, data=body, headers={"Content-Type": "multipart/form-data; boundary=" + boundary}
            )
        else:
            data = urllib.parse.urlencode(payload or {}).encode("utf-8")
            req = urllib.request.Request(url, data=data)
        with urllib.request.urlopen(req, timeout=90) as resp:
            parsed = json.loads(resp.read().decode("utf-8"))
        if not parsed.get("ok"):
            raise RuntimeError(parsed.get("description") or "telegram error")
        return parsed.get("result")

    def remember_user(self, user):
        if not user or not user.get("id"):
            return
        users = _load_json(_users_path(), {})
        uid = str(user.get("id"))
        row = users.get(uid) or {}
        row.update(
            {
                "id": user.get("id"),
                "username": user.get("username") or row.get("username") or "",
                "first_name": user.get("first_name") or "",
                "last_seen": int(time.time()),
                "started": True,
            }
        )
        users[uid] = row
        _save_json(_users_path(), users)
        if user.get("username"):
            attach_chat(user.get("username"), user.get("id"))

    def chat_id_for_telegram(self, handle):
        handle = (handle or "").strip().lstrip("@").lower()
        if not handle:
            return None
        users = _load_json(_users_path(), {})
        for row in users.values():
            if (row.get("username") or "").lower() == handle:
                return row.get("id")
        return None

    def send_text(self, chat_id, text, reply_markup=None):
        payload = {"chat_id": chat_id, "text": text[:4000]}
        if reply_markup:
            payload["reply_markup"] = json.dumps(reply_markup, ensure_ascii=False)
        return self.api("sendMessage", payload)

    def send_photo_bytes(self, chat_id, caption, data):
        self.api(
            "sendPhoto",
            {"chat_id": chat_id, "caption": caption[:1000]},
            files={"photo": ("snap.jpg", data, "image/jpeg")},
        )

    def snapshot(self):
        with urllib.request.urlopen(WEBCAM_SNAPSHOT, timeout=15) as resp:
            return resp.read()

    def keyboard(self, user_id, lang="en"):
        rows = [
            [
                {"text": t(lang, "btn_status"), "callback_data": "status"},
                {"text": t(lang, "btn_photo"), "callback_data": "shot"},
            ],
            [{"text": t(lang, "btn_want"), "callback_data": "want"}],
        ]
        url = read_public_url()
        if url.startswith("https://"):
            rows.insert(1, [{"text": "Live", "url": url}])
            rows.insert(2, [{"text": t(lang, "btn_printed"), "url": url.split("#", 1)[0] + "#printed"}])
        if str(user_id) == str(self.owner_id):
            rows.append(
                [
                    {"text": "Пауза", "callback_data": "pause"},
                    {"text": "Продолжить", "callback_data": "resume"},
                    {"text": "Отмена", "callback_data": "cancel"},
                ]
            )
        return {"inline_keyboard": rows}

    def welcome(self, chat_id, user):
        lang = self.lang_of(user)
        text, _board = place_message(
            username=(user or {}).get("username") or "",
            chat_id=(user or {}).get("id") or "",
            lang=lang,
        )
        self.send_text(
            chat_id,
            t(lang, "welcome", place=text),
            reply_markup=self.keyboard((user or {}).get("id"), lang),
        )

    def status_text(self, user=None):
        user = user or {}
        lang = self.lang_of(user)
        status = read_public_status()
        text, _board = place_message(username=user.get("username") or "", chat_id=user.get("id") or "", lang=lang)
        label = t(lang, "printer_" + str(status.get("state") or "").lower())
        if label.startswith("printer_"):
            label = status.get("state_label") or "—"
        return "%s\n%s" % (label, text)

    def send_snapshot(self, chat_id):
        lang = normalize_lang(self.user_langs.get(str(chat_id)))
        try:
            data = self.snapshot()
        except (urllib.error.URLError, TimeoutError, OSError):
            self.send_text(chat_id, {"en": "Camera is unavailable.", "lt": "Kamera nepasiekiama.", "ru": "Камера сейчас недоступна."}[lang])
            return
        self.send_photo_bytes(chat_id, {"en": "Table", "lt": "Stalas", "ru": "Стол"}[lang], data)

    def octo_post(self, path, payload):
        if not self.octo_key:
            return False
        req = urllib.request.Request(
            OCTO_BASE + path,
            data=json.dumps(payload).encode("utf-8"),
            headers={"X-Api-Key": self.octo_key, "Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                resp.read()
                return 200 <= getattr(resp, "status", 200) < 300
        except urllib.error.HTTPError as exc:
            return exc.code in (200, 204)
        except (urllib.error.URLError, TimeoutError, OSError):
            return False

    def octo_job_command(self, chat_id, command):
        bodies = {
            "pause": {"command": "pause", "action": "pause"},
            "resume": {"command": "pause", "action": "resume"},
            "cancel": {"command": "cancel"},
        }
        if command not in bodies:
            return
        if not self.octo_key:
            self.send_text(chat_id, "Ключ OctoPrint не прочитался, команда не ушла.")
            return
        if self.octo_post("/api/job", bodies[command]):
            self.send_text(chat_id, "Команда принята.")
            return
        self.send_text(chat_id, "Принтер не принял команду. Сейчас, возможно, нечего ставить на паузу.")

    def choices(self, chat_id, title, prefix, options, labels=None):
        rows = []
        row = []
        shown = labels or options
        for index, name in enumerate(shown):
            row.append({"text": str(name)[:40], "callback_data": "%s:%s" % (prefix, index)})
            if len(row) == 2:
                rows.append(row)
                row = []
        if row:
            rows.append(row)
        self.send_text(chat_id, title, {"inline_keyboard": rows})

    def begin_want(self, chat_id, user):
        status = read_public_status()
        order = find_printing_order()
        if not status.get("printing") and not status.get("can_copy"):
            self.send_text(chat_id, "Сейчас на столе не из чего повторить заказ. Свой STL можно оставить на сайте.")
            return
        if not order or not order.get("stored_name"):
            self.send_text(chat_id, "Эта печать начата не из очереди, файл повторить нельзя.")
            return
        mats = materials_for_public()
        spools = mats.get("spools") or []
        names = [spool["name"] for spool in spools] or (mats.get("plastics") or [])
        labels = ["%s — %s €/г" % (spool["name"], spool["euro_per_gram"]) for spool in spools] or names
        self.drafts[chat_id] = {"user": user, "options": names}
        self.choices(chat_id, "Какая катушка?", "wp", names, labels)

    def finish_want(self, chat_id, address=""):
        draft = self.drafts.get(chat_id) or {}
        user = draft.get("user") or {}
        try:
            order = duplicate_order_from_printing(
                _contact(user),
                "Хочу себе такое",
                draft.get("plastic", ""),
                draft.get("color", ""),
                draft.get("shipping", "pickup"),
                address,
                user.get("id") or "",
            )
        except ValueError as exc:
            self.send_text(chat_id, str(exc))
            return
        self.drafts.pop(chat_id, None)
        text = "Такая же модель в очереди. Напишу, когда начнём печатать именно её, и когда будет готова."
        plain = customer_plain(order)
        if plain:
            text = text + "\n\n" + plain
        self.send_text(
            chat_id,
            text,
            reply_markup=self.keyboard(user.get("id"), self.lang_of(user)),
        )

    def handle_want_choice(self, chat_id, user, data):
        draft = self.drafts.get(chat_id)
        if not draft or ":" not in data:
            self.begin_want(chat_id, user)
            return
        prefix, raw_index = data.split(":", 1)
        if not raw_index.isdigit():
            return
        index = int(raw_index)
        options = draft.get("options") or []
        if index >= len(options):
            return
        if prefix == "wp":
            draft["plastic"] = options[index]
            colors = materials_for_public().get("colors") or []
            draft["options"] = colors
            self.choices(chat_id, "Какой цвет?", "wc", colors)
            return
        if prefix == "wc":
            draft["color"] = options[index]
            ships = materials_for_public().get("shipping") or []
            draft["ships"] = ships
            draft["options"] = ships
            labels = []
            for row in ships:
                price = row.get("price_eur") or 0
                price_s = "0 €" if price <= 0 else ("%s €" % price)
                labels.append("%s — %s" % (row.get("label"), price_s))
            draft["labels"] = labels
            self.choices(chat_id, "Куда отправить? Тариф запишется в этот заказ.", "ws", labels)
            return
        if prefix == "ws":
            ships = draft.get("ships") or []
            if index >= len(ships):
                return
            chosen = ships[index]
            draft["shipping"] = chosen.get("id") or "pickup"
            if float(chosen.get("price_eur") or 0) > 0:
                draft["step"] = "address"
                self.send_text(chat_id, "Напишите город и номер постамата или адрес.")
                return
            self.finish_want(chat_id, "")

    def handle_update(self, update):
        if "pre_checkout_query" in update:
            self.handle_pre_checkout(update["pre_checkout_query"])
            return
        if "callback_query" in update:
            self.handle_callback(update["callback_query"])
            return
        message = update.get("message") or {}
        if message.get("successful_payment"):
            self.handle_successful_payment(message)
            return
        user = message.get("from") or {}
        chat = message.get("chat") or {}
        chat_id = chat.get("id")
        text = (message.get("text") or "").strip()
        if not chat_id:
            return
        if text.startswith("/start"):
            self.remember_user(user)
            self.drafts.pop(chat_id, None)
            self.welcome(chat_id, user)
            payload = text.split(maxsplit=1)[1].strip() if len(text.split(maxsplit=1)) > 1 else ""
            if payload.startswith("pay"):
                self.offer_stars_invoice(chat_id, user, payload[3:])
            return
        if text.startswith("/lang"):
            parts = text.split(maxsplit=1)
            choice = parts[1].strip() if len(parts) > 1 else ""
            if normalize_lang(choice) and choice.lower()[:2] in ("en", "lt", "ru"):
                self.set_lang(user, choice)
            lang = self.lang_of(user)
            self.send_text(chat_id, "EN / LT / RU — /lang en", reply_markup=self.keyboard(user.get("id"), lang))
            return
        if text.startswith("/paysupport"):
            self.remember_user(user)
            self.drafts[chat_id] = {"step": "paysupport", "user": user}
            self.send_text(chat_id, t(self.lang_of(user), "paysupport"))
            return
        if text.startswith("/terms"):
            self.send_text(chat_id, t(self.lang_of(user), "terms"))
            return
        if text.startswith("/status"):
            self.send_text(chat_id, self.status_text(user), reply_markup=self.keyboard(user.get("id"), self.lang_of(user)))
            return
        if text.startswith("/photo"):
            self.send_snapshot(chat_id)
            return
        if str(user.get("id")) == str(self.owner_id) and text in ("/pause", "/resume", "/cancel"):
            self.octo_job_command(chat_id, text.lstrip("/"))
            return
        draft = self.drafts.get(chat_id)
        if draft and draft.get("step") == "address" and text and not text.startswith("/"):
            self.finish_want(chat_id, text)
            return
        if draft and draft.get("step") == "paysupport" and text and not text.startswith("/"):
            self.forward_paysupport(chat_id, user, text)
            return
        self.send_text(chat_id, "Кнопки ниже. Если их не видно — нажмите /start.", reply_markup=self.keyboard(user.get("id"), self.lang_of(user)))

    def handle_callback(self, query):
        user = query.get("from") or {}
        data = (query.get("data") or "").strip()
        chat_id = (query.get("message") or {}).get("chat", {}).get("id")
        self.api("answerCallbackQuery", {"callback_query_id": query.get("id")})
        if not chat_id:
            return
        self.remember_user(user)
        if data in ("pause", "resume", "cancel"):
            if str(user.get("id")) != str(self.owner_id):
                self.send_text(chat_id, "Пауза и отмена только у мастерской.")
                return
            self.octo_job_command(chat_id, data)
            return
        if data == "status":
            self.send_text(chat_id, self.status_text(user), reply_markup=self.keyboard(user.get("id"), self.lang_of(user)))
            return
        if data == "shot":
            self.send_snapshot(chat_id)
            return
        if data == "want":
            self.begin_want(chat_id, user)
            return
        if data.startswith("pay:"):
            self.offer_stars_invoice(chat_id, user, data.split(":", 1)[1])
            return
        if data.split(":", 1)[0] in ("wp", "wc", "ws"):
            self.handle_want_choice(chat_id, user, data)

    def find_timelapse(self, print_name):
        stem = os.path.splitext(os.path.basename(print_name or ""))[0].lower()
        newest = None
        roots = [
            os.path.join(_data_dir(), "..", "timelapse"),
            "/opt/stacks/octoprint/timelapse",
            "/opt/stacks/octoprint/data/timelapse",
            "/opt/stacks/octoprint/octoprint/timelapse",
        ]
        now = time.time()
        for root in roots:
            if not os.path.isdir(root):
                continue
            for dirpath, _, files in os.walk(root):
                for name in files:
                    if not name.lower().endswith((".mp4", ".mpg", ".mpeg")):
                        continue
                    if stem and stem not in name.lower():
                        continue
                    path = os.path.join(dirpath, name)
                    try:
                        stamp = os.path.getmtime(path)
                    except OSError:
                        continue
                    if now - stamp > 6 * 3600:
                        continue
                    if newest is None or stamp > newest[0]:
                        newest = (stamp, path)
        return newest[1] if newest else ""

    def send_timelapse(self, chat_id, print_name):
        path = self.find_timelapse(print_name)
        if not path:
            self.send_text(chat_id, "Таймлапс ещё не готов.")
            return
        try:
            size = os.path.getsize(path)
        except OSError:
            return
        if size > 45 * 1024 * 1024:
            self.send_text(chat_id, "Таймлапс слишком большой для Telegram, он остался на сервере.")
            return
        with open(path, "rb") as handle:
            data = handle.read()
        self.api(
            "sendVideo",
            {"chat_id": chat_id, "caption": "Таймлапс"},
            files={"video": (os.path.basename(path), data, "video/mp4")},
        )

    def customer_chat(self, payload):
        chat_id = str(payload.get("chat_id") or "")
        if chat_id.isdigit():
            return int(chat_id)
        found = self.chat_id_for_telegram(payload.get("telegram"))
        return int(found) if str(found or "").isdigit() or isinstance(found, int) else None

    def send_document(self, chat_id, path, filename, caption):
        with open(path, "rb") as handle:
            data = handle.read()
        self.api(
            "sendDocument",
            {"chat_id": chat_id, "caption": caption[:1000]},
            files={"document": (filename or "model.stl", data, "application/octet-stream")},
        )

    def owner_lang(self):
        try:
            saved = open(os.path.join(_data_dir(), "language.txt"), encoding="utf-8").read().strip()
        except OSError:
            saved = ""
        if saved:
            return normalize_lang(saved)
        return normalize_lang(self.user_langs.get(str(self.owner_id)))

    def dispatch_event(self, event):
        etype = event.get("type")
        payload = event.get("payload") or {}
        if etype == "order_new":
            if not self.owner_id:
                return
            lang = self.owner_lang()
            text = t(
                lang,
                "order_new",
                ref=payload.get("number") or payload.get("order_id") or "—",
                name=payload.get("name") or "—",
                plastic=payload.get("plastic") or "—",
                color=payload.get("color") or "—",
                octo=payload.get("octo_name") or payload.get("name") or "—",
            )
            try:
                self.send_text(int(self.owner_id), text, reply_markup=self.keyboard(self.owner_id, lang))
            except (ValueError, RuntimeError, urllib.error.URLError, TimeoutError, OSError):
                pass
            stored = os.path.basename(payload.get("stored_name") or "")
            path = os.path.join(_data_dir(), "uploads", stored) if stored else ""
            if path and os.path.isfile(path):
                try:
                    self.send_document(int(self.owner_id), path, payload.get("name") or stored, payload.get("name") or "")
                except (ValueError, RuntimeError, urllib.error.URLError, TimeoutError, OSError):
                    pass
            return
        labels = {
            "print_started": "отправлен в печать",
            "print_paused": "пауза",
            "print_resumed": "печать снова идёт",
            "print_failed": "ошибка печати, снова принят",
            "print_cancelled": "печать отменена, снова принят",
            "print_done": "напечатан",
            "order_paid": "оплачено",
            "order_shipped": "отправлено",
            "order_delivered": "доставлено",
        }
        if etype not in labels:
            return
        ref = payload.get("number") or payload.get("order_id") or ""
        admin_text = "Заказ %s: %s" % (ref, labels[etype]) if ref else labels[etype]
        who = payload.get("telegram") or ""
        if who:
            admin_text += "\nTelegram: %s" % who
        chat = self.customer_chat(payload)
        if etype == "print_done" and payload.get("order_id") and not chat:
            admin_text += "\nСчёт не отправлен: клиент не нажимал /start."
        if self.owner_id:
            try:
                self.send_text(int(self.owner_id), admin_text, reply_markup=self.keyboard(self.owner_id))
            except (ValueError, RuntimeError, urllib.error.URLError, TimeoutError, OSError):
                pass
        if not chat:
            return
        try:
            if etype == "print_done":
                self.notify_print_done(chat, payload)
                return
            if str(chat) == str(self.owner_id):
                return
            ref = payload.get("number") or ""
            lang = normalize_lang(self.user_langs.get(str(chat)))
            if etype == "print_started":
                self.send_text(chat, t(lang, "started_msg", ref=ref or "—"))
                self.send_snapshot(chat)
            elif etype == "print_failed":
                self.send_text(chat, t(lang, "failed_msg", ref=ref or "—"))
            elif etype == "print_cancelled":
                self.send_text(chat, t(lang, "cancelled_msg", ref=ref or "—"))
            elif etype == "order_paid":
                self.send_text(chat, t(lang, "paid_msg", ref=ref or "—"))
            elif etype == "order_shipped":
                self.send_text(chat, t(lang, "shipped_msg", ref=ref or "—"))
            elif etype == "order_delivered":
                self.send_text(chat, t(lang, "delivered_msg", ref=ref or "—"))
        except (RuntimeError, urllib.error.URLError, TimeoutError, OSError):
            pass

    def notify_print_done(self, chat, payload):
        order_id = str(payload.get("order_id") or "")
        order = find_order(order_id) if order_id else None
        try:
            stars = int((order or {}).get("stars") or 0)
        except (TypeError, ValueError):
            stars = 0
        total = (order or {}).get("total_eur")
        money = ("%.2f €" % float(total)) if total not in (None, "") else ""
        pay_url = ""
        try:
            pay_url = open(os.path.join(_data_dir(), "pay_url.txt"), encoding="utf-8").read().strip()
        except OSError:
            pay_url = ""
        if not pay_url.startswith("https://"):
            pay_url = ""
        ref = order_ref(order) if order else (order_id or "")
        lang = normalize_lang(self.user_langs.get(str(chat)))
        text = t(lang, "printed_head", ref=ref or "—")
        link = revolut_payment_url(pay_url, total, ref) if pay_url and money and ref else ""
        if link:
            text += "\n" + t(lang, "pay_transfer", money=money, ref=ref, link=link)
        elif pay_url and money and ref:
            text += "\n" + t(lang, "pay_transfer", money=money, ref=ref, link=pay_url)
        if stars >= 1:
            text += "\n" + t(lang, "pay_stars")
        plain = customer_plain(order, lang)
        if plain:
            text = text + "\n\n" + plain
        rows = []
        if link:
            rows.append([{"text": "Перевести %s" % money, "url": link}])
        if order_id and stars >= 1:
            rows.append([{"text": "Оплатить звёздами", "callback_data": "pay:" + order_id}])
        markup = {"inline_keyboard": rows} if rows else None
        self.send_text(chat, text, reply_markup=markup)
        self.send_snapshot(chat)
        self.send_timelapse(chat, payload.get("name") or "")

    def forward_paysupport(self, chat_id, user, text):
        self.drafts.pop(chat_id, None)
        note = " ".join(text.split())[:1000]
        if self.owner_id and str(chat_id) != str(self.owner_id):
            try:
                self.send_text(int(self.owner_id), "Вопрос по оплате от %s:\n%s" % (_contact(user), note))
            except (ValueError, RuntimeError, urllib.error.URLError, TimeoutError, OSError):
                self.send_text(chat_id, "Не смогла передать сообщение. Напишите ещё раз через /paysupport.")
                return
        self.send_text(chat_id, "Передала мастерской. Ответ придёт в этот чат.")

    def offer_stars_invoice(self, chat_id, user, order_id):
        order = find_order(order_id)
        try:
            stars = int((order or {}).get("stars") or 0)
        except (TypeError, ValueError):
            stars = 0
        error = stars_checkout_error(
            order,
            (user or {}).get("id"),
            (user or {}).get("username"),
            "XTR",
            stars,
            stars,
        )
        if error:
            self.send_text(chat_id, terr(self.lang_of(user), error))
            if (
                stars < 1
                and order
                and order_owned_by(order, (user or {}).get("id"), (user or {}).get("username"))
                and self.owner_id
                and str(chat_id) != str(self.owner_id)
            ):
                try:
                    self.send_text(
                        int(self.owner_id),
                        "Не выставила счёт: курс звезды не задан или у заказа ноль звёзд.",
                    )
                except (ValueError, RuntimeError, urllib.error.URLError, TimeoutError, OSError):
                    pass
            return
        try:
            fields = stars_invoice_fields(chat_id, order, stars)
        except ValueError as exc:
            self.send_text(chat_id, str(exc))
            return
        self.api("sendInvoice", fields)

    def handle_pre_checkout(self, query):
        user = query.get("from") or {}
        order = find_order(query.get("invoice_payload"))
        try:
            stars = int((order or {}).get("stars") or 0)
        except (TypeError, ValueError):
            stars = 0
        error = stars_checkout_error(
            order,
            user.get("id"),
            user.get("username"),
            query.get("currency"),
            query.get("total_amount"),
            stars,
        )
        payload = {"pre_checkout_query_id": query.get("id"), "ok": "false" if error else "true"}
        if error:
            payload["error_message"] = terr(self.lang_of(user), error)[:200]
        self.api("answerPreCheckoutQuery", payload)

    def handle_successful_payment(self, message):
        payment = message.get("successful_payment") or {}
        if payment.get("currency") != "XTR":
            return
        user = message.get("from") or {}
        chat = message.get("chat") or {}
        chat_id = chat.get("id")
        order_id = str(payment.get("invoice_payload") or "")
        order = find_order(order_id)
        if not order or not order_owned_by(order, user.get("id"), user.get("username")):
            if self.owner_id:
                try:
                    self.send_text(
                        int(self.owner_id),
                        "Пришла оплата звёздами, но она не совпала с заказом %s (%s)."
                        % (order_id[:32], _contact(user)),
                    )
                except (ValueError, RuntimeError, urllib.error.URLError, TimeoutError, OSError):
                    pass
            return
        result = mark_order_paid(order_id, payment.get("telegram_payment_charge_id"), payment.get("total_amount"))
        if not result:
            if self.owner_id:
                try:
                    self.send_text(
                        int(self.owner_id),
                        "Оплата заказа %s не записана: нет идентификатора платежа." % order_id[:32],
                    )
                except (ValueError, RuntimeError, urllib.error.URLError, TimeoutError, OSError):
                    pass
            return
        paid = result.get("order") or order
        handle = paid.get("telegram") or _contact(user)
        stars = paid.get("stars_amount") or payment.get("total_amount")
        if result.get("fresh") and chat_id:
            self.send_text(chat_id, "Оплата звёздами прошла. Дальше — отправка.")
        if not self.owner_id:
            return
        if result.get("extra"):
            note = "По заказу %s пришла повторная оплата от %s. Первая уже записана." % (order_id, handle)
        elif result.get("fresh"):
            note = "Заказ %s оплачен звёздами (%s).\n%s\nДальше отправка." % (order_id, stars, handle)
        else:
            return
        if str(chat_id) == str(self.owner_id) and result.get("fresh"):
            return
        try:
            self.send_text(int(self.owner_id), note)
        except (ValueError, RuntimeError, urllib.error.URLError, TimeoutError, OSError):
            pass

    def poll_events(self):
        events = _load_json(_events_path(), [])
        if not isinstance(events, list):
            return
        if self.last_event_index > len(events):
            self.last_event_index = 0
        for row in events[self.last_event_index :]:
            self.dispatch_event(row)
        self.last_event_index = len(events)
        _save_json(_state_path(), {"last_event_index": self.last_event_index})

    def open_mini_app(self):
        url = read_public_url().split("#", 1)[0]
        if not url.startswith("https://"):
            return
        try:
            self.api(
                "setChatMenuButton",
                {
                    "menu_button": json.dumps(
                        {"type": "web_app", "text": "Лавка", "web_app": {"url": url}},
                        ensure_ascii=False,
                    )
                },
            )
        except Exception as exc:
            print("menu:", self._safe(exc), flush=True)

    def run(self):
        self.open_mini_app()
        while True:
            try:
                result = self.api(
                    "getUpdates",
                    {
                        "timeout": POLL_TIMEOUT,
                        "offset": self.offset,
                        "allowed_updates": json.dumps(
                            ["message", "callback_query", "pre_checkout_query"]
                        ),
                    },
                )
            except Exception as exc:
                print("telegram:", self._safe(exc), flush=True)
                time.sleep(3)
                continue
            for update in result or []:
                self.offset = max(self.offset, int(update.get("update_id", 0)) + 1)
                try:
                    self.handle_update(update)
                except Exception as exc:
                    print("update:", self._safe(exc), flush=True)
            try:
                self.poll_events()
            except Exception as exc:
                print("events:", self._safe(exc), flush=True)


def main():
    token = read_token()
    if not token:
        print("нет токена, бот не запущен", flush=True)
        return
    print("бот слушает обновления", flush=True)
    LavkaTelegramBot(token).run()


if __name__ == "__main__":
    main()
