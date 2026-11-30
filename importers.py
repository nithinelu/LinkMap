"""Build LinkMap documents from other files.

    import_vsdx(path)        Visio drawing (.vsdx): pages, shapes (incl. stencil masters, groups and
                             embedded pictures), text, colours; loose line segments are chained and
                             attached to the boxes they touch so they become real links.
    import_table(path)       Device list / BOQ (Excel .xlsx/.xlsm or .csv): devices by name, type, part
                             number or description, quantities, IPs, sites; optional Links sheet; tiered
                             auto-layout with optional automatic links between tiers.

Both return (doc, report) where report is a short list of human-readable notes.
"""
import base64
import csv
import io
import math
import os
import re
import zipfile
import xml.etree.ElementTree as ET

import diagram_model as dm
from stencils import STENCILS

DPI = 96.0
V = "{http://schemas.microsoft.com/office/visio/2012/main}"
R_ID = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"


# =========================================================================== device recognition
# (pattern, stencil kind, tier).  Tiers lay out top to bottom; the first match wins.
DEVICE_RULES = [
    (r"\b(internet|isp|wan\b|mpls|dia\b|broadband|circuit|cloud)", "internet", 0),
    (r"\b(fortigate|fg-?\d|fpr\d|fpr-|firepower|asa\s?\d|asa5|palo ?alto|pa-\d|checkpoint|sophos|firewall|fw\b|fw-|utm)", "firewall", 2),
    (r"\b(isr\s?\d|isr4|c11\d\d|c8[0-9]{3}|asr\s?\d|asr-|cisco ?8\d{2}\b|vedge|sd-?wan|router|rtr\b|rtr-|edge router|ce router|ncs ?5)", "router", 1),
    (r"\b(c9800|air-ct|wlc|wireless (lan )?controller|ct55\d\d|fortiwlc|mobility controller)", "wlc", 4),
    (r"\b(c96\d\d|c95\d\d|c9500|c9600|n9k-c95|n7k|nexus ?7|nexus ?95|core|spine|ws-c68|c68\d\d|c65\d\d)", "l3switch", 3),
    (r"\b(c94\d\d|c9400|distribution|dist\b|dist-|aggregation|agg\b|fs-3\d\d\d|fs-1024|mclag)", "l3switch", 4),
    (r"\b(c93\d\d|c92\d\d|c91\d\dl|c1000|c1200|c1300|ws-c\d|n9k|n3k|nexus|fs-\d|fortiswitch|switch|sw\b|sw-|tor\b|tor-|leaf|access|ie-?\d|ie3\d|cbs\d|sg\d|sf\d|ms\d{2,3}\b|catalyst)", "switch", 5),
    (r"\b(load ?balancer|f5\b|big-?ip|netscaler|citrix adc|a10)", "loadbal", 4),
    (r"\b(c91\d\dax|c91\d\d|air-ap|air-cap|cw91|cw9\d|mr\d\d|fap-|fortiap|access ?point|\bap\b|ap-\d|aironet)", "ap", 6),
    (r"\b(cucm|call ?manager|expressway|cms\b|unity|uccx|cuc\b|ucm\b|webex|collaboration server|cube\b|isr.*voice|vg\d{3}|vg-|ata\d)", "ucserver", 6),
    (r"\b(nas\b|san\b|storage|netapp|pure ?storage|mds ?9|ds-c9|hx(af)?\d|hyperflex)", "storage", 6),
    (r"\b(ucs|ucsc|ucsx|server|esxi|vmware|host\b|hypervisor|vm\b|domain controller|dc\b|dns|dhcp|ise\b|snsd?-|dnac|dna center|prime)", "server", 6),
    (r"\b(cp-\d|ip phone|desk ?phone|\bphone|8845|8865|7841|7821|8851|8861|6871|9861|dect)", "ipphone", 7),
    (r"\b(cs-|room ?kit|room ?bar|board ?pro|webex board|desk pro|codec|video|telepresence|sx\d\d|mx\d{3}|ttc\d)", "video", 7),
    (r"\b(printer|mfp)", "printer", 7),
    (r"\b(cctv|camera|ip cam|nvr)", "camera", 7),
    (r"\b(laptop|notebook)", "laptop", 7),
    (r"\b(pc\b|desktop|workstation|thin client|endpoint|user)", "pc", 7),
]
# BOQ lines that are not devices on a diagram: judged by part number first ...
PN_ACCESSORY = re.compile(
    r"(^con-|^cab-|^pwr-|^fc-?\d|^lic|-lic\b|^l-|^sl-|^e3n|^dna|sfp|qsfp|glc-|cfp|xfp|^stack|"
    r"-nm-|^nm-|^mnt|-rmk|-rack|-fan|^fan|-acc|^acc|^ant|-ant|^air-ant|^air-pwr|^air-ap-brkt|^sm-|^svc|"
    r"^fs-sw-lic|^fp-|^fs-lic|^sp-|^cbl|^usb|-psu|^psu|^spare|^scc|^fsr-)", re.I)
