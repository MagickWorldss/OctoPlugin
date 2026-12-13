#!/usr/bin/env python3
"""Telegram-бот Лавки: админ и заказчики. Без токена завершается с кодом 0."""

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

POLL_TIMEOUT = 50
API_ROOT = "https://api.telegram.org/bot{token}/{method}"
OCTO_BASE = "http://127.0.0.1:5000"
WEBCAM_SNAPSHOT = "http://127.0.0.1:5000/webcam/?action=snapshot"

STATE_PATH = os.path.join(
    os.environ.get("LAVKA_DATA", "/opt/stacks/octoprint/lavka-data"), "telegram_state.json"
)
USERS_PATH = os.path.join(
    os.environ.get("LAVKA_DATA", "/opt/stacks/octoprint/lavka-data"), "telegram_users.json"
)
EVENTS_PATH = os.path.join(
    os.environ.get("LAVKA_DATA", "/opt/stacks/octoprint/lavka-data"), "events.json"
)
TOKEN_FILE = os.environ.get(
    "LAVKA_TELEGRAM_TOKEN_FILE", "/opt/stacks/octoprint/lavka-data/telegram.env"
)
SECRETUTKA_ENV = "/opt/stacks/secretutka/.env"
OCTO_CONFIG = "/opt/stacks/octoprint/octoprint/config.yaml"


def _data_dir():
    return os.environ.get("LAVKA_DATA", "/opt/stacks/octoprint/lavka-data")


