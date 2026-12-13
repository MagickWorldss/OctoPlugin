#!/usr/bin/env python3
"""Публичная страница: поток камеры, статус принтера, заказ без личных данных."""

import html
import json
from email import message_from_bytes
from email.policy import HTTP
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import urllib.error
import urllib.parse
import urllib.request

from octoprint_lavka.pricing import customer_quote
from octoprint_lavka.queue import (
    add_order,
    duplicate_order_from_printing,
    materials_for_public,
    quote_preview,
    quote_printing,
    read_bot_username,
    read_display_name,
    read_public_status,
)

STREAM_UPSTREAM = "http://127.0.0.1:5000/webcam/?action=stream"
SNAPSHOT_UPSTREAM = "http://127.0.0.1:5000/webcam/?action=snapshot"
HOST = "127.0.0.1"
PORT = 8788


def _bot_block():
    user = read_bot_username()
    if not user:
        return """
  <section class="bot-cta">
    <h2>Уведомления в Telegram</h2>
    <p>Когда заказ примет в работу или печать закончится, бот сможет написать вам лично.
    Сначала откройте бота в Telegram и нажмите <strong>Start</strong> — без этого сообщения не доходят
    (так устроен Telegram, это не прихоть мастерской).</p>
    <p class="muted">Имя бота настроит хозяин принтера в OctoPrint.</p>
  </section>"""
    link = html.escape("https://t.me/" + user)
    name = html.escape("@" + user)
    return f"""
  <section class="bot-cta">
    <h2>Уведомления в Telegram</h2>
    <p>Чтобы получать «печать началась», снимок стола и сообщение «готово», откройте бота и нажмите
    <strong>/start</strong>. Пока вы не нажмёте Start, Telegram не разрешает боту писать первым — мы не сможем
    ответить на заказ.</p>
    <p><a class="bot-link" href="{link}" rel="noopener">{name}</a> → Start, затем укажите тот же @ник в форме ниже.</p>
  </section>"""


def _select_options(items, name, field_id=None, required=True):
    req = " required" if required else ""
    fid = field_id or name
    opts = ['<option value="">—</option>']
    for item in items:
        opts.append('<option value="{v}">{v}</option>'.format(v=html.escape(item)))
    return '<select id="{id}" name="{name}"{req}>{body}</select>'.format(
        id=fid, name=name, req=req, body="".join(opts)
    )


def _shipping_select(field_id="shipping", name="shipping"):
    mats = materials_for_public()
    opts = []
    for row in mats["shipping"]:
        label = row["label"]
        price = row["price_eur"]
        price_s = "бесплатно" if price <= 0 else f"{price:.2f} €"
        hint = row.get("hint") or ""
        if hint:
            price_s = price_s + " — " + hint
        opts.append(
            '<option value="{id}">{label} — {price}</option>'.format(
                id=html.escape(row["id"]),
                label=html.escape(label),
                price=html.escape(price_s),
            )
        )
    return '<select id="{fid}" name="{name}" required>{body}</select>'.format(
        fid=field_id, name=name, body="".join(opts)
    )


def _spool_select(field_id, name="plastic"):
    mats = materials_for_public()
    opts = ['<option value="">—</option>']
    spools = mats.get("spools") or []
    if not spools:
        for item in mats.get("plastics") or []:
            opts.append('<option value="{v}">{v}</option>'.format(v=html.escape(item)))
    for spool in spools:
        raw = spool.get("euro_per_gram") or 0
        price = ("%.4f" % float(raw)).rstrip("0").rstrip(".")
        label = "%s — %s €/г" % (spool["name"], price)
        opts.append(
            '<option value="{v}">{label}</option>'.format(
                v=html.escape(spool["name"]),
                label=html.escape(label),
            )
        )
    return '<select id="{id}" name="{name}" required>{body}</select>'.format(
        id=field_id, name=name, body="".join(opts)
    )


def _quote_html(quote, element_id):
    if not quote:
        return '<div id="%s" class="quote" hidden></div>' % element_id
    parts = ['<div id="%s" class="quote">' % element_id, "<h2>%s</h2>" % html.escape(quote.get("label") or "оценка")]
    for line in quote.get("lines") or []:
        parts.append(
            "<p><strong>%s.</strong> %s</p>"
            % (html.escape(line.get("name") or ""), html.escape(line.get("detail") or ""))
        )
    if quote.get("total_eur") is None:
        parts.append("<p class='total'>Итого: нет, объём не посчитан</p>")
    else:
        parts.append("<p class='total'>Итого: %.2f €</p>" % float(quote["total_eur"]))
    if quote.get("stars"):
        parts.append("<p>Звёзды: %s</p>" % int(quote["stars"]))
    else:
        parts.append("<p>Звёзды: курс не задан или сумма нулевая</p>")
    if quote.get("words"):
        parts.append("<p class='muted'>%s</p>" % html.escape(quote["words"]))
    parts.append("</div>")
    return "".join(parts)