# ... and by description only when the part number is not a recognised device (a switch's description
# can mention its power supply or network module)
DESC_ACCESSORY = re.compile(
    r"(licen[cs]e|subscription|smart ?net|\bsntc\b|support|warranty|maintenance|network module|uplink module|"
    r"transceiver|optic|\bsfp|power cord|\bcable|patch cord|rack ?mount|bracket|fan tray|\bspare\b|"
    r"installation|implementation|professional services|training|shipping|freight|software)", re.I)
TIER_NAMES = ["WAN / Internet", "Routers", "Firewalls", "Core", "Distribution", "Access", "Servers & APs", "Endpoints"]


def classify(text):
    """(stencil kind, tier) for free text such as a name, part number or description; None if unknown."""
    t = " " + (text or "").lower() + " "
    for pat, kind, tier in DEVICE_RULES:
        if re.search(pat, t):
            return kind, tier
    return None


# =========================================================================== table import
COLS = {
    "name": ("hostname", "device name", "name", "device", "node", "label"),
    "type": ("device type", "type", "role", "category", "function", "layer", "tier"),
    "model": ("part number", "part no", "part #", "pn", "sku", "model", "product number", "product", "item"),
    "desc": ("description", "product description", "desc", "details"),
    "qty": ("qty", "quantity", "count", "units", "no. of units", "no of units", "nos", "number"),
    "ip": ("ip address", "ip", "mgmt ip", "management ip", "address"),
    "serial": ("serial", "serial no", "serial number", "s/n", "sn"),
    "site": ("page", "site", "location", "building", "floor", "zone"),
    "notes": ("notes", "remarks", "comment", "comments"),
}
LINK_COLS = {
    "a": ("from device", "from", "source", "device a", "a end", "a-end", "local device", "src"),
    "pa": ("from interface", "from port", "source port", "port a", "a port", "local port", "local interface"),
    "b": ("to device", "to", "destination", "device b", "b end", "b-end", "remote device", "neighbor", "dst"),
    "pb": ("to interface", "to port", "destination port", "port b", "b port", "remote port", "remote interface"),
    "label": ("link label", "label", "link", "speed", "media", "description"),
}
MAX_EXPAND = 8      # quantities above this become one "x N" node


def _read_rows(path):
    """{sheet name: [rows]} from .xlsx/.xlsm/.csv (rows are lists of strings)."""
    ext = os.path.splitext(path)[1].lower()
    if ext in (".csv", ".txt"):
        raw = open(path, "rb").read()
        for enc in ("utf-8-sig", "cp1252", "latin-1"):
            try:
                text = raw.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        dialect = csv.Sniffer().sniff(text[:4000], delimiters=",;\t") if text.strip() else csv.excel
        rows = [[(c or "").strip() for c in r] for r in csv.reader(io.StringIO(text), dialect)]
        return {os.path.splitext(os.path.basename(path))[0]: rows}
    from openpyxl import load_workbook
    wb = load_workbook(path, read_only=True, data_only=True)
    out = {}
    for ws in wb.worksheets:
        rows = []
        for r in ws.iter_rows(values_only=True):
            rows.append(["" if v is None else (str(int(v)) if isinstance(v, float) and v.is_integer() else str(v)).strip()
                         for v in r])
        out[ws.title] = rows
    wb.close()
    return out


def _find_header(rows, spec, need):
    """(header row index, {field: column}) for the first row that names at least `need` known columns."""
    best = (None, {})
    for i, row in enumerate(rows[:30]):
        cells = [c.lower().strip().rstrip(":") for c in row]
        found = {}
        for field, names in spec.items():
            for j, c in enumerate(cells):
                if c and j not in found.values() and (c in names or any(c.startswith(n + " ") for n in names)):
                    found[field] = j
                    break
        if len(found) > len(best[1]):
            best = (i, found)
    return best if len(best[1]) >= need else (None, {})


def _num(v, default=1):
    try:
        return max(0, int(float(str(v).replace(",", "").strip())))
    except ValueError:
        return default


