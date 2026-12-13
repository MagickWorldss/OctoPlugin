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

from octoprint_lavka.i18n import normalize_lang, t, terr
from octoprint_lavka.pricing import customer_quote
from octoprint_lavka.queue import (
    add_order,
    duplicate_order_from_printing,
    materials_for_public,
    place_message,
    queue_board,
    quote_preview,
    quote_printing,
    read_bot_username,
    read_display_name,
    read_public_status,
)
from octoprint_lavka.showcase import media_file, order_item, public_items

STREAM_UPSTREAM = "http://127.0.0.1:5000/webcam/?action=stream"
SNAPSHOT_UPSTREAM = "http://127.0.0.1:5000/webcam/?action=snapshot"
HOST = "127.0.0.1"
PORT = 8788


def _accepted(order, lang="en"):
    text, _board = place_message((order or {}).get("id"), lang=lang)
    extra = {
        "en": " Open the bot and press Start, otherwise the ready message cannot be delivered.",
        "lt": " Atidarykite botą ir paspauskite Start, kitaip pranešimas apie pabaigą neateis.",
        "ru": " Откройте бота и нажмите Start, иначе сообщение о готовности не дойдёт.",
    }
    return text + extra.get(lang, extra["en"])


def _short_wait(board, lang="en"):
    hours = float(board.get("hours") or 0)
    if hours <= 0:
        return t(lang, "wait_unknown")
    if hours < 1:
        return t(lang, "wait_min", n=max(1, int(round(hours * 60))))
    return t(lang, "wait_hours", n=("%.1f" % hours))


def _gallery_html(lang="en"):
    cards = []
    for item in public_items():
        title = html.escape(item["title"])
        price = "%.2f €" % float(item["price_eur"])
        note = html.escape(item.get("note") or "")
        cards.append(
            """<article class="card">
  <img alt="{title}" src="/media/{id}.jpg">
  <strong>{title}</strong>
  <p>{price}</p>
  <p class="muted">{note}</p>
  <form method="post" action="/showcase-order">
    <input type="hidden" name="item" value="{id}">
    <label>{spool}</label>{plastic}
    <label>{color_label}</label>{color}
    <label>{shipping_label}</label>{shipping}
    <label>{address}</label>
    <input name="address" maxlength="200" placeholder="{address_ph}">
    <label>Telegram</label>
    <input name="telegram" maxlength="64" placeholder="@name" required>
    <button type="submit">{same}</button>
  </form>
</article>""".format(
                title=title,
                id=html.escape(item["id"]),
                price=html.escape(price),
                note=note,
                spool=html.escape(t(lang, "spool")),
                color_label=html.escape(t(lang, "color")),
                shipping_label=html.escape(t(lang, "shipping")),
                address=html.escape(t(lang, "address")),
                address_ph=html.escape(t(lang, "address_ph")),
                same=html.escape(t(lang, "same")),
                plastic=_spool_select("s-" + item["id"] + "-plastic", "plastic", lang),
                color=_select_options(materials_for_public()["colors"], "color", "s-" + item["id"] + "-color"),
                shipping=_shipping_select("s-" + item["id"] + "-ship", "shipping", lang),
            )
        )
    body = "\n".join(cards) or ("<p>%s</p>" % html.escape(t(lang, "printed_empty")))
    return '<section class="gallery" id="printed"><h2>%s</h2><div class="cards">%s</div></section>' % (
        html.escape(t(lang, "printed")),
        body,
    )


def _bot_block(lang="en"):
    user = read_bot_username()
    title = html.escape(t(lang, "bot_title"))
    if not user:
        return """
  <section class="bot-cta">
    <h2>%s</h2>
    <p class="muted">%s</p>
  </section>""" % (title, html.escape(t(lang, "bot_missing")))
    link = html.escape("https://t.me/" + user)
    name = html.escape("@" + user)
    return """
  <section class="bot-cta">
    <h2>%s</h2>
    <p>%s</p>
    <p><a class="bot-link" href="%s" rel="noopener">%s</a></p>
  </section>""" % (
        title,
        html.escape(t(lang, "bot_body")),
        link,
        html.escape(t(lang, "bot_link", name=name)),
    )


