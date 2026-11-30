"""Turn modern Visio stencils (.vssx, e.g. Fortinet's "Fortinet Visio Stencil.zip") into PNG icons for LinkMap.

A .vssx is a zip of XML: each master (stencil shape) names its picture (EMF/PNG/JPG) through its
relationships. This renders each master's main picture, names it after the master (part number, with
"(F)"/"(R)" turned into Front/Rear) and writes one palette category per stencil.

Usage:  python tools\\convert_vssx_stencils.py <folder or .zip with .vssx files> <icons folder> [vendor]
Product-series stencils become "HW - <vendor> <series>" (grouped under Hardware panels in the palette);
stencils whose name contains "Icons" become a top-level category of topology icons.
"""
import io
import os
import re
import sys
import zipfile
import xml.etree.ElementTree as ET

from PIL import Image, ImageStat

V = "{http://schemas.microsoft.com/office/visio/2012/main}"
R_ID = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
MAX_W = 1000


def safe(name):
    name = re.sub(r'[<>:"/\\|?*]', "-", re.sub(r"\s+", " ", name)).strip(" .-")
    return name[:80] or "Shape"


def rels(z, part):
    d, b = os.path.split(part)
    rp = "%s/_rels/%s.rels" % (d, b)
    if rp not in z.namelist():
        return {}
    out = {}
    for r in ET.fromstring(z.read(rp)):
        tgt = r.get("Target", "")
        out[r.get("Id")] = (tgt.lstrip("/") if tgt.startswith("/")
                            else os.path.normpath(os.path.join(d, tgt)).replace("\\", "/"))
    return out


def render(data):
    im = Image.open(io.BytesIO(data))
    if (im.format or "").upper() in ("WMF", "EMF"):
        w, h = im.size
        im.load(dpi=max(4, min(300, int(72 * MAX_W * 1.5 / max(w, h, 1)))))
    im = im.convert("RGBA")
    if max(im.size) > MAX_W:
        im.thumbnail((MAX_W, MAX_W), Image.LANCZOS)
    return im


def is_flat(im):
    bg = Image.new("RGBA", im.size, (255, 255, 255, 255))
    bg.alpha_composite(im)
    return ImageStat.Stat(bg.convert("L").resize((64, 64))).stddev[0] < 2


def master_name(m):
    name = m.get("NameU") or m.get("Name") or ""
    name = re.sub(r"\s*\((F|Front)\)\s*$", " Front", name, flags=re.I)
    name = re.sub(r"\s*\((R|Rear|B|Back)\)\s*$", " Rear", name, flags=re.I)
    return name.strip()


def extract(vssx_bytes):
    """[(name, PIL image)] for one .vssx stencil."""
    z = zipfile.ZipFile(io.BytesIO(vssx_bytes))
    names = set(z.namelist())
    if "visio/masters/masters.xml" not in names:
        return []
    mrels = rels(z, "visio/masters/masters.xml")
    out = []
    for m in ET.fromstring(z.read("visio/masters/masters.xml")).findall(V + "Master"):
        if m.get("Hidden") == "1":
            continue
        rel = m.find(V + "Rel")
        part = mrels.get(rel.get(R_ID)) if rel is not None else None
        if part not in names:
            continue
        prels = rels(z, part)
        best = None
        for fd in ET.fromstring(z.read(part)).iter(V + "ForeignData"):
            r = fd.find(V + "Rel")
            media = prels.get(r.get(R_ID)) if r is not None else None
            if media not in names:
                continue
            try:
                im = render(z.read(media))
            except Exception:
                continue
            if is_flat(im):
                continue
            if best is None or im.size[0] * im.size[1] > best.size[0] * best.size[1]:
                best = im
        if best is not None:
            out.append((safe(master_name(m) or m.get("Prompt") or "Shape"), best))
    return out


def stencils(src):
    """Yield (file name, bytes) for every .vssx in a folder or zip (macOS '._' files skipped)."""
    if os.path.isdir(src):
        for fn in sorted(os.listdir(src)):
            p = os.path.join(src, fn)
            if fn.lower().endswith(".vssx"):
                yield fn, open(p, "rb").read()
            elif fn.lower().endswith(".zip"):
                yield from stencils(p)
    else:
        with zipfile.ZipFile(src) as zf:
            for n in sorted(zf.namelist()):
                base = os.path.basename(n)
                if n.lower().endswith(".vssx") and not base.startswith("._") and "__MACOSX" not in n:
                    yield base, zf.read(n)


def title_for(fn, vendor):
    """'FortiGate_Series_R23_2026Q2.vssx' -> 'FortiGate Series'; release/date suffixes dropped."""
    t = os.path.splitext(fn)[0]
    t = re.sub(r"[_ ]R\d+[_ ]\d{4}Q\d$", "", t)
    t = re.sub(r"[_ ]+", " ", t).strip()
    if vendor and not t.lower().startswith(vendor.lower()):
        t = "%s %s" % (vendor, t)
    return t


def main(src, icons, vendor=""):
    total = 0
    for fn, data in stencils(src):
        title = title_for(fn, vendor)
        shapes = extract(data)
        if not shapes:
            print("SKIP %s: no pictures" % title)
            continue
        is_icons = "icon" in title.lower()
        folder = os.path.join(icons, safe(title if is_icons else "HW - " + title))
        os.makedirs(folder, exist_ok=True)
        used = set()
        for name, im in shapes:
            n, k = name, 2
            while n.lower() in used:
                n, k = "%s %d" % (name, k), k + 1
            used.add(n.lower())
            im.save(os.path.join(folder, n + ".png"))
        total += len(shapes)
        print("%-50s %4d shapes%s" % (title, len(shapes), "  (topology icons)" if is_icons else ""))
    print("done: %d shapes" % total)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else "")
