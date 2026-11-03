"""Turn Cisco product Visio stencils (.vss, from cisco.com/c/en/us/products/visio-stencil-listing.html)
into PNG icons for LinkMap, without needing Visio.

Each stencil shape keeps its front/rear-panel artwork as an embedded EMF picture; this extracts those
pictures (via vss_reader), renders them with Windows GDI through Pillow and names them from the stencil's
own part-number names (e.g. "C1000-24P Front"), falling back to the shape description or a number.

Usage:  python tools\\convert_cisco_stencils.py <folder with .zip or .vss files> <icons folder>
Each stencil becomes a palette category "HW - <stencil name>".
"""
import io
import os
import re
import sys
import tempfile
import zipfile

from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import vss_reader  # noqa: E402

MAX_W = 1000      # long side of the saved PNG
PROPS = set("Guide TheDoc Theme Gesture Format msvConvertTheme CreatedWith Manufacturer ProductNumber PartNumber "
            "View ShapeCategory ProductDescription Ipadress NetworkName RackUnits MountingPosition RowLineup Room "
            "Floor Building LocationCode Department PurchaseDate InstalledDate WarrantyExp SupportAgreement "
            "SupportContactName ContactPhone Comments Cost AssetNumber SerialNumber EquipmentLabel "
            "EnableTextLabelEdit RepositionText AntiScale CustomProps Hyperlink1 Bay".split())


def u16(data):
    return [x.decode("utf-16-le") for x in re.findall(rb"(?:[\x20-\x7e]\x00){3,}", data)]


def texts(data):
    """Strings in a stream: newer stencils use UTF-16, older ones (Visio 2003) plain ANSI."""
    found = u16(data) + [x.decode("latin-1") for x in re.findall(rb"[\x20-\x7e]{3,}", data)]
    return [t.strip() for t in found if t.strip()]


def safe(name):
    name = re.sub(r'[<>:"/\\|?*]', "-", re.sub(r"\s+", " ", name)).strip(" .-")
    return name[:80] or "Shape"


def part_number(strings):
    """The 'Product Part Number' custom-property value of a master, if it has one."""
    for i, s in enumerate(strings):
        if re.fullmatch(r"(Enter )?Product Part Number", s, re.I) and i + 1 < len(strings):
            for v in strings[i + 1:i + 3]:
                if not re.search(r"(product|enter|description|manufacturer|category)", v, re.I) \
                        and re.search(r"\d", v) and len(v) <= 40 and re.fullmatch(r"[\w\-/.+ ()=]+", v):
                    return v.strip()
    return ""


def extract(vss):
    """Return [(name, PIL image)] for one stencil."""
    # a master's description and part-number streams can come before or after its picture,
    # so each picture keeps a reference to its master's record, filled in as the walk goes on
    names, items, cur = [], [], {"desc": "", "pn": ""}
    for trail, data in vss_reader.walk(vss):
        kind = trail[-1]
        if kind == 0x1E and len(trail) >= 2 and trail[-2] == 0x1D:     # a new master starts
            cur = {"desc": "", "pn": ""}
        elif kind == 0x33:
            names += [n for n in texts(data) if n not in PROPS and not re.match(
                r"(Page-\d|Row_\d|Visio|Visimation|Gesture Format$|Cab\d+[A-Z]$)", n)]
        elif kind == 0xA and len(trail) >= 2 and trail[-2] == 0x1E:
            text = " ".join(t for t in texts(data) if not t.startswith(("Copyright", "`O"))).strip()
            if text and not cur["desc"]:
                cur["desc"] = text
        elif kind == 0x47 and not cur["pn"]:
            cur["pn"] = part_number(texts(data))
        elif kind == 0xC:
            for sig_trail, pkind, blob in vss_reader.pictures_in(data):
                try:
                    im = Image.open(io.BytesIO(blob))
                    if pkind == "emf":
                        w, h = im.size     # size at Pillow's default 72 dpi
                        im.load(dpi=max(4, min(192, int(72 * MAX_W * 1.5 / max(w, h, 1)))))
                    else:
                        im.load()
                except Exception:
                    continue
                items.append((cur, im.convert("RGBA")))
    # the stencil's own short names, in master order, when they line up with the pictures
    seen, short = set(), []
    for n in names:
        if n not in seen:
            seen.add(n)
            short.append(n)
    short = [n for n in short if not n.startswith("Cisco ") or n[6:] not in seen]
    use_short = len(short) == len(items)
    out = []
    for i, (rec, im) in enumerate(items):
        d, p = rec["desc"], rec["pn"]
        if use_short:
            name = short[i]
        elif p:
            view = re.search(r"\b(Front|Rear|Back|Top|Side)\b", d, re.I)
            name = p + (" " + view.group(1).capitalize() if view and view.group(1).lower() not in p.lower() else "")
        elif d:
            name = d if len(d) <= 60 else d[:57].rsplit(" ", 1)[0]
        else:
            name = "Shape %d" % (i + 1)
        if max(im.size) > MAX_W:
            im.thumbnail((MAX_W, MAX_W), Image.LANCZOS)
        out.append((safe(name), im))
    return out


def pretty_title(title):
    """'routers_isr_900' -> 'Routers ISR 900'; drop version suffixes like '.6.7.04'."""
    title = re.sub(r"\.\d+(\.\d+)+$", "", title)
    if " " not in title:
        title = re.sub(r"[_-]+", " ", title)
    words = []
    for w in title.replace("_", " ").split():
        if w.islower() and w.isalpha() and w not in ("and", "for", "the", "of", "with"):
            w = w.upper() if len(w) <= 3 else w.capitalize()
        words.append(w)
    return " ".join(words)


def stencil_files(src):
    """Yield (stencil title, path to .vss) from a folder of .zip/.vss files."""
    tmp = tempfile.mkdtemp(prefix="lm_vss_")
    for fn in sorted(os.listdir(src)):
        p = os.path.join(src, fn)
        if fn.lower().endswith(".vss"):
            yield os.path.splitext(fn)[0], p
        elif fn.lower().endswith(".zip"):
            with zipfile.ZipFile(p) as z:
                for n in z.namelist():
                    if n.lower().endswith(".vss"):
                        out = os.path.join(tmp, os.path.basename(n))
                        with open(out, "wb") as f:
                            f.write(z.read(n))
                        yield os.path.splitext(os.path.basename(n))[0], out


def main(src, icons):
    total = 0
    for title, vss in stencil_files(src):
        title = pretty_title(title)
        try:
            shapes = extract(vss)
        except Exception as ex:
            print("SKIP %s: %s" % (title, ex))
            continue
        if not shapes:
            print("SKIP %s: no pictures (older Visio format or vector-only shapes)" % title)
            continue
        folder = os.path.join(icons, safe("HW - " + title))
        os.makedirs(folder, exist_ok=True)
        used = set()
        for name, im in shapes:
            n, k = name, 2
            while n.lower() in used:
                n, k = "%s %d" % (name, k), k + 1
            used.add(n.lower())
            im.save(os.path.join(folder, n + ".png"))
        total += len(shapes)
        print("%-45s %3d shapes" % (title, len(shapes)))
    print("done: %d shapes" % total)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