def read_token():
    direct = os.environ.get("LAVKA_TELEGRAM_TOKEN", "").strip()
    if direct:
        return direct
    path = TOKEN_FILE
    if not os.path.isfile(path):
        alt = os.path.join(_data_dir(), "telegram.env")
        if os.path.isfile(alt):
            path = alt
        else:
            return ""
    try:
        with open(path, encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if line.startswith("LAVKA_TELEGRAM_TOKEN="):
                    return line.split("=", 1)[1].strip()
                if line and not line.startswith("#") and "=" not in line:
                    return line
    except OSError:
        pass
    return ""


def read_owner_id():
    owner_file = os.path.join(_data_dir(), "owner_user_id.txt")
    try:
        with open(owner_file, encoding="utf-8") as handle:
            value = handle.read().strip()
            if value:
                return value
    except OSError:
        pass
    try:
        with open(SECRETUTKA_ENV, encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if line.startswith("OWNER_USER_ID="):
                    return line.split("=", 1)[1].strip()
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
                if in_api and line.startswith(" ") and "key:" in line:
                    return line.split(":", 1)[1].strip()
                if in_api and line and not line.startswith(" "):
                    break
    except OSError:
        pass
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
    os.chmod(path, 0o600 if "token" not in path else 0o600)


class LavkaTelegramBot:
    def __init__(self, token):
        self.token = token
        self.owner_id = read_owner_id()
        self.octo_key = read_octoprint_key()
        self.offset = 0
        state = _load_json(STATE_PATH, {})
        if "last_event_index" in state:
            self.last_event_index = int(state.get("last_event_index", 0))
        else:
            events = _load_json(EVENTS_PATH, [])
            self.last_event_index = len(events) if isinstance(events, list) else 0

    def api(self, method, payload=None, files=None):
        url = API_ROOT.format(token=self.token, method=method)
        if files:
            boundary = "----LavkaBoundary"
            body = b""
            for key, value in (payload or {}).items():
                if value is None:
                    continue
                body += (
                    ("--%s\r\n" % boundary).encode()
                    + ('Content-Disposition: form-data; name="%s"\r\n\r\n' % key).encode()
                    + str(value).encode()
                    + b"\r\n"
                )
            for key, (fname, content, ctype) in files.items():
                body += (
                    ("--%s\r\n" % boundary).encode()
                    + (
                        'Content-Disposition: form-data; name="%s"; filename="%s"\r\n' % (key, fname)
                    ).encode()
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
        with urllib.request.urlopen(req, timeout=120) as resp:
            raw = resp.read().decode("utf-8")
        parsed = json.loads(raw)
        if not parsed.get("ok"):
            raise RuntimeError(parsed.get("description") or "telegram error")
        return parsed.get("result")

    def octo(self, path, command=None):
        if not self.octo_key:
            return None
        url = OCTO_BASE + path
        headers = {"X-Api-Key": self.octo_key}
        if command:
            data = json.dumps({"command": command}).encode("utf-8")
            req = urllib.request.Request(
                url, data=data, headers={**headers, "Content-Type": "application/json"}
            )
        else:
            req = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError):
            return None

    def remember_user(self, user):
        if not user:
            return
        users = _load_json(USERS_PATH, {})
        uid = str(user.get("id"))
        row = users.get(uid) or {}
        row.update(
            {
                "id": user.get("id"),
                "username": user.get("username") or row.get("username"),
                "first_name": user.get("first_name") or "",
                "last_seen": int(time.time()),
                "started": True,
            }
        )
        users[uid] = row
        _save_json(USERS_PATH, users)

    def chat_id_for_telegram(self, handle):
        handle = (handle or "").strip().lstrip("@").lower()
        if not handle:
            return None
        users = _load_json(USERS_PATH, {})
        for row in users.values():
            un = (row.get("username") or "").lower()
            if un and un == handle:
                return row.get("id")
        return None

    def send_text(self, chat_id, text, reply_markup=None):
        payload = {"chat_id": chat_id, "text": text}
        if reply_markup:
            payload["reply_markup"] = json.dumps(reply_markup)
        return self.api("sendMessage", payload)

    def send_photo_url(self, chat_id, caption):
        try:
            with urllib.request.urlopen(WEBCAM_SNAPSHOT, timeout=15) as resp:
                data = resp.read()
        except (urllib.error.URLError, TimeoutError):
            self.send_text(chat_id, caption + "\n(снимок сейчас недоступен)")
            return
        self.api(
            "sendPhoto",
            {"chat_id": chat_id, "caption": caption[:1024]},
            files={"photo": ("snap.jpg", data, "image/jpeg")},
        )

    def admin_keyboard(self):
        return {
            "inline_keyboard": [
                [
                    {"text": "Пауза", "callback_data": "pause"},
                    {"text": "Продолжить", "callback_data": "resume"},
                    {"text": "Отмена", "callback_data": "cancel"},
                ]
            ]
        }

    def handle_update(self, update):
        if "callback_query" in update:
            self.handle_callback(update["callback_query"])
            return
        message = update.get("message") or update.get("edited_message")
        if not message:
            return
        user = message.get("from") or {}
        chat_id = message.get("chat", {}).get("id")
        text = (message.get("text") or "").strip()
        if text.startswith("/start"):
            self.remember_user(user)
            self.send_text(
                chat_id,
                "Вы подписаны на уведомления Лавки. Когда оформите заказ на сайте, укажите тот же @ник.",
            )
            return
        if str(user.get("id")) == str(self.owner_id) and text in ("/pause", "/resume", "/cancel"):
            cmd = text.lstrip("/")
            self.octo_job_command(chat_id, cmd)
            return
        if str(user.get("id")) == str(self.owner_id):
            self.send_text(chat_id, "Команды: /pause /resume /cancel или кнопки в уведомлениях.")

    def handle_callback(self, query):
        user = query.get("from") or {}
        if str(user.get("id")) != str(self.owner_id):
            self.api("answerCallbackQuery", {"callback_query_id": query.get("id"), "text": "Только хозяин"})
            return
        data = (query.get("data") or "").strip()
        chat_id = query.get("message", {}).get("chat", {}).get("id")
        self.api("answerCallbackQuery", {"callback_query_id": query.get("id")})
        if data in ("pause", "resume", "cancel"):
            self.octo_job_command(chat_id, data)

    def octo_job_command(self, chat_id, command):
        result = self.octo("/api/job", command=command)
        if result is None:
            self.send_text(chat_id, "Не удалось отправить команду в OctoPrint")
            return
        state = (result.get("state") or command).capitalize()
        self.send_text(chat_id, "Команда «%s» отправлена (%s)." % (command, state))

    def poll_events(self):
        events = _load_json(EVENTS_PATH, [])
        if not isinstance(events, list):
            return
        if self.last_event_index > len(events):
            self.last_event_index = len(events)
        for row in events[self.last_event_index :]:
            self.dispatch_event(row)
        self.last_event_index = len(events)
        _save_json(STATE_PATH, {"last_event_index": self.last_event_index})

    def dispatch_event(self, event):
        etype = event.get("type")
        payload = event.get("payload") or {}
        label = {
            "print_started": "▶️ Печать началась: %s" % payload.get("name", ""),
            "print_paused": "⏸ Пауза: %s" % payload.get("name", ""),
            "print_resumed": "▶️ Снова печать: %s" % payload.get("name", ""),
            "print_failed": "⚠️ Ошибка печати: %s" % payload.get("name", ""),
            "print_cancelled": "⛔ Отмена: %s" % payload.get("name", ""),
            "print_done": "✅ Готово: %s" % payload.get("name", ""),
        }.get(etype)
        if not label:
            return
        if self.owner_id:
            try:
                self.send_text(int(self.owner_id), label, reply_markup=self.admin_keyboard())
            except (ValueError, RuntimeError):
                pass
        telegram = payload.get("telegram")
        if telegram:
            chat = self.chat_id_for_telegram(telegram)
            if chat:
                if etype == "print_started":
                    self.send_text(chat, "Ваш заказ пошёл в печать. Скоро пришлю снимок со стола.")
                    self.send_photo_url(chat, "Снимок стола")
                elif etype == "print_done":
                    self.send_text(
                        chat,
                        "Печать готово. Если нужна доставка — ответим вручную; таймлапс можно собрать позже по запросу.",
                    )
                    self.send_photo_url(chat, "Готово")
                elif etype == "print_cancelled":
                    self.send_text(chat, "Печать отменена. Напишите мастерской, если нужна помощь.")

    def run(self):
        while True:
            try:
                result = self.api(
                    "getUpdates",
                    {"timeout": POLL_TIMEOUT, "offset": self.offset, "allowed_updates": json.dumps(["message", "callback_query"])},
                )
            except Exception:
                time.sleep(3)
                continue
            for update in result or []:
                self.offset = max(self.offset, int(update.get("update_id", 0)) + 1)
                try:
                    self.handle_update(update)
                except Exception:
                    pass
            try:
                self.poll_events()
            except Exception:
                pass


def main():
    token = read_token()
    if not token:
        return
    bot = LavkaTelegramBot(token)
    bot.run()


if __name__ == "__main__":
    main()