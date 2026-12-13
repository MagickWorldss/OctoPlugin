"""Тарифы Лавки: объём модели, три строки цены и звёзды.

Живые настройки попадают только в новый заказ. Пересчёт по нарезке
берёт ставки, уже записанные в этом заказе, и больше ничего.
"""

import os
import re
import struct
import zipfile
from decimal import Decimal, ROUND_CEILING
from io import BytesIO
from xml.etree import ElementTree

DEFAULT_FILL_FACTOR = 0.20
DEFAULT_EURO_PER_GRAM = 0.05
# Eurostat nrg_pc_204, Литва, полоса DC, 2026-S1, все налоги: 0,2162 €/кВт⋅ч.
# Ender-3 V3 SE в среднем около 110 Вт на печати PLA, это 0,11 кВт.
# Работа за час = электричество + 1 €. Пока нет часов нарезки, та же ставка
# размазывается на 12 г/ч — это оценка очереди, не измеренный расход пластика.
ELECTRICITY_EUR_PER_KWH = 0.2162
PRINTER_KW = 0.110
LABOR_MARKUP_EUR_PER_HOUR = 1.0
GRAMS_PER_HOUR_ESTIMATE = 12.0
DEFAULT_LABOR_PER_HOUR = round(ELECTRICITY_EUR_PER_KWH * PRINTER_KW + LABOR_MARKUP_EUR_PER_HOUR, 4)
DEFAULT_LABOR_PER_GRAM = round(DEFAULT_LABOR_PER_HOUR / GRAMS_PER_HOUR_ESTIMATE, 4)
DEFAULT_MINIMUM_EUR = 0.0
# Пакет в приложении Telegram: 100 звёзд = 2,29 €. Отдельного API курса нет.
OFFICIAL_STARS_PER_PACK = 100
OFFICIAL_PACK_EUR = 2.29
DEFAULT_EURO_PER_STAR = round(OFFICIAL_PACK_EUR / OFFICIAL_STARS_PER_PACK, 4)

DEFAULT_SPOOLS_TEXT = "\n".join(
    [
        "PLA — белый",
        "PLA — чёрный",
        "PLA — серый",
        "PLA — красный",
        "PLA — синий",
        "PETG — белый",
        "PETG — чёрный",
        "PETG — серый",
        "PETG — красный",
        "PETG — синий",
    ]
)

DEFAULT_SHIPPING_TEXT = "\n".join(
    [
        "pickup | 0 | Самовывоз в Вильнюсе | забрать у мастерской",
        "lp_xs | 2.05 | LP Express, постамат XS |",
        "lp_s | 2.55 | LP Express, постамат S |",
        "lp_m | 3.60 | LP Express, постамат M |",
        "lp_l | 4.55 | LP Express, постамат L |",
        "lp_xl | 6.95 | LP Express, постамат XL |",
        "lp_door_m | 8.99 | LP Express до двери, XS–M |",
        "lp_door_l | 10.99 | LP Express до двери, L |",
        "lp_door_xl | 12.99 | LP Express до двери, XL |",
    ]
)

_DENSITY = (
    ("petg", 1.27),
    ("pla", 1.24),
)


def parse_number(value, default=None):
    if value is None:
        return default
    text = str(value).strip().replace(" ", "").replace(",", ".")
    if not text:
        return default
    try:
        return float(text)
    except ValueError:
        return default


def normalize_rate(key, value):
    defaults = {
        "fill_factor": DEFAULT_FILL_FACTOR,
        "euro_per_gram": DEFAULT_EURO_PER_GRAM,
        "labor_per_gram": DEFAULT_LABOR_PER_GRAM,
        "labor_per_hour": DEFAULT_LABOR_PER_HOUR,
        "minimum_eur": DEFAULT_MINIMUM_EUR,
        "euro_per_star": DEFAULT_EURO_PER_STAR,
    }
    number = parse_number(value, defaults.get(key, 0.0))
    if number is None or number < 0:
        number = defaults.get(key, 0.0)
    if key == "fill_factor":
        if number > 1 and number <= 100:
            number = number / 100.0
        number = min(number, 1.0)
    else:
        number = min(number, 100000.0)
    digits = 4 if key != "minimum_eur" else 2
    return round(number, digits)


