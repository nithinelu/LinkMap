"""Turn Cisco product Visio stencils (.vss, from cisco.com/c/en/us/products/visio-stencil-listing.html)
into PNG icons for LinkMap, without needing Visio.

Each stencil shape keeps its front/rear-panel artwork as an embedded EMF picture; this extracts those
pictures (via vss_reader), renders them with Windows GDI through Pillow and names them from the stencil's
own part number and view properties (e.g. "C1000-24P Front"), falling back to the shape description
or a number.

Usage:  python tools\\convert_cisco_stencils.py <folder with .zip or .vss files> <icons folder>
Each stencil becomes a palette category "HW - <stencil name>".
"""
import io
import os
import re
import shutil
import sys
import tempfile
import zipfile

from PIL import Image, ImageStat

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import vss_reader  # noqa: E402

MAX_W = 1000      # long side of the saved PNG


def u16(data):
    return [x.decode("utf-16-le") for x in re.findall(rb"(?:[\x20-\x7e]\x00){3,}", data)]


def texts(data):
    """Strings in a stream: newer stencils use UTF-16, older ones (Visio 2003) plain ANSI."""
    found = u16(data) + [x.decode("latin-1") for x in re.findall(rb"[\x20-\x7e]{3,}", data)]
    return [t.strip() for t in found if t.strip()]


def safe(name):
    name = re.sub(r'[<>:"/\\|?*]', "-", re.sub(r"\s+", " ", name)).strip(" .-")
    return name[:80] or "Shape"


LABELS = {"manufacturer", "product number", "part number", "product part number", "view", "shape category",
          "product description", "product short description", "product long description", "service category",
          "ip address", "network name", "rack units", "mounting position (ru)"}
VIEWS = {"front", "rear", "back", "top", "side", "left", "right", "bottom"}


def prop_value(strings, label):
    """Value of a custom property: the string after its label and 'Enter ...' prompt ('' if it has none)."""
    idx = [i for i, s in enumerate(strings) if s.lower() == label]
    if not idx:
        return ""
    j = idx[-1] + 1
    while j < len(strings) and (strings[j].lower() == label or strings[j].lower().startswith("enter ")):
        j += 1
    if j >= len(strings) or strings[j].lower() in LABELS:
        return ""
    return strings[j].strip()


def usable_number(v):
    """A plausible part number, rejecting junk such as 'System.Exception' or '#REF!'."""
    return bool(v) and len(v) <= 60 and "#REF" not in v and "exception" not in v.lower() \
        and re.fullmatch(r"[\w\-/.+ ()=,&]+", v) is not None and re.search(r"[\d\-]|^[A-Z]{2,}", v) is not None


def identify(strings):
    """(part number, view) from a master's own properties, or from its 'PN: description' prompt."""
    pn = ""
    for label in ("part number", "product number", "product part number"):
        v = prop_value(strings, label)
        if usable_number(v):
            pn = v
            break
    if not pn:
        for s in strings[:6]:
            m = re.match(r"([A-Z0-9][\w\-/.+=]*(?: with [\w\-/.+=]+)?):\s", s)
            if m and usable_number(m.group(1)):
                pn = m.group(1)
                break
    view = prop_value(strings, "view")
    return pn, view.capitalize() if view.lower() in VIEWS else ""


def is_flat(im):
    """True for blank pictures, such as the empty overlay layers of multi-picture shapes."""
    bg = Image.new("RGBA", im.size, (255, 255, 255, 255))
    bg.alpha_composite(im)
    return ImageStat.Stat(bg.convert("L").resize((64, 64))).stddev[0] < 2


def extract(vss):
    """Return ([(name, PIL image)], blank pictures dropped) for one stencil.

    Names come from each master's own properties, never from the document-wide name table, whose order
    does not follow the masters. The description and properties streams can come before or after the
    picture, so each picture keeps a reference to its master's record, filled in as the walk goes on.
    """
    items, cur, flat = [], {"desc": "", "pn": "", "view": ""}, 0
    for trail, data in vss_reader.walk(vss):
        kind = trail[-1]
        if kind == 0x1E and len(trail) >= 2 and trail[-2] == 0x1D:     # a new master starts
            cur = {"desc": "", "pn": "", "view": ""}
        elif kind == 0xA and len(trail) >= 2 and trail[-2] == 0x1E:
            text = " ".join(t for t in texts(data) if not t.startswith(("Copyright", "`O"))).strip()
            if text and not cur["desc"]:
                cur["desc"] = text
        elif kind == 0x47 and not cur["pn"]:
            cur["pn"], cur["view"] = identify(texts(data))
        elif kind == 0xC:
            for sig_trail, pkind, blob in vss_reader.pictures_in(data):
                try:
                    im = Image.open(io.BytesIO(blob))
                    if pkind == "emf":
                        w, h = im.size     # size at Pillow's default 72 dpi
                        im.load(dpi=max(4, min(192, int(72 * MAX_W * 1.5 / max(w, h, 1)))))
                    else:
                        im.load()
                    im = im.convert("RGBA")
                except Exception:
                    continue
                if is_flat(im):
                    flat += 1
                    continue
                items.append((cur, im))
    out = []
    for i, (rec, im) in enumerate(items):
        d, p, view = rec["desc"], rec["pn"], rec["view"]
        if p:
            if not view:
                m = re.search(r"\b(Front|Rear|Back|Top|Side)\b", d, re.I)
                view = m.group(1).capitalize() if m else ""
            name = p + (" " + view if view and view.lower() not in p.lower() else "")
        elif d and "#REF" not in d and "exception" not in d.lower():
            name = d if len(d) <= 60 else d[:57].rsplit(" ", 1)[0]
        else:
            name = "Shape %d" % (i + 1)
        if max(im.size) > MAX_W:
            im.thumbnail((MAX_W, MAX_W), Image.LANCZOS)
        out.append((safe(name), im))
    return out, flat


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
                        os.remove(out)
    shutil.rmtree(tmp, ignore_errors=True)


def main(src, icons):
    total = flat_total = 0
    used_by_folder = {}      # two ZIPs can hold stencils with the same title
    for title, vss in stencil_files(src):
        title = pretty_title(title)
        try:
            shapes, flat = extract(vss)
            flat_total += flat
        except Exception as ex:
            print("SKIP %s: %s" % (title, ex))
            continue
        if not shapes:
            print("SKIP %s: no pictures (older Visio format or vector-only shapes)" % title)
            continue
        folder = os.path.join(icons, safe("HW - " + title))
        os.makedirs(folder, exist_ok=True)
        used = used_by_folder.setdefault(folder.lower(), set())
        for name, im in shapes:
            n, k = name, 2
            while n.lower() in used:
                n, k = "%s %d" % (name, k), k + 1
            used.add(n.lower())
            im.save(os.path.join(folder, n + ".png"))
        total += len(shapes)
        print("%-45s %3d shapes" % (title, len(shapes)))
    print("done: %d shapes (%d blank overlay pictures dropped)" % (total, flat_total))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