def import_table(path, auto_links=True):
    sheets = _read_rows(path)
    report = []
    devices = []          # dicts: name, kind, tier, model, ip, serial, site, notes, qty
    links = []            # (site, a, pa, b, pb, label)
    skipped = []
    for title, rows in sheets.items():
        hi, cols = _find_header(rows, LINK_COLS, 2)
        if hi is not None and "a" in cols and "b" in cols:
            g = lambda r, f: r[cols[f]] if f in cols and cols[f] < len(r) else ""
            site_col = next((j for j, c in enumerate(rows[hi]) if c.lower() in ("page", "site")), None)
            for r in rows[hi + 1:]:
                if g(r, "a") and g(r, "b"):
                    site = r[site_col] if site_col is not None and site_col < len(r) else ""
                    links.append((site, g(r, "a"), g(r, "pa"), g(r, "b"), g(r, "pb"), g(r, "label")))
            report.append("Sheet '%s': %d links." % (title, sum(1 for l in links)))
            continue
        hi, cols = _find_header(rows, COLS, 1)
        if hi is None or not ({"name", "type", "model", "desc"} & set(cols)):
            continue
        g = lambda r, f: r[cols[f]] if f in cols and cols[f] < len(r) else ""
        n_before = len(devices)
        for r in rows[hi + 1:]:
            name, typ, model, desc = g(r, "name"), g(r, "type"), g(r, "model"), g(r, "desc")
            if not (name or typ or model or desc):
                continue
            qty = _num(g(r, "qty"), 1) if "qty" in cols else 1
            if qty == 0:
                continue
            hit = classify(typ) or classify(name) or classify(model) or classify(desc)
            boq_line = not name and not typ
            accessory = boq_line and (PN_ACCESSORY.search(model) or
                                      (not classify(model) and DESC_ACCESSORY.search(desc)))
            if not hit or accessory:
                skipped.append((model or name or desc)[:40])
                continue
            kind, tier = hit
            devices.append(dict(name=name, kind=kind, tier=tier, model=model, desc=desc, ip=g(r, "ip"),
                                serial=g(r, "serial"), site=g(r, "site") or "", notes=g(r, "notes"), qty=qty,
                                label=name or (model if model else STENCILS[kind]["name"])))
        report.append("Sheet '%s': %d device rows." % (title, len(devices) - n_before))
    if not devices:
        raise ValueError("No devices found. The sheet needs a header row with columns such as Name, Type, "
                         "Part Number / Model, Description and Qty.")
    if skipped:
        report.append("Skipped %d non-device lines (licences, optics, cables, support...): %s%s"
                      % (len(skipped), ", ".join(skipped[:8]), "..." if len(skipped) > 8 else ""))
    doc = _layout(devices, links, auto_links, report)
    return doc, report


PARENT_KINDS = {"internet", "router", "firewall", "l3switch", "switch"}   # can carry downstream devices
SIDE_KINDS = {"wlc", "loadbal"}                                          # hang off switches beside them


def _auto_parents(s, tier, nodes):
    """Uplinks for one device when the file has no Links sheet.

    Only network gear is a parent: each device links to the nearest one or two in the closest tier above
    that has any (endpoints, APs and servers get one uplink). WLCs and load balancers attach to switches
    in their own tier first.
    """
    cx = s["x"] + s["w"] / 2
    near = lambda pool: sorted(pool, key=lambda u: abs(u["x"] + u["w"] / 2 - cx))
    if s["kind"] in SIDE_KINDS:
        same = [u for u, t in nodes if t == tier and u["kind"] in ("l3switch", "switch")]
        if same:
            return near(same)[:2]
    for up in sorted({t for _, t in nodes if t < tier}, reverse=True):
        pool = [u for u, t in nodes if t == up and u["kind"] in PARENT_KINDS]
        if pool:
            single = tier >= 6 or len(pool) == 1
            return near(pool)[:1 if single else 2]
    return []