def normalize_rates(raw):
    raw = raw or {}
    return {
        "fill_factor": normalize_rate("fill_factor", raw.get("fill_factor")),
        "euro_per_gram": normalize_rate("euro_per_gram", raw.get("euro_per_gram")),
        "labor_per_gram": normalize_rate("labor_per_gram", raw.get("labor_per_gram")),
        "labor_per_hour": normalize_rate("labor_per_hour", raw.get("labor_per_hour")),
        "minimum_eur": normalize_rate("minimum_eur", raw.get("minimum_eur")),
        "euro_per_star": normalize_rate("euro_per_star", raw.get("euro_per_star")),
    }


def density_for_name(name):
    folded = str(name or "").casefold()
    for token, density in _DENSITY:
        if token in folded:
            return density
    return 1.24


def parse_spool_lines(text, default_euro_per_gram):
    source = (text or "").strip() or DEFAULT_SPOOLS_TEXT
    default_euro = normalize_rate("euro_per_gram", default_euro_per_gram)
    items = []
    seen = set()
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
        parts = [part.strip() for part in line.split("|")]
        name = parts[0][:80]
        if not name:
            continue
        key = name.casefold()
        if key in seen:
            continue
        seen.add(key)
        euro = parse_number(parts[1], None) if len(parts) >= 2 and parts[1] else None
        density = parse_number(parts[2], None) if len(parts) >= 3 and parts[2] else None
        if euro is None or euro < 0:
            euro = default_euro
        else:
            euro = round(min(euro, 100000.0), 4)
        if density is None or density <= 0:
            density = density_for_name(name)
        else:
            density = round(min(density, 30.0), 4)
        items.append(
            {
                "name": name,
                "euro_per_gram": euro,
                "density": density,
                "in_stock": in_stock,
            }
        )
    return items


def parse_shipping_lines(text, blank_means_default=True):
    raw_text = text if text is not None else ""
    if not str(raw_text).strip():
        if not blank_means_default:
            return []
        raw_text = DEFAULT_SHIPPING_TEXT
    items = []
    seen = set()
    for raw in str(raw_text).splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = [part.strip() for part in line.split("|")]
        if len(parts) < 3:
            continue
        code = re.sub(r"[^a-z0-9_]+", "", parts[0].lower())[:32]
        euros = parse_number(parts[1], None)
        title = parts[2][:80]
        if not code or code in seen or euros is None or euros < 0 or not title:
            continue
        seen.add(code)
        hint = parts[3][:160] if len(parts) > 3 else ""
        items.append(
            {
                "code": code,
                "euros": round(min(euros, 100000.0), 2),
                "title": title,
                "hint": hint,
            }
        )
    return items


def _tet(v1, v2, v3):
    return (
        v1[0] * (v2[1] * v3[2] - v2[2] * v3[1])
        + v1[1] * (v2[2] * v3[0] - v2[0] * v3[2])
        + v1[2] * (v2[0] * v3[1] - v2[1] * v3[0])
    ) / 6.0


def _volume_cm3_from_mm3(mm3):
    cm3 = abs(mm3) / 1000.0
    if cm3 > 1e8:
        return None
    return cm3


def stl_volume_cm3(data):
    if not data or len(data) < 15:
        return None
    binary = _binary_stl_volume_mm3(data)
    if binary is not None:
        return _volume_cm3_from_mm3(binary)
    if data.lstrip()[:5].lower() == b"solid" or b"facet" in data[:2000].lower():
        ascii_mm3 = _ascii_stl_volume_mm3(data)
        if ascii_mm3 is not None:
            return _volume_cm3_from_mm3(ascii_mm3)
    return None


def _binary_stl_volume_mm3(data):
    if len(data) < 84:
        return None
    count = struct.unpack_from("<I", data, 80)[0]
    if count <= 0 or count > 20_000_000:
        return None
    expected = 84 + count * 50
    if len(data) < expected:
        return None
    extra = len(data) - expected
    starts_solid = data[:5].lower() == b"solid"
    if starts_solid and extra != 0:
        return None
    if not starts_solid and extra > 1024:
        return None
    volume = 0.0
    offset = 84
    for _ in range(count):
        nums = struct.unpack_from("<9f", data, offset + 12)
        volume += _tet(nums[0:3], nums[3:6], nums[6:9])
        offset += 50
    return volume


_VERTEX_RE = re.compile(
    br"vertex\s+([-+0-9.eE]+)\s+([-+0-9.eE]+)\s+([-+0-9.eE]+)",
    re.IGNORECASE,
)