def page(message="", show_want_same=False, quote=None):
    name = html.escape(read_display_name())
    notice = f"<p class='notice'>{html.escape(message)}</p>" if message else ""
    mats = materials_for_public()
    ship_note = mats.get("shipping_note") or ""
    ship_hint = (
        f"<p class='muted'>{html.escape(ship_note)}</p>" if ship_note else ""
    )
    status = read_public_status()
    printing = bool(status.get("printing"))
    overlay = html.escape(status.get("state_label") or "—")
    progress = html.escape(str(status.get("progress") or 0))
    want_btn = ""
    if printing or status.get("can_copy") or show_want_same:
        want_btn = '<button type="button" class="secondary" id="want-open">Хочу себе такое</button>'
    plastics = _spool_select("plastic")
    colors = _select_options(mats["colors"], "color")
    shipping = _shipping_select()
    quote_block = _quote_html(quote, "quote")
    w_quote = _quote_html(None, "w-quote")
    w_plastics = _spool_select("w-plastic")
    w_colors = _select_options(mats["colors"], "color", "w-color")
    w_shipping = _shipping_select("w-shipping", "shipping")
    return f"""<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{name}</title>
<style>
  body {{ margin: 0; background: #1c1713; color: #f6f0e6;
         font-family: Georgia, Palatino, serif; }}
  header, form, section {{ padding: 16px 18px; }}
  h1 {{ margin: 0; font-weight: normal; }}
  h2 {{ font-weight: normal; font-size: 1.15rem; margin: 0 0 10px; }}
  p {{ margin: 4px 0 0; color: #d9cbb8; }}
  .muted {{ color: #a89884; font-size: 0.92rem; }}
  .stage {{ position: relative; background: #120e0b; }}
  .stage img {{ display: block; width: 100%; height: auto; min-height: 120px; }}
  .overlay {{
    position: absolute; left: 12px; bottom: 12px; right: 12px;
    background: rgba(28, 23, 19, 0.78); padding: 10px 12px; border-radius: 10px;
    display: flex; flex-wrap: wrap; gap: 8px 16px; font-size: 0.95rem;
  }}
  .overlay strong {{ color: #f0d7bc; }}
  form, .bot-cta {{ border-top: 1px solid #3a312a; }}
  label {{ display: block; margin: 12px 0 4px; }}
  input, textarea, select {{ width: 100%; max-width: 420px; box-sizing: border-box;
                    padding: 8px; border: 0; border-radius: 8px;
                    background: #f4efe6; color: #241c16; font: inherit; }}
  button {{ margin-top: 14px; margin-right: 8px; border: 0; border-radius: 999px; padding: 8px 16px;
           background: #c47b3a; color: #1c1713; font: inherit; cursor: pointer; }}
  button.secondary {{ background: #5a4d42; color: #f6f0e6; }}
  .notice {{ color: #f0d7bc; }}
  .quote {{ margin: 12px 0; padding: 12px; background: #2a231c; border-radius: 12px; }}
  .quote h2 {{ font-size: 1.05rem; margin: 0 0 8px; }}
  .quote .total {{ color: #f0d7bc; }}
  .bot-link {{ color: #f0d7bc; }}
  .actions {{ margin-top: 10px; }}
  dialog {{ border: 0; border-radius: 12px; padding: 18px; max-width: 420px;
           background: #f4efe6; color: #241c16; }}
  dialog::backdrop {{ background: rgba(0,0,0,0.55); }}
</style>
</head>
<body>
<header>
  <h1>{name}</h1>
  <p>Живой поток со стола принтера. Управления отсюда нет — только заказ и статус.</p>
</header>
<div class="stage">
  <img id="stream" alt="Стол принтера" src="/webcam/stream">
  <div class="overlay" id="status-overlay">
    <span><strong id="st-state">{overlay}</strong></span>
    <span id="st-progress">{progress}%</span>
  </div>
</div>
<div class="actions">{want_btn}</div>
{_bot_block()}
<form method="post" action="/order" enctype="multipart/form-data">
  <h2>Оставить модель</h2>
  {notice}
  <label for="model">Файл STL или 3MF, до 50 МБ</label>
  <input id="model" name="model" type="file" accept=".stl,.3mf" required>
  <label for="plastic">Катушка</label>
  {plastics}
  <label for="color">Цвет</label>
  {colors}
  <label for="shipping">Доставка</label>
  {shipping}
  {ship_hint}
  {quote_block}
  <label for="address">Город и постамат или адрес</label>
  <input id="address" name="address" type="text" maxlength="200" placeholder="для самовывоза можно пусто">
  <label for="telegram">Telegram, куда написать</label>
  <input id="telegram" name="telegram" type="text" maxlength="64" placeholder="@name" required>
  <label for="note">Комментарий</label>
  <textarea id="note" name="note" rows="3" maxlength="280"></textarea>
  <button type="submit">В очередь</button>
</form>
<dialog id="want-dialog">
  <form method="post" action="/want-same">
    <h2>Хочу себе такое</h2>
    <p class="muted">Скопируем модель из того, что сейчас печатается, в очередь под вашим заказом.</p>
    <label for="w-plastic">Катушка</label>
    {w_plastics}
    <label for="w-color">Цвет</label>
    {w_colors}
    <label for="w-shipping">Доставка</label>
    {w_shipping}
    {w_quote}
    <label for="w-address">Город и постамат или адрес</label>
    <input id="w-address" name="address" type="text" maxlength="200" placeholder="для самовывоза можно пусто">
    <label for="w-telegram">Telegram</label>
    <input id="w-telegram" name="telegram" type="text" maxlength="64" placeholder="@name" required>
    <label for="w-note">Комментарий</label>
    <textarea id="w-note" name="note" rows="2" maxlength="280"></textarea>
    <button type="submit">В очередь</button>
    <button type="button" class="secondary" id="want-close">Отмена</button>
  </form>
</dialog>
<script>
  (function () {{
    var open = document.getElementById("want-open");
    var dlg = document.getElementById("want-dialog");
    var close = document.getElementById("want-close");
    if (open && dlg) {{
      open.addEventListener("click", function () {{ dlg.showModal(); }});
    }}
    if (close && dlg) {{
      close.addEventListener("click", function () {{ dlg.close(); }});
    }}
    function refreshStatus() {{
      fetch("/api/status").then(function (r) {{ return r.json(); }}).then(function (s) {{
        document.getElementById("st-state").textContent = s.state_label || "—";
        document.getElementById("st-progress").textContent = (s.progress || 0) + "%";
        var btn = document.getElementById("want-open");
        if (btn) {{
          btn.style.display = (s.printing || s.can_copy) ? "inline-block" : "none";
        }}
      }}).catch(function () {{}});
    }}
    setInterval(refreshStatus, 3000);
    refreshStatus();
    function esc(value) {{
      return String(value || "").replace(/[&<>"']/g, function (ch) {{
        return {{"&": "&amp;", "<": "&lt;", ">": "&gt;", "\\"": "&quot;", "'": "&#39;"}}[ch];
      }});
    }}
    function fillQuote(node, data) {{
      if (!node) return;
      if (!data || !data.lines) {{
        node.hidden = true;
        node.innerHTML = "";
        return;
      }}
      node.hidden = false;
      var body = "<h2>" + esc(data.label || "оценка") + "</h2>";
      data.lines.forEach(function (line) {{
        body += "<p><strong>" + esc(line.name) + ".</strong> " + esc(line.detail) + "</p>";
      }});
      if (data.total_eur == null) {{
        body += "<p class='total'>Итого: нет, объём не посчитан</p>";
      }} else {{
        body += "<p class='total'>Итого: " + Number(data.total_eur).toFixed(2) + " €</p>";
      }}
      body += data.stars ? ("<p>Звёзды: " + data.stars + "</p>") : "<p>Звёзды: курс не задан или сумма нулевая</p>";
      if (data.words) body += "<p class='muted'>" + esc(data.words) + "</p>";
      node.innerHTML = body;
    }}
    function requestQuote(form, targetId, same) {{
      var plastic = form.querySelector("[name=plastic]");
      var shipping = form.querySelector("[name=shipping]");
      var node = document.getElementById(targetId);
      if (!plastic || !plastic.value || !shipping || !shipping.value) return;
      var done = function (response) {{
        response.json().then(function (data) {{ fillQuote(node, data.ok ? data : null); }}).catch(function () {{}});
      }};
      if (same) {{
        var body = new URLSearchParams();
        body.set("plastic", plastic.value);
        body.set("shipping", shipping.value);
        fetch("/quote-same", {{
          method: "POST",
          headers: {{"Content-Type": "application/x-www-form-urlencoded"}},
          body: body
        }}).then(done).catch(function () {{}});
        return;
      }}
      var file = form.querySelector("input[type=file]");
      if (!file || !file.files || !file.files[0]) return;
      var data = new FormData();
      data.append("model", file.files[0]);
      data.append("plastic", plastic.value);
      data.append("shipping", shipping.value);
      fetch("/quote", {{method: "POST", body: data}}).then(done).catch(function () {{}});
    }}
    function watchQuote(form, targetId, same) {{
      if (!form) return;
      var timer = null;
      var kick = function () {{
        clearTimeout(timer);
        timer = setTimeout(function () {{ requestQuote(form, targetId, same); }}, 350);
      }};
      form.addEventListener("change", kick);
      form.addEventListener("input", kick);
    }}
    watchQuote(document.querySelector("form[action='/order']"), "quote", false);
    watchQuote(document.querySelector("form[action='/want-same']"), "w-quote", true);
  }})();
</script>
</body>
</html>
"""