def _layout(devices, links, auto_links, report):
    doc = dm.new_doc()
    doc["pages"] = []
    sites = []
    for d in devices:
        if d["site"] not in sites:
            sites.append(d["site"])
    total_links = 0
    used = {d["name"] for d in devices if d["name"]}

    def auto_name(kind):
        """Next free RTR-01 / SW-02 style name for unnamed BOQ devices."""
        prefix = STENCILS[kind]["prefix"] or (STENCILS[kind]["name"].upper().replace(" ", "-") + "-")
        n = 1
        while "%s%02d" % (prefix, n) in used:
            n += 1
        used.add("%s%02d" % (prefix, n))
        return "%s%02d" % (prefix, n)

    for site in sites:
        page = dm.new_page(site or "Network")
        doc["pages"].append(page)
        nodes = []           # (shape, tier)
        for d in (x for x in devices if x["site"] == site):
            many = d["qty"] > MAX_EXPAND or (d["tier"] >= 6 and d["qty"] > 2)
            count = 1 if many else d["qty"]
            for i in range(count):
                s = dm.new_shape(doc, d["kind"], 0, 0)
                base = d["label"]
                if many:
                    s["label"] = "%s\nx %d" % (base, d["qty"])
                elif d["name"] and count == 1:
                    s["label"] = d["name"]
                elif d["name"]:
                    s["label"] = "%s-%02d" % (d["name"], i + 1)
                else:
                    s["label"] = auto_name(d["kind"]) + ("\n" + d["model"] if d["model"] else "")
                s["data"].update(ip=d["ip"] if count == 1 else "", model=d["model"], serial=d["serial"] if count == 1 else "",
                                 location=site, notes=(d["desc"] + ("\n" + d["notes"] if d["notes"] else "")).strip())
                page["shapes"].append(s)
                nodes.append((s, d["tier"]))
        # tiers -> rows, centred
        tiers = sorted({t for _, t in nodes})
        row_y = {t: 90 + i * 170 for i, t in enumerate(tiers)}
        widest = max(sum(1 for _, t in nodes if t == tier) for tier in tiers)
        span = max(1, widest) * 150
        for tier in tiers:
            row = [s for s, t in nodes if t == tier]
            gap = span / len(row)
            for i, s in enumerate(row):
                cx = 120 + gap * (i + 0.5)
                s["x"], s["y"] = round(cx - s["w"] / 2), round(row_y[tier] - s["h"] / 2)
        # links: from the file if given, otherwise each device to (up to) two devices in the tier above
        by_label = {}
        for s, _ in nodes:
            for key in {s["label"].split("\n")[0].lower(), s["data"]["model"].lower()}:
                if key:
                    by_label.setdefault(key, s)
        made = 0
        page_links = [l for l in links if (l[0] or "") in (site, "")]
        if links:
            for _, a, pa, b, pb, label in page_links:
                sa, sb = by_label.get(a.lower()), by_label.get(b.lower())
                if sa and sb and sa is not sb:
                    c = dm.new_conn(doc, sa["id"], sb["id"], "straight")
                    c.update(src_label=pa, dst_label=pb, label=label)
                    page["conns"].append(c)
                    made += 1
        elif auto_links:
            for s, tier in nodes:
                parents = _auto_parents(s, tier, nodes)
                for u in parents:
                    page["conns"].append(dm.new_conn(doc, u["id"], s["id"], "straight"))
                    made += 1
        total_links += made
        # tier captions on the left
        for tier in tiers:
            t = dm.new_shape(doc, "text", 40, row_y[tier])
            t.update(label=TIER_NAMES[tier], font=10, text_color="#6b7a8c", w=110, h=24, x=-60, y=row_y[tier] - 12)
            page["shapes"].append(t)
    known = {k for p in doc["pages"] for s in p["shapes"] if s["kind"] != "text"
             for k in (s["label"].split("\n")[0].lower(), s["data"].get("model", "").lower()) if k}
    unmatched = sum(1 for _, a, _pa, b, _pb, _l in links if a.lower() not in known or b.lower() not in known)
    if unmatched:
        report.append("%d link(s) name devices that are not in the device list, so they were left out." % unmatched)
    n = sum(1 for p in doc["pages"] for s in p["shapes"] if s["kind"] != "text")
    report.insert(0, "Built %d device(s) on %d page(s) with %d link(s)%s." % (
        n, len(doc["pages"]), total_links, "" if links or not auto_links else " (automatic links between tiers)"))
    return doc


# =========================================================================== Visio import
def _cells(el):
    return {c.get("N"): c for c in el.findall(V + "Cell")} if el is not None else {}


def _f(cells, name, default=0.0):
    c = cells.get(name)
    try:
        return float(c.get("V")) if c is not None and c.get("V") not in (None, "") else default
    except ValueError:
        return default


def _color(cells, name, default=None):
    c = cells.get(name)
    v = c.get("V") if c is not None else None
    return v if v and re.fullmatch(r"#[0-9A-Fa-f]{6}", v) else default


def _text(sh):
    t = sh.find(V + "Text")
    if t is None:
        return None
    s = "".join(t.itertext())
    s = re.sub(r"[ \t]+\n", "\n", s.replace("\r\n", "\n").replace("\r", "\n")).strip()
    return s


def _rels(z, part):
    """{rId: target part path} for a part's relationships."""
    d, b = os.path.split(part)
    rp = "%s/_rels/%s.rels" % (d, b)
    if rp not in z.namelist():
        return {}
    out = {}
    for r in ET.fromstring(z.read(rp)):
        tgt = r.get("Target", "")
        out[r.get("Id")] = os.path.normpath(os.path.join(d, tgt)).replace("\\", "/") if not tgt.startswith("/") \
            else tgt.lstrip("/")
    return out


class _Master:
    def __init__(self, name, root, rels):
        self.name, self.rels = name, rels
        shapes = root.find(V + "Shapes") if root is not None else None
        self.top = shapes.find(V + "Shape") if shapes is not None else None
        self.by_id = {s.get("ID"): s for s in root.iter(V + "Shape")} if root is not None else {}