def _ascii_stl_volume_mm3(data):
    found = _VERTEX_RE.findall(data)
    if len(found) < 3 or len(found) % 3 != 0:
        return None
    volume = 0.0
    for index in range(0, len(found), 3):
        try:
            tri = [tuple(float(part) for part in found[index + offset]) for offset in range(3)]
        except ValueError:
            return None
        volume += _tet(tri[0], tri[1], tri[2])
    return volume


def _transform_det(text):
    if not text or not str(text).strip():
        return 1.0
    try:
        nums = [float(part) for part in str(text).replace(",", " ").split()]
    except ValueError:
        return None
    if len(nums) != 12:
        return None
    a, b, c, _d, e, f, g, _h, i, j, k, _l = nums
    return a * (f * k - g * j) - b * (e * k - g * i) + c * (e * j - f * i)


def threemf_volume_cm3(data):
    if not data:
        return None
    try:
        with zipfile.ZipFile(BytesIO(data)) as archive:
            names = [name for name in archive.namelist() if name.lower().endswith(".model")]
            if not names:
                return None
            names.sort(key=lambda name: (0 if name.lower().endswith("3dmodel.model") else 1, name))
            info = archive.getinfo(names[0])
            if info.file_size > 40 * 1024 * 1024:
                return None
            root = ElementTree.fromstring(archive.read(names[0]))
    except (OSError, zipfile.BadZipFile, ElementTree.ParseError, KeyError):
        return None
    ns = ""
    if root.tag.startswith("{"):
        ns = root.tag.split("}", 1)[0] + "}"
    unit = (root.attrib.get("unit") or "millimeter").lower()
    scale = {
        "micron": 0.001,
        "millimeter": 1.0,
        "centimeter": 10.0,
        "inch": 25.4,
        "foot": 304.8,
        "meter": 1000.0,
    }.get(unit)
    if scale is None:
        return None
    objects = {}
    for obj in root.iter(ns + "object"):
        oid = obj.attrib.get("id")
        if oid:
            objects[oid] = obj
    if not objects:
        return None

    def mesh_mm3(obj):
        mesh = None
        for child in list(obj):
            if child.tag == ns + "mesh":
                mesh = child
                break
        if mesh is None:
            return None
        vertices = []
        for vertex in mesh.iter(ns + "vertex"):
            try:
                vertices.append(
                    (float(vertex.attrib["x"]), float(vertex.attrib["y"]), float(vertex.attrib["z"]))
                )
            except (KeyError, ValueError):
                return None
        if not vertices:
            return None
        volume = 0.0
        triangles = 0
        for triangle in mesh.iter(ns + "triangle"):
            try:
                i1 = int(triangle.attrib["v1"])
                i2 = int(triangle.attrib["v2"])
                i3 = int(triangle.attrib["v3"])
                volume += _tet(vertices[i1], vertices[i2], vertices[i3])
                triangles += 1
            except (KeyError, ValueError, IndexError):
                return None
        if triangles <= 0:
            return None
        return volume

    cache = {}

    def object_mm3(oid, stack):
        if oid in cache:
            return cache[oid]
        if oid in stack or oid not in objects:
            return None
        obj = objects[oid]
        mesh_volume = mesh_mm3(obj)
        components = [node for node in obj.iter(ns + "component")]
        if mesh_volume is not None and not components:
            cache[oid] = mesh_volume
            return mesh_volume
        if not components:
            return None
        total = 0.0
        stack.add(oid)
        try:
            for component in components:
                child = component.attrib.get("objectid")
                child_volume = object_mm3(child, stack)
                det = _transform_det(component.attrib.get("transform"))
                if child_volume is None or det is None:
                    return None
                total += child_volume * abs(det)
        finally:
            stack.discard(oid)
        if mesh_volume is not None:
            total += mesh_volume
        cache[oid] = total
        return total

    build = None
    for node in root.iter(ns + "build"):
        build = node
        break
    if build is None:
        return None
    total = 0.0
    items = 0
    for item in list(build):
        if item.tag != ns + "item":
            continue
        oid = item.attrib.get("objectid")
        volume = object_mm3(oid, set())
        det = _transform_det(item.attrib.get("transform"))
        if volume is None or det is None:
            return None
        total += volume * abs(det)
        items += 1
    if items <= 0:
        return None
    return _volume_cm3_from_mm3(total * (scale ** 3))


