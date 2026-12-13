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
    format_queue_wait,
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
    return format_queue_wait(board, lang)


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
            "<p class='row'><span>%s</span><b>%s</b></p><p class='fine'>%s</p>"
            % (
                html.escape(line.get("name") or ""),
                html.escape(line.get("amount") or ""),
                html.escape(line.get("detail") or ""),
            )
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
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Fraunces:opsz,wght@9..144,560&family=Outfit:wght@400;560&display=swap">
<style>
  :root {{ color-scheme: light; --ink: #1c1915; --paper: #f4efe6; --sheet: #fffaf3; --line: #d9cfc0; --stamp: #8c2f2a; --live: #1f6b45; }}
  body {{ margin: 0; background: var(--paper); color: var(--ink); font-family: Outfit, "Segoe UI", sans-serif; font-size: 17px; line-height: 1.45; }}
  h1, h2 {{ font-family: Fraunces, Georgia, serif; font-weight: 560; letter-spacing: 0; }}
  h1 {{ margin: 0; font-size: 2.1rem; }}
  h2 {{ font-size: 1.45rem; margin: 0 0 8px; }}
  p {{ margin: 6px 0 0; }}
  a {{ color: var(--stamp); }}
  .top {{ display: flex; justify-content: space-between; align-items: flex-end; gap: 16px; padding: 18px 22px 12px; }}
  .kicker {{ margin: 0 0 4px; color: var(--stamp); font-size: 0.78rem; letter-spacing: 0.14em; text-transform: uppercase; }}
  .langs {{ display: flex; gap: 6px; }}
  .langs a {{ border: 1px solid var(--line); color: var(--ink); padding: 6px 10px; text-decoration: none; background: var(--sheet); }}
  .langs a.on {{ background: var(--ink); color: var(--paper); border-color: var(--ink); }}
  .stage {{ position: relative; background: #111; margin: 0 22px; border-radius: 18px; overflow: hidden; min-height: 68vh; }}
  .stage img {{ display: block; width: 100%; height: 68vh; object-fit: cover; background: #111; }}
  .overlay {{
    position: absolute; left: 14px; right: 14px; bottom: 14px;
    display: flex; flex-wrap: wrap; gap: 8px;
  }}
  .chip {{ background: rgba(244,239,230,0.94); color: var(--ink); border-radius: 999px; padding: 8px 14px; font-size: 0.95rem; }}
  .chip strong {{ font-size: 1.05rem; }}
  .live {{ display: inline-flex; align-items: center; gap: 8px; }}
  .live i {{ width: 9px; height: 9px; border-radius: 50%; background: var(--live); display: inline-block; }}
  main {{ max-width: 760px; margin: 0 auto; padding: 22px; }}
  form.order, .gallery, .bot-cta, footer {{ background: var(--sheet); border: 1px solid var(--line); border-radius: 16px; padding: 18px; margin: 14px 0; }}
  .card form {{ margin: 0; }}
  label {{ display: block; margin: 14px 0 6px; font-weight: 560; }}
  input, textarea, select {{ width: 100%; box-sizing: border-box; padding: 12px; border: 1px solid var(--line); border-radius: 10px; background: #fff; color: var(--ink); font: inherit; }}
  button {{ margin-top: 16px; margin-right: 8px; border: 0; border-radius: 999px; padding: 12px 18px; background: var(--ink); color: var(--paper); font: inherit; font-weight: 560; cursor: pointer; }}
  button.secondary {{ background: transparent; color: var(--ink); border: 1px solid var(--line); }}
  .notice {{ color: var(--stamp); }}
  .muted, .fine {{ color: #5e564c; font-size: 0.92rem; }}
  .quote {{ margin: 14px 0; }}
  .quote .row, .quote .total {{ display: flex; justify-content: space-between; gap: 12px; margin: 8px 0 0; }}
  .quote .total {{ border-top: 1px solid var(--line); padding-top: 8px; font-size: 1.15rem; }}
  .actions {{ margin: 12px 0 0; }}
  .cards {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(220px, 1fr)); gap: 14px; }}
  .card {{ border: 1px solid var(--line); border-radius: 12px; padding: 10px; background: #fff; }}
  .card img {{ width: 100%; height: 180px; object-fit: cover; border-radius: 8px; background: #111; display: block; }}
  dialog {{ border: 1px solid var(--line); border-radius: 16px; padding: 18px; max-width: 480px; background: var(--sheet); color: var(--ink); }}
  dialog::backdrop {{ background: rgba(28,25,21,0.45); }}
  @media (max-width: 700px) {{
    .stage, .stage img {{ min-height: 52vh; height: 52vh; }}
    .stage {{ margin: 0 10px; }}
    main {{ padding: 12px; }}
    h1 {{ font-size: 1.7rem; }}
  }}
</style>
</head>
<body>
<header class="top">
  <div>
    <p class="kicker">Live</p>
    <h1>{name}</h1>
    <p>{html.escape(t(lang, "tagline"))}</p>
  </div>
  <nav class="langs">
    <a href="?lang=en" class="{'on' if lang == 'en' else ''}">EN</a>
    <a href="?lang=lt" class="{'on' if lang == 'lt' else ''}">LT</a>
    <a href="?lang=ru" class="{'on' if lang == 'ru' else ''}">RU</a>
  </nav>
</header>
<div class="stage">
  <img id="stream" alt="{html.escape(t(lang, "table_alt"))}" src="/webcam/stream">
  <div class="overlay" id="status-overlay">
    <span class="chip live"><i></i><strong id="st-state">{overlay}</strong> <span id="st-progress">{progress}%</span></span>
    <span class="chip">{html.escape(t(lang, "in_queue"))} <strong id="q-count">{queue_count}</strong></span>
    <span class="chip">{html.escape(t(lang, "until_done"))} <strong id="q-wait">{queue_wait}</strong></span>
  </div>
</div>
<main>
<div class="actions">{want_btn}</div>
{gallery}
<form class="order" method="post" action="/order" enctype="multipart/form-data">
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
{_bot_block(lang)}
<footer>
  <p class="muted">{html.escape(t(lang, "donate"))} <a href="https://revolut.me/smokier">Revolut</a> · <a href="https://paypal.me/Rubasheuski">PayPal</a>. {html.escape(t(lang, "donate_note"))}</p>
</footer>
</main>
<dialog id="want-dialog">
  <form class="order" method="post" action="/want-same">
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
        tg.setHeaderColor("#f4efe6");
        tg.setBackgroundColor("#f4efe6");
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
        body += "<p class='row'><span>" + esc(line.name) + "</span><b>" + esc(line.amount || "") + "</b></p>";
        if (line.detail) body += "<p class='fine'>" + esc(line.detail) + "</p>";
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