class _Shape:
    """One Visio shape resolved against its master, in page coordinates (inches, y up)."""

    def __init__(self, el, master_el, master):
        self.el, self.m_el, self.master = el, master_el, master
        self.cells = dict(_cells(master_el))
        self.cells.update(_cells(el))
        self.id = el.get("ID")
        self.type = el.get("Type") or (master_el.get("Type") if master_el is not None else "Shape")
        t = _text(el)
        self.text = t if t is not None else (_text(master_el) if master_el is not None else "") or ""
        self.name = (el.get("NameU") or "")
        self.master_name = master.name if master else ""

    def section(self, name):
        for src in (self.el, self.m_el):
            if src is None:
                continue
            secs = [s for s in src.findall(V + "Section") if s.get("N") == name]
            if secs:
                return secs
        return []

    def char(self):
        for sec in self.section("Character"):
            row = sec.find(V + "Row")
            if row is not None:
                return _cells(row)
        return {}


def _local_to_page(sh, x, y, parent):
    """Transform a point from a shape's local coordinates to page coordinates (inches)."""
    c = sh.cells
    pinx, piny = _f(c, "PinX"), _f(c, "PinY")
    lpx, lpy = _f(c, "LocPinX", _f(c, "Width") / 2), _f(c, "LocPinY", _f(c, "Height") / 2)
    a = _f(c, "Angle")
    dx, dy = x - lpx, y - lpy
    px = pinx + dx * math.cos(a) - dy * math.sin(a)
    py = piny + dx * math.sin(a) + dy * math.cos(a)
    return parent(px, py) if parent else (px, py)


def _geom_points(sh):
    """Polyline/polygon points of the first Geometry section in local coordinates, and whether it is an ellipse."""
    for sec in sh.section("Geometry"):
        if _cells(sec).get("NoShow") is not None and _cells(sec)["NoShow"].get("V") == "1":
            continue
        pts, ellipse = [], False
        for row in sec.findall(V + "Row"):
            t = row.get("T")
            rc = _cells(row)
            if t == "Ellipse":
                ellipse = True
            elif t in ("MoveTo", "LineTo", "ArcTo", "EllipticalArcTo", "RelMoveTo", "RelLineTo", "NURBSTo",
                       "PolylineTo", "SplineStart", "SplineKnot"):
                x, y = _f(rc, "X"), _f(rc, "Y")
                if t.startswith("Rel"):
                    x, y = x * _f(sh.cells, "Width"), y * _f(sh.cells, "Height")
                pts.append((x, y))
        return pts, ellipse
    return [], False


def _picture_png(z, part, rels, sh):
    """PNG bytes of a Foreign (picture) shape, or None."""
    fd = sh.el.find(V + "ForeignData")
    owner_rels = rels
    if fd is None and sh.m_el is not None:
        fd = sh.m_el.find(V + "ForeignData")
        owner_rels = sh.master.rels if sh.master else {}
    if fd is None:
        return None
    rel = fd.find(V + "Rel")
    data = None
    if rel is not None and rel.get(R_ID) in owner_rels:
        try:
            data = z.read(owner_rels[rel.get(R_ID)])
        except KeyError:
            return None
    elif fd.text and fd.text.strip():
        try:
            data = base64.b64decode(fd.text)
        except ValueError:
            return None
    if not data:
        return None
    from PIL import Image
    try:
        im = Image.open(io.BytesIO(data))
        if (im.format or "").upper() in ("WMF", "EMF"):
            w = max(1, im.size[0])
            im.load(dpi=max(24, min(300, int(72 * 600 / w))))
        im = im.convert("RGBA")
    except Exception:
        return None
    im.thumbnail((800, 800))
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