def model_volume_cm3(filename, payload):
    ext = os.path.splitext(filename or "")[1].lower()
    if ext == ".stl":
        return stl_volume_cm3(payload or b"")
    if ext == ".3mf":
        return threemf_volume_cm3(payload or b"")
    return None


_GRAMS_RE = re.compile(r"filament used \[g\]\s*=\s*([0-9]+(?:[.,][0-9]+)?)", re.IGNORECASE)
_TIME_CURA_RE = re.compile(r"(?m)^;TIME:([0-9]+)\s*$")
_TIME_NORMAL_RE = re.compile(
    r"estimated printing time \(normal mode\)\s*=\s*([^\r\n]+)",
    re.IGNORECASE,
)
_TIME_GENERIC_RE = re.compile(
    r"estimated printing time(?: \([^)]+\))?\s*=\s*([^\r\n]+)",
    re.IGNORECASE,
)
_DURATION_RE = re.compile(
    r"(?:(\d+)\s*d)?\s*(?:(\d+)\s*h)?\s*(?:(\d+)\s*m)?\s*(?:(\d+)\s*s)?",
    re.IGNORECASE,
)


def _duration_hours(text):
    match = _DURATION_RE.search(str(text or "").strip())
    if not match or not any(match.groups()):
        return None
    days, hours, minutes, seconds = [int(part or 0) for part in match.groups()]
    total = days * 86400 + hours * 3600 + minutes * 60 + seconds
    if total <= 0:
        return None
    return total / 3600.0


def gcode_grams_hours_from_bytes(data):
    if not data:
        return None, None
    if len(data) > 200000:
        sample = data[:100000] + b"\n" + data[-100000:]
    else:
        sample = data
    text = sample.decode("utf-8", errors="ignore")
    grams_found = []
    for raw in _GRAMS_RE.findall(text):
        number = parse_number(raw, None)
        if number is not None and number > 0:
            grams_found.append(number)
    grams = sum(grams_found) if grams_found else None
    hours = None
    cura = _TIME_CURA_RE.search(text)
    if cura:
        seconds = int(cura.group(1))
        if seconds > 0:
            hours = seconds / 3600.0
    if hours is None:
        normal = _TIME_NORMAL_RE.search(text)
        if normal:
            hours = _duration_hours(normal.group(1))
    if hours is None:
        generic = _TIME_GENERIC_RE.search(text)
        if generic:
            hours = _duration_hours(generic.group(1))
    return grams, hours


def gcode_grams_hours_from_path(path):
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as handle:
            if size <= 200000:
                data = handle.read()
            else:
                head = handle.read(100000)
                handle.seek(max(0, size - 100000))
                tail = handle.read(100000)
                data = head + b"\n" + tail
    except OSError:
        return None, None
    return gcode_grams_hours_from_bytes(data)


def stars_for_total(total, euro_per_star):
    if total is None:
        return 0
    try:
        amount = Decimal(str(round(float(total), 2)))
        rate = Decimal(str(euro_per_star))
    except (ArithmeticError, TypeError, ValueError):
        return 0
    if rate <= 0 or amount <= 0:
        return 0
    stars = (amount / rate).to_integral_value(rounding=ROUND_CEILING)
    if stars > 1_000_000:
        return 0
    return int(stars)


def _money(value):
    return round(float(value) + 0.0, 2)