def _select_options(items, name, field_id=None, required=True):
    req = " required" if required else ""
    fid = field_id or name
    opts = ['<option value="">—</option>']
    for item in items:
        opts.append('<option value="{v}">{v}</option>'.format(v=html.escape(item)))
    return '<select id="{id}" name="{name}"{req}>{body}</select>'.format(
        id=fid, name=name, req=req, body="".join(opts)
    )


def _shipping_select(field_id="shipping", name="shipping", lang="en"):
    mats = materials_for_public()
    opts = []
    for row in mats["shipping"]:
        label = row["label"]
        price = row["price_eur"]
        price_s = t(lang, "free") if price <= 0 else f"{price:.2f} €"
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


def _spool_select(field_id, name="plastic", lang="en"):
    mats = materials_for_public()
    opts = ['<option value="">—</option>']
    spools = mats.get("spools") or []
    if not spools:
        for item in mats.get("plastics") or []:
            opts.append('<option value="{v}">{v}</option>'.format(v=html.escape(item)))
    for spool in spools:
        raw = spool.get("euro_per_gram") or 0
        price = ("%.4f" % float(raw)).rstrip("0").rstrip(".")
        label = "%s — %s %s" % (spool["name"], price, t(lang, "per_g"))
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
    parts = ['<div id="%s" class="quote">' % element_id, "<h2>%s</h2>" % html.escape(quote.get("label") or "")]
    for line in quote.get("lines") or []:
        parts.append(
            "<p><strong>%s.</strong> %s</p>"
            % (html.escape(line.get("name") or ""), html.escape(line.get("detail") or ""))
        )
    if quote.get("item_line"):
        parts.append("<p class='total'>%s</p>" % html.escape(quote["item_line"]))
    if quote.get("total_line"):
        parts.append("<p class='total'>%s</p>" % html.escape(quote["total_line"]))
    if quote.get("stars_line"):
        parts.append("<p>%s</p>" % html.escape(quote["stars_line"]))
    if quote.get("words"):
        parts.append("<p class='muted'>%s</p>" % html.escape(quote["words"]))
    parts.append("</div>")
    return "".join(parts)