def import_vsdx(path):
    if open(path, "rb").read(4) != b"PK\x03\x04":
        raise ValueError("This is not a .vsdx file. Old binary Visio drawings (.vsd) need to be saved as "
                         ".vsdx in Visio first.")
    z = zipfile.ZipFile(path)
    names = set(z.namelist())
    report = []
    # masters
    masters = {}
    if "visio/masters/masters.xml" in names:
        mrels = _rels(z, "visio/masters/masters.xml")
        for m in ET.fromstring(z.read("visio/masters/masters.xml")).findall(V + "Master"):
            rel = m.find(V + "Rel")
            part = mrels.get(rel.get(R_ID)) if rel is not None else None
            root = ET.fromstring(z.read(part)) if part in names else None
            masters[m.get("ID")] = _Master(m.get("NameU") or m.get("Name") or "", root, _rels(z, part) if part else {})
    doc = dm.new_doc()
    doc["pages"] = []
    prels = _rels(z, "visio/pages/pages.xml")
    stats = {"shapes": 0, "links": 0, "free": 0, "bus": 0, "pictures": 0}
    for pg in ET.fromstring(z.read("visio/pages/pages.xml")).findall(V + "Page"):
        if pg.get("Background") == "1":
            continue
        rel = pg.find(V + "Rel")
        part = prels.get(rel.get(R_ID)) if rel is not None else None
        if part not in names:
            continue
        ph = _f(_cells(pg.find(V + "PageSheet")), "PageHeight", 8.5)
        page = dm.new_page(pg.get("NameU") or pg.get("Name") or "Page-%d" % (len(doc["pages"]) + 1))
        doc["pages"].append(page)
        _import_page(z, part, ph, page, doc, masters, stats)
    if not doc["pages"]:
        raise ValueError("No drawing pages found in this file.")
    report.append("Imported %d shape(s) and %d link(s) on %d page(s)%s." % (
        stats["shapes"], stats["links"], len(doc["pages"]),
        ", %d picture(s)" % stats["pictures"] if stats["pictures"] else ""))
    if stats["bus"]:
        report.append("%d shared/bus line network(s) became links from their hub to each box they reach."
                      % stats["bus"])
    if stats["free"]:
        report.append("%d line(s) that do not join two shapes were kept as free lines." % stats["free"])
    return doc, report


def _import_page(z, part, ph, page, doc, masters, stats):
    root = ET.fromstring(z.read(part))
    rels = _rels(z, part)
    X = lambda x: x * DPI
    Y = lambda y: (ph - y) * DPI
    boxes = []        # (LinkMap shape, visio id)
    lines = []        # dict(pts=[(x,y)...] page inches, style cells, id)
    vid_to_shape = {}

    def walk(el, parent, inherited_master=None):
        holder = el.find(V + "Shapes")
        for sh_el in (holder if holder is not None else []):
            m = masters.get(sh_el.get("Master")) or inherited_master
            m_el = None
            if sh_el.get("Master") and m:
                m_el = m.top
            elif sh_el.get("MasterShape") and inherited_master:
                m_el = inherited_master.by_id.get(sh_el.get("MasterShape"))
            sh = _Shape(sh_el, m_el, m)
            if _f(sh.cells, "Width") == 0 and _f(sh.cells, "Height") == 0 and "BeginX" not in sh.cells:
                continue
            if sh.type == "Group":
                kind = _device_kind(sh)
                if kind or sh.text:
                    _add_box(sh, parent, kind)
                else:
                    gx0 = _f(sh.cells, "PinX") - _f(sh.cells, "LocPinX", _f(sh.cells, "Width") / 2)
                    gy0 = _f(sh.cells, "PinY") - _f(sh.cells, "LocPinY", _f(sh.cells, "Height") / 2)
                    ox, oy = parent(gx0, gy0) if parent else (gx0, gy0)
                    walk(sh_el, lambda x, y, ox=ox, oy=oy: (ox + x, oy + y), m)
                continue
            if "BeginX" in sh.cells and "EndX" in sh.cells:
                pts, _ = _geom_points(sh)
                pp = [_local_to_page(sh, x, y, parent) for x, y in pts] if len(pts) >= 2 else [
                    (parent or (lambda a, b: (a, b)))(_f(sh.cells, "BeginX"), _f(sh.cells, "BeginY")),
                    (parent or (lambda a, b: (a, b)))(_f(sh.cells, "EndX"), _f(sh.cells, "EndY"))]
                lines.append(dict(id=sh.id, pts=pp, cells=sh.cells, text=sh.text))
                continue
            _add_box(sh, parent, _device_kind(sh))

    def _add_box(sh, parent, kind):
        c = sh.cells
        w, h = _f(c, "Width"), _f(c, "Height")
        cx, cy = _local_to_page(sh, w / 2, h / 2, parent)
        pts, ellipse = _geom_points(sh)
        png = _picture_png(z, part, rels, sh) if sh.type == "Foreign" or sh.el.find(V + "ForeignData") is not None \
            or (sh.m_el is not None and sh.m_el.find(V + "ForeignData") is not None) else None
        no_line = _f(c, "LinePattern", 1) == 0 or (c.get("NoLine") is not None and c["NoLine"].get("V") == "1")
        no_fill = _f(c, "FillPattern", 1) == 0
        if png:
            key = "vsdx/%s-%s" % (os.path.basename(part)[:-4], sh.id)
            doc["images"][key] = base64.b64encode(png).decode("ascii")
            k = "img:" + key
            stats["pictures"] += 1
        elif kind:
            k = kind
        elif ellipse:
            k = "ellipse"
        elif not pts and not sh.text:
            return
        elif no_line and (no_fill or (_color(c, "FillForegnd", "#ffffff").lower() == "#ffffff" and sh.text)):
            k = "text"            # borderless label (a white background just keeps lines from showing through)
        elif len(pts) not in (0, 4, 5):
            k = "hexagon" if len(pts) in (6, 7) else "rect"
        else:
            k = "rounded" if _f(c, "Rounding") > 0.02 else "rect"
        s = dm.new_shape(doc, k, X(cx), Y(cy), max(8, X(w)), max(8, h * DPI))
        s["label"] = sh.text
        ch = sh.char()
        size = _f(ch, "Size", 0)
        if size:
            s["font"] = max(6, min(48, round(size * DPI)))
        tc = _color(ch, "Color")
        if tc:
            s["text_color"] = tc
        if ch.get("Style") is not None and int(_f(ch, "Style")) & 1:
            s["bold"] = True
        if k == "text" and not no_fill:
            s["bg"] = "#ffffff"      # label that masks the lines behind it
        if not kind and not png:
            s["fill"] = _color(c, "FillForegnd", "#ffffff") if not no_fill else "#ffffff"
            s["line"] = _color(c, "LineColor", "#34495e")
            s["lw"] = max(0.5, min(8, _f(c, "LineWeight", 0.01) * DPI))
            if no_line and k != "text":
                s["lw"] = 0
            s["_dash"] = int(_f(c, "LinePattern", 1)) not in (0, 1)
            s["_nofill"] = no_fill
        elif kind:
            s["data"]["model"] = sh.master_name
        page["shapes"].append(s)
        boxes.append(s)
        vid_to_shape[sh.id] = s
        stats["shapes"] += 1

    walk(root, None)
    _containers(page, boxes)
    for s in page["shapes"]:
        s.pop("_dash", None)
        s.pop("_nofill", None)
    _links(root, page, doc, lines, vid_to_shape, X, Y, stats)