def build_estimate(volume_cm3, spool, shipping, rates):
    rates = normalize_rates(rates)
    known = volume_cm3 is not None
    fields = {
        "euro_per_gram": round(float(spool["euro_per_gram"]), 4),
        "density": round(float(spool["density"]), 4),
        "fill_factor": rates["fill_factor"],
        "labor_per_gram": rates["labor_per_gram"],
        "labor_per_hour": rates["labor_per_hour"],
        "euro_per_star": rates["euro_per_star"],
        "minimum_eur": rates["minimum_eur"],
        "shipping_eur": _money(shipping["euros"]),
        "shipping_label": shipping["title"],
        "shipping_code": shipping["code"],
        "pricing_mode": "estimate",
        "pricing_label": "оценка",
        "volume_known": known,
        "volume_cm3": round(float(volume_cm3), 3) if known else None,
        "minimum_applied": False,
        "grams_exact": None,
        "hours": None,
    }
    if not known:
        fields.update(
            {
                "grams_estimate": None,
                "plastic_eur": None,
                "labor_eur": None,
                "total_eur": None,
                "stars": 0,
            }
        )
        return fields
    grams = float(volume_cm3) * float(spool["density"]) * float(rates["fill_factor"])
    plastic = _money(grams * float(spool["euro_per_gram"]))
    labor = _money(grams * float(rates["labor_per_gram"]))
    base = _money(plastic + labor)
    minimum = float(rates["minimum_eur"])
    applied = minimum > 0 and base < minimum
    total = _money((minimum if applied else base) + float(shipping["euros"]))
    fields.update(
        {
            "grams_estimate": round(grams, 3),
            "plastic_eur": plastic,
            "labor_eur": labor,
            "total_eur": total,
            "stars": stars_for_total(total, rates["euro_per_star"]),
            "minimum_applied": applied,
        }
    )
    return fields


def exact_from_stored(order, grams, hours):
    """Новые поля заказа по нарезке. None — цену не трогаем."""
    order = order or {}
    if order.get("pricing_mode") == "exact":
        return None
    if order.get("paid_at") or order.get("status") in ("cancelled", "shipped"):
        return None
    if "euro_per_gram" not in order or "labor_per_hour" not in order or "shipping_eur" not in order:
        return None
    try:
        grams = float(grams)
        hours = float(hours)
        euro_per_gram = float(order["euro_per_gram"])
        labor_per_hour = float(order["labor_per_hour"])
        shipping = float(order["shipping_eur"])
        minimum = float(order.get("minimum_eur") or 0)
        euro_per_star = float(order.get("euro_per_star") or 0)
    except (TypeError, ValueError):
        return None
    if grams <= 0 or hours <= 0 or euro_per_gram < 0 or labor_per_hour < 0 or shipping < 0:
        return None
    plastic = _money(grams * euro_per_gram)
    labor = _money(hours * labor_per_hour)
    base = _money(plastic + labor)
    applied = minimum > 0 and base < minimum
    total = _money((minimum if applied else base) + shipping)
    return {
        "grams_exact": round(grams, 3),
        "hours": round(hours, 4),
        "plastic_eur": plastic,
        "labor_eur": labor,
        "total_eur": total,
        "stars": stars_for_total(total, euro_per_star),
        "pricing_mode": "exact",
        "pricing_label": "точно по нарезке",
        "minimum_applied": applied,
    }


def _eur(value):
    if value is None:
        return "—"
    return "%.2f €" % float(value)


def _trim(value, digits):
    text = ("%." + str(digits) + "f") % float(value)
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def stars_skip_reason(order):
    order = order or {}
    try:
        stars = int(order.get("stars") or 0)
    except (TypeError, ValueError):
        stars = 0
    if stars >= 1:
        return ""
    try:
        rate = float(order.get("euro_per_star") or 0)
    except (TypeError, ValueError):
        rate = 0.0
    if rate <= 0 or "euro_per_star" not in order:
        return "Курс звезды не задан, счёт не отправляю."
    if order.get("pricing_mode") != "exact" and not order.get("volume_known", True):
        return "Объём не посчитан, сумму в звёздах не называю и счёт не отправляю."
    return "Сумма в звёздах равна нулю, счёт не отправляю."