def _parse_multipart(handler):
    length = int(handler.headers.get("Content-Length") or 0)
    raw = handler.rfile.read(length)
    header = ("Content-Type: %s\r\nMIME-Version: 1.0\r\n\r\n" % handler.headers.get("Content-Type", "")).encode()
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
            raw_value = part.get_payload(decode=True) or b""
            charset = (part.get_content_charset() or "").lower()
            if charset in ("", "us-ascii", "ascii"):
                charset = "utf-8"
            fields[name] = raw_value.decode(charset, errors="replace")
    return filename, fields, payload


def _parse_urlencoded(handler):
    length = int(handler.headers.get("Content-Length") or 0)
    raw = handler.rfile.read(length).decode("utf-8", errors="replace")
    fields = urllib.parse.parse_qs(raw)
    return {k: (v[0] if v else "") for k, v in fields.items()}


class Handler(BaseHTTPRequestHandler):
    def _html(self, body, status=200):
        data = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _json(self, payload, status=200):
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path in ("/", "/index.html"):
            self._html(page())
            return
        if path == "/api/status":
            status = dict(read_public_status())
            status.pop("filename", None)
            self._json(status)
            return
        if path == "/api/materials":
            self._json(materials_for_public())
            return
        if path == "/webcam/stream":
            try:
                upstream = urllib.request.urlopen(STREAM_UPSTREAM, timeout=30)
            except (urllib.error.URLError, TimeoutError, OSError):
                self.send_error(502, "Поток камеры недоступен")
                return
            self.send_response(200)
            ctype = upstream.headers.get("Content-Type", "multipart/x-mixed-replace; boundary=boundarydonotcross")
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            try:
                while True:
                    chunk = upstream.read(65536)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
            except (BrokenPipeError, ConnectionResetError):
                pass
            finally:
                upstream.close()
            return
        if path == "/snapshot.jpg":
            try:
                with urllib.request.urlopen(SNAPSHOT_UPSTREAM, timeout=8) as response:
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
        if path == "/quote":
            length = int(self.headers.get("Content-Length") or 0)
            if length > 52 * 1024 * 1024:
                self._json({"ok": False, "error": "Файл больше 50 МБ"}, 413)
                return
            filename, fields, payload = _parse_multipart(self)
            try:
                quote = quote_preview(
                    filename,
                    payload,
                    fields.get("plastic", ""),
                    fields.get("shipping", "pickup"),
                )
            except ValueError as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
                return
            body = dict(quote or {})
            body["ok"] = bool(quote)
            self._json(body)
            return
        if path == "/quote-same":
            fields = _parse_urlencoded(self)
            try:
                quote = quote_printing(fields.get("plastic", ""), fields.get("shipping", "pickup"))
            except ValueError as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
                return
            body = dict(quote or {})
            body["ok"] = bool(quote)
            self._json(body)
            return
        if path == "/want-same":
            fields = _parse_urlencoded(self)
            try:
                order = duplicate_order_from_printing(
                    fields.get("telegram", ""),
                    fields.get("note", ""),
                    fields.get("plastic", ""),
                    fields.get("color", ""),
                    fields.get("shipping", "pickup"),
                    fields.get("address", ""),
                )
            except ValueError as exc:
                self._html(page(str(exc), show_want_same=True), 400)
                return
            except OSError:
                self._html(page("Не удалось сохранить копию", show_want_same=True), 500)
                return
            self._html(
                page(
                    "Копия модели в очереди. Не забудьте /start у бота в Telegram — иначе ответ не придёт.",
                    quote=customer_quote(order),
                )
            )
            return
        if path != "/order":
            self.send_error(404)
            return
        length = int(self.headers.get("Content-Length") or 0)
        if length > 52 * 1024 * 1024:
            self._html(page("Файл больше 50 МБ"), 413)
            return
        filename, fields, payload = _parse_multipart(self)
        try:
            order = add_order(
                filename,
                fields.get("telegram", ""),
                fields.get("note", ""),
                payload,
                fields.get("plastic", ""),
                fields.get("color", ""),
                fields.get("shipping", "pickup"),
                address=fields.get("address", ""),
            )
        except ValueError as exc:
            self._html(page(str(exc)), 400)
            return
        except OSError:
            self._html(page("Не удалось сохранить файл"), 500)
            return
        self._html(
            page(
                "Заказ в очереди. Откройте бота в Telegram, нажмите Start и ждите ответ — без Start бот не сможет написать.",
                quote=customer_quote(order),
            )
        )

    def log_message(self, fmt, *args):
        return


if __name__ == "__main__":
    materials_for_public()
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()