def page(message="", show_want_same=False, quote=None, lang="en"):
    name = html.escape(read_display_name())
    notice = f"<p class='notice'>{html.escape(message)}</p>" if message else ""
    mats = materials_for_public()
    ship_note = mats.get("shipping_note") or ""
    ship_hint = (
        f"<p class='muted'>{html.escape(ship_note)}</p>" if ship_note else ""
    )
    status = read_public_status()
    printing = bool(status.get("printing"))
    state = str(status.get("state") or "").lower()
    label = t(lang, "printer_" + state) if state else ""
    if not label or label.startswith("printer_"):
        label = status.get("state_label") or "—"
    overlay = html.escape(label)
    progress = html.escape(str(status.get("progress") or 0))
    want_btn = ""
    if printing or status.get("can_copy") or show_want_same:
        want_btn = '<button type="button" class="secondary" id="want-open">%s</button>' % html.escape(t(lang, "want_this"))
    plastics = _spool_select("plastic", "plastic", lang)
    colors = _select_options(mats["colors"], "color")
    shipping = _shipping_select("shipping", "shipping", lang)
    board = queue_board()
    queue_count = str(int(board.get("count") or 0))
    queue_wait = html.escape(_short_wait(board, lang))
    quote_block = _quote_html(quote, "quote")
    w_quote = _quote_html(None, "w-quote")
    gallery = _gallery_html(lang)
    w_plastics = _spool_select("w-plastic", "plastic", lang)
    w_colors = _select_options(mats["colors"], "color", "w-color")
    w_shipping = _shipping_select("w-shipping", "shipping", lang)
    return f"""<!DOCTYPE html>
<html lang="{lang}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{name}</title>
<script src="https://telegram.org/js/telegram-web-app.js"></script>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Orbitron:wght@500;700&family=Sora:wght@400;600&display=swap">
<style>
  :root {{ color-scheme: dark; }}
  body {{ margin: 0; background: #070b12; color: #d7fff8;
         font-family: Sora, "Segoe UI", sans-serif;
         background-image: linear-gradient(180deg, rgba(255,43,214,0.08), transparent 28%),
           linear-gradient(90deg, rgba(61,255,232,0.05) 1px, transparent 1px),
           linear-gradient(rgba(61,255,232,0.05) 1px, transparent 1px);
         background-size: auto, 28px 28px, 28px 28px; }}
  header, form, section {{ padding: 16px 18px; }}
  h1, h2 {{ font-family: Orbitron, Sora, sans-serif; font-weight: 500; letter-spacing: 0.04em; }}
  h1 {{ margin: 0; color: #3dffe8; text-shadow: 0 0 18px rgba(61,255,232,0.45); }}
  h2 {{ font-size: 1.05rem; margin: 0 0 10px; color: #ff7ae6; }}
  p {{ margin: 4px 0 0; color: #b7c9d6; }}
  .muted {{ color: #7f93a8; font-size: 0.92rem; }}
  footer {{ margin: 28px 0 8px; }}
  a {{ color: #3dffe8; }}
  .kicker {{ color: #ff2bd6; font-family: Orbitron, sans-serif; font-size: 0.78rem; letter-spacing: 0.16em; text-transform: uppercase; }}
  .langs {{ display: flex; gap: 8px; }}
  .langs a {{ border: 1px solid #24515c; padding: 4px 8px; text-decoration: none; }}
  .langs a.on {{ border-color: #3dffe8; color: #071018; background: #3dffe8; }}
  .stage {{ position: relative; background: #05070d; border-bottom: 1px solid #1d3b48; }}
  .stage img {{ display: block; width: 100%; height: auto; min-height: 120px; }}
  .overlay {{
    position: absolute; left: 12px; bottom: 12px; right: 12px;
    background: rgba(5, 10, 18, 0.82); padding: 10px 12px; border: 1px solid #3dffe8;
    box-shadow: 0 0 16px rgba(61,255,232,0.25);
    display: flex; flex-wrap: wrap; gap: 8px 16px; font-family: Orbitron, sans-serif; font-size: 0.85rem;
  }}
  .overlay strong {{ color: #3dffe8; }}
  .board {{ display: flex; flex-wrap: wrap; gap: 12px; border-bottom: 1px solid #1d3b48; }}
  .board article {{ flex: 1; min-width: 180px; border: 1px solid #24515c; padding: 12px 14px; background: rgba(8,16,28,0.85); }}
  .board strong {{ display: block; color: #3dffe8; font-family: Orbitron, sans-serif; font-size: 1.4rem; }}
  form, .bot-cta, .gallery {{ border-top: 1px solid #1d3b48; }}
  label {{ display: block; margin: 12px 0 4px; color: #9ad7ff; }}
  input, textarea, select {{ width: 100%; max-width: 460px; box-sizing: border-box;
                    padding: 8px; border: 1px solid #24515c; border-radius: 0;
                    background: #0c121c; color: #e8fff9; font: inherit; }}
  button {{ margin-top: 14px; margin-right: 8px; border: 1px solid #3dffe8; border-radius: 0; padding: 8px 16px;
           background: #3dffe8; color: #071018; font-family: Orbitron, sans-serif; letter-spacing: 0.04em; cursor: pointer; }}
  button.secondary {{ background: transparent; color: #ff7ae6; border-color: #ff2bd6; }}
  .notice {{ color: #3dffe8; }}
  .quote {{ margin: 12px 0; padding: 12px; border: 1px solid #ff2bd6; background: rgba(255,43,214,0.06); max-width: 460px; }}
  .quote h2 {{ font-size: 0.95rem; }}
  .quote .total {{ color: #3dffe8; }}
  a, .bot-link {{ color: #3dffe8; }}
  .actions {{ padding: 0 18px 8px; }}
  .cards {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(220px, 1fr)); gap: 14px; }}
  .card {{ border: 1px solid #24515c; background: #0b1018; padding: 10px; }}
  .card img {{ width: 100%; height: 180px; object-fit: cover; background: #05070d; display: block; }}
  .card strong {{ color: #3dffe8; font-family: Orbitron, sans-serif; }}
  dialog {{ border: 1px solid #3dffe8; padding: 18px; max-width: 440px; background: #0c121c; color: #d7fff8; }}
  dialog::backdrop {{ background: rgba(0,0,0,0.72); }}
</style>
</head>
<body>
<header>
  <p class="kicker">Smokier grid</p>
  <nav class="langs">
    <a href="?lang=en" class="{'on' if lang == 'en' else ''}">EN</a>
    <a href="?lang=lt" class="{'on' if lang == 'lt' else ''}">LT</a>
    <a href="?lang=ru" class="{'on' if lang == 'ru' else ''}">RU</a>
  </nav>
  <h1>{name}</h1>
  <p>{html.escape(t(lang, "tagline"))}</p>
</header>
<section class="board" id="queue-board">
  <article><span>{html.escape(t(lang, "in_queue"))}</span><strong id="q-count">{queue_count}</strong></article>
  <article><span>{html.escape(t(lang, "until_done"))}</span><strong id="q-wait">{queue_wait}</strong></article>
</section>
<div class="stage">
  <img id="stream" alt="{html.escape(t(lang, "table_alt"))}" src="/webcam/stream">
  <div class="overlay" id="status-overlay">
    <span><strong id="st-state">{overlay}</strong></span>
    <span id="st-progress">{progress}%</span>
  </div>
</div>
<div class="actions">{want_btn}</div>
{_bot_block(lang)}
{gallery}
<form method="post" action="/order" enctype="multipart/form-data">
  <h2>{html.escape(t(lang, "order_title"))}</h2>
  {notice}
  <label for="model">{html.escape(t(lang, "file"))}</label>
  <input id="model" name="model" type="file" accept=".stl,.3mf" required>
  <label for="plastic">{html.escape(t(lang, "spool"))}</label>
  {plastics}
  <label for="color">{html.escape(t(lang, "color"))}</label>
  {colors}
  <label for="shipping">{html.escape(t(lang, "shipping"))}</label>
  {shipping}
  {ship_hint}
  {quote_block}
  <label for="address">{html.escape(t(lang, "address"))}</label>
  <input id="address" name="address" type="text" maxlength="200" placeholder="{html.escape(t(lang, "address_ph"))}">
  <label for="telegram">Telegram</label>
  <input id="telegram" name="telegram" type="text" maxlength="64" placeholder="@name" required>
  <label for="note">{html.escape(t(lang, "comment"))}</label>
  <textarea id="note" name="note" rows="3" maxlength="280"></textarea>
  <button type="submit">{html.escape(t(lang, "submit"))}</button>
</form>
<footer>
  <p class="muted">{html.escape(t(lang, "donate"))} <a href="https://revolut.me/smokier">Revolut</a> · <a href="https://paypal.me/Rubasheuski">PayPal</a>. {html.escape(t(lang, "donate_note"))}</p>
</footer>
<dialog id="want-dialog">
  <form method="post" action="/want-same">
    <h2>{html.escape(t(lang, "want_title"))}</h2>
    <p class="muted">{html.escape(t(lang, "want_help"))}</p>
    <label for="w-plastic">{html.escape(t(lang, "spool"))}</label>
    {w_plastics}
    <label for="w-color">{html.escape(t(lang, "color"))}</label>
    {w_colors}
    <label for="w-shipping">{html.escape(t(lang, "shipping"))}</label>
    {w_shipping}
    {w_quote}
    <label for="w-address">{html.escape(t(lang, "address"))}</label>
    <input id="w-address" name="address" type="text" maxlength="200" placeholder="{html.escape(t(lang, "address_ph"))}">
    <label for="w-telegram">Telegram</label>
    <input id="w-telegram" name="telegram" type="text" maxlength="64" placeholder="@name" required>
    <label for="w-note">{html.escape(t(lang, "comment"))}</label>
    <textarea id="w-note" name="note" rows="2" maxlength="280"></textarea>
    <button type="submit">{html.escape(t(lang, "submit"))}</button>
    <button type="button" class="secondary" id="want-close">{html.escape(t(lang, "cancel"))}</button>
  </form>
</dialog>
<script>
  (function () {{
    var tg = window.Telegram && window.Telegram.WebApp;
    if (tg) {{
      tg.ready();
      tg.expand();
      try {{
        tg.setHeaderColor("#070b12");
        tg.setBackgroundColor("#070b12");
      }} catch (e) {{}}
      var user = tg.initDataUnsafe && tg.initDataUnsafe.user;
      if (user && user.username) {{
        document.querySelectorAll("input[name=telegram]").forEach(function (node) {{
          if (!node.value) node.value = "@" + user.username;
        }});
      }}
    }}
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
      fetch("/api/status?lang={lang}").then(function (r) {{ return r.json(); }}).then(function (s) {{
        document.getElementById("st-state").textContent = s.state_label || "—";
        document.getElementById("st-progress").textContent = (s.progress || 0) + "%";
        var count = document.getElementById("q-count");
        var wait = document.getElementById("q-wait");
        if (count && s.queue_count != null) count.textContent = s.queue_count;
        if (wait && s.queue_wait) wait.textContent = s.queue_wait;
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
      var body = "<h2>" + esc(data.label || "estimate") + "</h2>";
      data.lines.forEach(function (line) {{
        body += "<p><strong>" + esc(line.name) + ".</strong> " + esc(line.detail) + "</p>";
      }});
      if (data.item_line) body += "<p class='total'>" + esc(data.item_line) + "</p>";
      if (data.total_line) body += "<p class='total'>" + esc(data.total_line) + "</p>";
      if (data.stars_line) body += "<p>" + esc(data.stars_line) + "</p>";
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
    def _lang(self):
        parsed = urllib.parse.urlparse(self.path)
        qs = urllib.parse.parse_qs(parsed.query)
        picked = (qs.get("lang") or [""])[0]
        if not picked:
            cookie = self.headers.get("Cookie") or ""
            for part in cookie.split(";"):
                part = part.strip()
                if part.startswith("lavka_lang="):
                    picked = part.split("=", 1)[1]
                    break
        return normalize_lang(picked)

    def _html(self, body, status=200, lang=None):
        data = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        if lang in ("en", "lt", "ru"):
            self.send_header("Set-Cookie", "lavka_lang=%s; Path=/; Max-Age=31536000; SameSite=Lax" % lang)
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
        lang = self._lang()
        if path in ("/", "/index.html"):
            self._html(page(lang=lang), lang=lang)
            return
        if path == "/cam":
            self._html(
                """<!DOCTYPE html><html lang="%s"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Camera</title>