def customer_quote(order):
    order = order or {}
    if "pricing_mode" not in order or "shipping_eur" not in order:
        return None
    exact = order.get("pricing_mode") == "exact"
    label = "точно по нарезке" if exact else "оценка"
    shipping_detail = "%s = %s" % (order.get("shipping_label") or "тариф", _eur(order.get("shipping_eur")))
    if order.get("plastic_eur") is None or (not exact and not order.get("volume_known", False)):
        lines = [
            {"name": "Пластик", "detail": "объём не посчитан, граммы не выдуманы"},
            {"name": "Работа", "detail": "нет граммов, ставку за работу не к чему применить"},
            {"name": "Доставка", "detail": shipping_detail},
        ]
        words = (
            "Оценка. Объём модели не посчитан, поэтому пластик и работу не складываю. "
            "Доставка — выбранный тариф, он записан в заказ."
        )
        total = None
        stars = 0
    elif exact:
        lines = [
            {
                "name": "Пластик",
                "detail": "граммы нарезки × евро за грамм катушки = %s г × %s €/г = %s"
                % (_trim(order.get("grams_exact") or 0, 3), _trim(order.get("euro_per_gram") or 0, 4), _eur(order.get("plastic_eur"))),
            },
            {
                "name": "Работа",
                "detail": "часы нарезки × ставка за час = %s ч × %s €/ч = %s"
                % (_trim(order.get("hours") or 0, 3), _trim(order.get("labor_per_hour") or 0, 4), _eur(order.get("labor_eur"))),
            },
            {"name": "Доставка", "detail": shipping_detail},
        ]
        words = (
            "Точно по нарезке. Пластик — граммы файла, умноженные на евро за грамм, "
            "записанные в заказ. Работа — часы нарезки, умноженные на ставку за час из заказа. "
            "Цена изделия — пластик плюс работа, без доставки. Доставка прибавляется в итоге."
        )
        total = order.get("total_eur")
        stars = int(order.get("stars") or 0)
    else:
        lines = [
            {
                "name": "Пластик",
                "detail": "объём × плотность × заполнение × евро за грамм = %s см³ × %s × %s × %s €/г = %s"
                % (
                    _trim(order.get("volume_cm3") or 0, 3),
                    _trim(order.get("density") or 0, 3),
                    _trim(order.get("fill_factor") or 0, 3),
                    _trim(order.get("euro_per_gram") or 0, 4),
                    _eur(order.get("plastic_eur")),
                ),
            },
            {
                "name": "Работа",
                "detail": "оценка граммов × ставка за грамм = %s г × %s €/г = %s"
                % (
                    _trim(order.get("grams_estimate") or 0, 3),
                    _trim(order.get("labor_per_gram") or 0, 4),
                    _eur(order.get("labor_eur")),
                ),
            },
            {"name": "Доставка", "detail": shipping_detail},
        ]
        words = (
            "Оценка. Пластик — объём в см³, умноженный на плотность, на заполнение и на евро за грамм выбранной катушки. "
            "Заполнение не учитывает поддержки. Работа — оценка граммов, умноженная на ставку за грамм: "
            "это электричество плюс 1 € за час, размазанные на 12 г/ч, пока нарезка не дала настоящие часы. "
            "Цена изделия — пластик плюс работа, без доставки. Доставка прибавляется в итоге."
        )
        total = order.get("total_eur")
        stars = int(order.get("stars") or 0)
    if order.get("minimum_applied") and total is not None:
        words += " Пластик и работа меньше минимума, в итог взят минимум заказа %s, затем доставка." % _eur(
            order.get("minimum_eur")
        )
    try:
        rate = float(order.get("euro_per_star") or 0)
    except (TypeError, ValueError):
        rate = 0.0
    if rate > 0 and total is not None:
        words += " Звёзды — округление вверх от итого в евро, делённого на %s € за звезду." % _trim(rate, 4)
    elif rate <= 0:
        words += " Курс звезды не задан, в звёздах сумма не называется."
    item = None
    try:
        if order.get("plastic_eur") is not None and order.get("labor_eur") is not None:
            item = _money(float(order.get("plastic_eur") or 0) + float(order.get("labor_eur") or 0))
    except (TypeError, ValueError):
        item = None
    return {
        "label": label,
        "lines": lines,
        "item_eur": item,
        "total_eur": total,
        "stars": stars,
        "words": " ".join(words.split()),
        "euro_per_star": rate,
    }


def customer_plain(order):
    quote = customer_quote(order)
    if not quote:
        return ""
    rows = [quote["label"]]
    for line in quote["lines"]:
        rows.append("%s: %s" % (line["name"], line["detail"]))
    if quote.get("item_eur") is not None:
        rows.append("Изделие без доставки: %s" % _eur(quote["item_eur"]))
    if quote.get("total_eur") is None:
        rows.append("Итого с доставкой: нет, объём не посчитан")
    else:
        rows.append("Итого с доставкой: %s" % _eur(quote["total_eur"]))
    if quote.get("stars"):
        rows.append("Звёзды: %s" % quote["stars"])
    else:
        rows.append(stars_skip_reason(order) or "Звёзды: 0")
    rows.append(quote["words"])
    return "\n".join(rows)


def owner_price_text(order):
    if not order or "pricing_mode" not in order:
        return ""
    return customer_plain(order)
