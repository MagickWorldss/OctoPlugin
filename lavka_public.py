#!/usr/bin/env python3
"""Публичная страница: камера и очередь. Управления принтером здесь нет."""

import html
from email import message_from_bytes
from email.policy import HTTP
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import urllib.error
import urllib.request

from octoprint_lavka.queue import add_order, for_public, read_display_name

UPSTREAM = "http://127.0.0.1:5000/webcam/?action=snapshot"
HOST = "127.0.0.1"
PORT = 8788


def page(message=""):
    name = html.escape(read_display_name())
    notice = f"<p class='notice'>{html.escape(message)}</p>" if message else ""
    rows = []
    for order in for_public():
        rows.append(
            "<li><span>{name}</span> <em>{status}</em></li>".format(
                name=html.escape(order["original_name"]),
                status=html.escape(order["status_label"]),
            )
        )
    queue = "\n".join(rows) or "<li>Пока пусто</li>"
    return f"""<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{name}</title>
<style>
  body {{ margin: 0; background: #1c1713; color: #f6f0e6;
         font-family: Georgia, Palatino, serif; }}
  header, form, .queue {{ padding: 16px 18px; }}
  h1 {{ margin: 0; font-weight: normal; }}
  p {{ margin: 4px 0 0; color: #d9cbb8; }}
  img {{ display: block; width: 100%; height: auto; background: #120e0b; }}
  form, .queue {{ border-top: 1px solid #3a312a; }}
  label {{ display: block; margin: 12px 0 4px; }}
  input, textarea {{ width: 100%; max-width: 420px; box-sizing: border-box;
                    padding: 8px; border: 0; border-radius: 8px;
                    background: #f4efe6; color: #241c16; font: inherit; }}
  button {{ margin-top: 14px; border: 0; border-radius: 999px; padding: 8px 16px;
           background: #c47b3a; color: #1c1713; font: inherit; cursor: pointer; }}
  .notice {{ color: #f0d7bc; }}
  li {{ margin: 6px 0; }}
  em {{ color: #c47b3a; font-style: normal; }}
</style>
</head>
<body>
<header>
  <h1>{name}</h1>
  <p>Стол принтера. Управление отсюда недоступно.</p>
</header>
<img id="shot" alt="Стол принтера" src="/snapshot.jpg">
<form method="post" action="/order" enctype="multipart/form-data">
  <h2>Оставить модель</h2>
  {notice}
  <label for="model">Файл STL или 3MF, до 50 МБ</label>
  <input id="model" name="model" type="file" accept=".stl,.3mf" required>
  <label for="telegram">Telegram, куда написать</label>
  <input id="telegram" name="telegram" type="text" maxlength="64" placeholder="@name" required>
  <label for="note">Комментарий</label>
  <textarea id="note" name="note" rows="3" maxlength="280"></textarea>
  <button type="submit">В очередь</button>
</form>
<section class="queue">
  <h2>Очередь</h2>
  <ul>{queue}</ul>
</section>
<script>
  setInterval(function () {{
    document.getElementById("shot").src = "/snapshot.jpg?t=" + Date.now();
  }}, 2000);
</script>
</body>
</html>
"""


class Handler(BaseHTTPRequestHandler):
    def _html(self, body, status=200):
        data = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path in ("/", "/index.html"):
            self._html(page())
            return
        if path == "/snapshot.jpg":
            try:
                with urllib.request.urlopen(UPSTREAM, timeout=8) as response:
                    data = response.read()
                    ctype = response.headers.get("Content-Type", "image/jpeg")
            except (urllib.error.URLError, TimeoutError):
                self.send_error(502, "Камера недоступна")
                return
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)
            return
        self.send_error(404)

    def do_POST(self):
        path = self.path.split("?", 1)[0]
        if path != "/order":
            self.send_error(404)
            return
        length = int(self.headers.get("Content-Length") or 0)
        if length > 52 * 1024 * 1024:
            self._html(page("Файл больше 50 МБ"), 413)
            return
        raw = self.rfile.read(length)
        header = ("Content-Type: %s\r\nMIME-Version: 1.0\r\n\r\n" % self.headers.get("Content-Type", "")).encode()
        message = message_from_bytes(header + raw, policy=HTTP)
        fields = {}
        filename = ""
        payload = b""
        for part in message.iter_parts():
            name = part.get_param("name", header="content-disposition")
            if not name:
                continue
            if part.get_filename():
                filename = part.get_filename()
                payload = part.get_payload(decode=True) or b""
            else:
                fields[name] = part.get_content()
        try:
            add_order(filename, fields.get("telegram", ""), fields.get("note", ""), payload)
        except ValueError as exc:
            self._html(page(str(exc)), 400)
            return
        except OSError:
            self._html(page("Не удалось сохранить файл"), 500)
            return
        self._html(page("Заказ в очереди. Имя файла лучше не менять при нарезке."))

    def log_message(self, fmt, *args):
        return


if __name__ == "__main__":
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()