<style>html,body{margin:0;background:#000;color:#9ad7ff;font-family:sans-serif}img{width:100vw;height:100vh;object-fit:contain;background:#000}p{position:absolute;left:12px;bottom:12px;margin:0}</style>
</head><body><img alt="camera" src="/webcam/stream"><p>%s</p></body></html>"""
                % (lang, html.escape(t(lang, "cam_hint"))),
                lang=lang,
            )
            return
        if path == "/api/status":
            status = dict(read_public_status())
            status.pop("filename", None)
            board = queue_board()
            state = str(status.get("state") or "").lower()
            label = t(lang, "printer_" + state) if state else ""
            if not label or label.startswith("printer_"):
                label = status.get("state_label") or "—"
            status["state_label"] = label
            status["queue_count"] = board.get("count") or 0
            status["queue_wait"] = _short_wait(board, lang)
            self._json(status)
            return
        if path.startswith("/media/") and path.endswith(".jpg"):
            item_id = path[len("/media/") : -len(".jpg")]
            file_path = media_file(item_id)
            if not file_path:
                self.send_error(404)
                return
            with open(file_path, "rb") as handle:
                data = handle.read()
            ctype = "image/png" if file_path.endswith(".png") else "image/jpeg"
            if file_path.endswith(".webp"):
                ctype = "image/webp"
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "public, max-age=3600")
            self.end_headers()
            self.wfile.write(data)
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
        lang = self._lang()
        if path == "/quote":
            length = int(self.headers.get("Content-Length") or 0)
            if length > 52 * 1024 * 1024:
                self._json({"ok": False, "error": terr(lang, "Файл больше 50 МБ")}, 413)
                return
            filename, fields, payload = _parse_multipart(self)
            try:
                quote = quote_preview(
                    filename,
                    payload,
                    fields.get("plastic", ""),
                    fields.get("shipping", "pickup"),
                    lang,
                )
            except ValueError as exc:
                self._json({"ok": False, "error": terr(lang, str(exc))}, 400)
                return
            body = dict(quote or {})
            body["ok"] = bool(quote)
            self._json(body)
            return
        if path == "/quote-same":
            fields = _parse_urlencoded(self)
            try:
                quote = quote_printing(fields.get("plastic", ""), fields.get("shipping", "pickup"), lang)
            except ValueError as exc:
                self._json({"ok": False, "error": terr(lang, str(exc))}, 400)
                return
            body = dict(quote or {})
            body["ok"] = bool(quote)
            self._json(body)
            return
        if path == "/showcase-order":
            fields = _parse_urlencoded(self)
            try:
                order = order_item(
                    fields.get("item", ""),
                    fields.get("telegram", ""),
                    fields.get("note", ""),
                    fields.get("plastic", ""),
                    fields.get("color", ""),
                    fields.get("shipping", "pickup"),
                    fields.get("address", ""),
                )
            except ValueError as exc:
                self._html(page(terr(lang, str(exc)), lang=lang), 400, lang=lang)
                return
            self._html(page(_accepted(order, lang), quote=customer_quote(order, lang), lang=lang), lang=lang)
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
                self._html(page(terr(lang, str(exc)), show_want_same=True, lang=lang), 400, lang=lang)
                return
            except OSError:
                self._html(page(terr(lang, "Не удалось сохранить копию"), show_want_same=True, lang=lang), 500, lang=lang)
                return
            self._html(page(_accepted(order, lang), quote=customer_quote(order, lang), lang=lang), lang=lang)
            return
        if path != "/order":
            self.send_error(404)
            return
        length = int(self.headers.get("Content-Length") or 0)
        if length > 52 * 1024 * 1024:
            self._html(page(terr(lang, "Файл больше 50 МБ"), lang=lang), 413, lang=lang)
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
            self._html(page(terr(lang, str(exc)), lang=lang), 400, lang=lang)
            return
        except OSError:
            self._html(page(terr(lang, "Не удалось сохранить файл"), lang=lang), 500, lang=lang)
            return
        self._html(page(_accepted(order, lang), quote=customer_quote(order, lang), lang=lang), lang=lang)

    def log_message(self, fmt, *args):
        return


if __name__ == "__main__":
    materials_for_public()
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()