def _device_kind(sh):
    """Stencil kind for a master-based device shape (by master name), else None."""
    name = sh.master_name or ""
    if not name or re.search(r"(connector|line|text|rectangle|ellipse|circle|square|box|container|callout|"
                             r"arrow|title|legend|page|frame)", name, re.I):
        return None
    hit = classify(name)
    return hit[0] if hit else None


def _containers(page, boxes):
    """Boxes that hold other boxes become zones, drawn underneath."""
    for s in boxes:
        if s["kind"] not in ("rect", "rounded") or s.get("lw", 1.5) == 0:
            continue
        inner = [o for o in boxes if o is not s and o["kind"] != "text" and o["x"] >= s["x"] - 1 and
                 o["y"] >= s["y"] - 1 and o["x"] + o["w"] <= s["x"] + s["w"] + 1 and
                 o["y"] + o["h"] <= s["y"] + s["h"] + 1]
        if inner:
            s["kind"] = "container"
            if s.get("_nofill") or s.get("fill", "#ffffff").lower() == "#ffffff":
                s["fill"] = "#f7f9fc"
            s["font"] = max(9, s.get("font", 11))
            if s.get("lw", 1.5) == 0:
                s["lw"] = 1


def _style(c, cells, text=""):
    """Copy a Visio line's colour, weight, pattern and arrows onto a LinkMap link or free line."""
    c["color"] = _color(cells, "LineColor", "#2c3e50")
    c["width"] = max(0.5, min(8, round(_f(cells, "LineWeight", 0.02) * DPI, 1)))
    pat = int(_f(cells, "LinePattern", 1))
    c["dash"] = "solid" if pat <= 1 else "dotted" if pat == 3 else "dashed"
    ba, ea = int(_f(cells, "BeginArrow")), int(_f(cells, "EndArrow"))
    c["arrow"] = "both" if ba and ea else "start" if ba else "end" if ea else "none"
    if "label" in c:
        c["label"] = text
    return c


def _keep_route(c, a, b, pts_px):
    """Remember the drawn route; LinkMap uses it until one of the two shapes is moved."""
    if len(pts_px) >= 2:
        c["path"] = [[round(x, 1), round(y, 1)] for x, y in pts_px]
        c["path_at"] = [a["x"], a["y"], b["x"], b["y"]]
    return c


def _on_segment(p, a, b, tol):
    (x, y), (x0, y0), (x1, y1) = p, a, b
    dx, dy = x1 - x0, y1 - y0
    L2 = dx * dx + dy * dy
    t = 0 if L2 == 0 else max(0.0, min(1.0, ((x - x0) * dx + (y - y0) * dy) / L2))
    return math.hypot(x - (x0 + t * dx), y - (y0 + t * dy)) <= tol


def _links(root, page, doc, lines, vid_to_shape, X, Y, stats):
    """Turn Visio lines into LinkMap links.

    Glued connectors (<Connect>) link their two shapes. Loose segments are grouped into networks of
    segments that touch (end to end, or a branch starting on another segment's middle, as in a bus):
    a network touching two boxes becomes one link; one touching more becomes links from its hub (the
    box alone at the top or bottom) to every other box; one touching fewer is kept as free lines.
    """
    TOL = 0.03
    glued = {}
    for c in root.iter(V + "Connect"):
        end = c.get("FromCell")
        if end in ("BeginX", "EndX") and c.get("ToSheet") in vid_to_shape:
            glued.setdefault(c.get("FromSheet"), {})[end] = vid_to_shape[c.get("ToSheet")]
    loose = []
    for l in lines:
        ends = glued.get(l["id"])
        if ends and ends.get("BeginX") and ends.get("EndX") and ends["BeginX"] is not ends["EndX"]:
            pts = l["pts"]
            right = len(pts) > 2 and all(abs(p[0] - q[0]) < TOL or abs(p[1] - q[1]) < TOL for p, q in zip(pts, pts[1:]))
            c = _style(dm.new_conn(doc, ends["BeginX"]["id"], ends["EndX"]["id"],
                                   "orthogonal" if right else "straight"), l["cells"], l["text"])
            page["conns"].append(_keep_route(c, ends["BeginX"], ends["EndX"], [(X(x), Y(y)) for x, y in pts]))
            stats["links"] += 1
        else:
            loose.append(l)
    # union-find over segments that touch
    parent = list(range(len(loose)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def segments(l):
        return list(zip(l["pts"], l["pts"][1:]))

    for i, a in enumerate(loose):
        for j in range(i + 1, len(loose)):
            b = loose[j]
            if any(_on_segment(p, s0, s1, TOL) for p in (a["pts"][0], a["pts"][-1]) for s0, s1 in segments(b)) or \
                    any(_on_segment(p, s0, s1, TOL) for p in (b["pts"][0], b["pts"][-1]) for s0, s1 in segments(a)):
                parent[find(i)] = find(j)
    groups = {}
    for i, l in enumerate(loose):
        groups.setdefault(find(i), []).append(l)
    for group in groups.values():
        # free ends: line ends that do not lie on another segment of the network
        touched = []
        for l in group:
            others = [seg for o in group if o is not l for seg in segments(o)]
            for p in (l["pts"][0], l["pts"][-1]):
                if any(_on_segment(p, s0, s1, TOL) for s0, s1 in others):
                    continue
                box = _box_at(page, X(p[0]), Y(p[1]))
                if box is not None and box not in touched:
                    touched.append(box)
        cells, text = group[0]["cells"], next((l["text"] for l in group if l["text"]), "")
        if len(touched) < 2:
            for l in group:
                ln = dm.new_line(doc, [(X(x), Y(y)) for x, y in l["pts"]])
                page.setdefault("lines", []).append(_style(ln, l["cells"]))
                stats["free"] += 1
            continue
        if len(touched) == 2:
            pairs = [tuple(touched)]
            if len(group) == 1:        # one drawn line: keep its exact route (oriented from the first box)
                pts = [(X(x), Y(y)) for x, y in group[0]["pts"]]
                if _box_at(page, *pts[0]) is not touched[0]:
                    pts = pts[::-1]
                c = _style(dm.new_conn(doc, touched[0]["id"], touched[1]["id"], "straight"), cells, text)
                page["conns"].append(_keep_route(c, touched[0], touched[1], pts))
                stats["links"] += 1
                continue
        else:
            cy = lambda s: s["y"] + s["h"] / 2
            top = min(touched, key=cy)
            bottom = max(touched, key=cy)
            if sum(1 for s in touched if abs(cy(s) - cy(top)) < 15) == 1:
                hub = top
            elif sum(1 for s in touched if abs(cy(s) - cy(bottom)) < 15) == 1:
                hub = bottom
            else:
                hub = max(touched, key=lambda s: (s["kind"] != "container", s["w"] * s["h"]))
            pairs = [(hub, s) for s in touched if s is not hub]
            stats["bus"] += 1
        multi = len(group) > 1 or len(group[0]["pts"]) > 2
        for a, b in pairs:
            page["conns"].append(_style(dm.new_conn(doc, a["id"], b["id"], "orthogonal" if multi else "straight"),
                                        cells, text if len(pairs) == 1 else ""))
            stats["links"] += 1


def _box_at(page, x, y, tol=10):
    """The smallest device/box at (x, y) or within `tol` px of it; a zone only when no box is there."""
    best = None
    for s in page["shapes"]:
        if s["kind"] == "text":
            continue
        dx = max(s["x"] - x, 0, x - (s["x"] + s["w"]))
        dy = max(s["y"] - y, 0, y - (s["y"] + s["h"]))
        if dx <= tol and dy <= tol:
            rank = (s["kind"] == "container", s["w"] * s["h"])
            if best is None or rank < best[0]:
                best = (rank, s)
    return best[1] if best else None
