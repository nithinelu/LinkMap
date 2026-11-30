"""Export a LinkMap document to a Visio .vsdx file (Visio 2013+ Open XML format).

Basic shapes and zones become native Visio shapes (editable fill, line and text); device icons are
embedded as pictures with their label underneath; links become lines on the same route with their
labels. Units: LinkMap world pixels are written as 1/96 inch, Visio's y axis points up.
"""
import io
import math
import zipfile
from xml.sax.saxutils import escape

import diagram_model as dm
import render
from stencils import STENCILS

DPI = 96.0
MARGIN = 30
NS = 'xmlns="http://schemas.microsoft.com/office/visio/2012/main" ' \
     'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" xml:space="preserve"'
DASH_PATTERN = {"solid": 1, "dashed": 2, "dotted": 3, "dash-dot": 4}
NATIVE = ("rect", "rounded", "ellipse", "diamond", "hexagon", "text", "container")


def _f(v):
    return "%.4f" % v


def cell(n, v, u=None):
    return '<Cell N="%s" V="%s"%s/>' % (n, v if isinstance(v, str) else _f(v), ' U="%s"' % u if u else "")


class _Page:
    """Collects the shapes of one page in Visio coordinates."""

    def __init__(self, page, images):
        self.page, self.images = page, images
        bb = dm.page_bbox(page) or (0, 0, 800, 600)
        self.x0, self.y0 = bb[0] - MARGIN, bb[1] - MARGIN
        self.w = (bb[2] - bb[0] + 2 * MARGIN) / DPI
        self.h = (bb[3] - bb[1] + 2 * MARGIN) / DPI
        self.shapes, self.media, self.next_id = [], [], 1
        self.connects = []     # (line id, 'BeginX'/'EndX', shape id)

    # world px -> page inches
    def X(self, x):
        return (x - self.x0) / DPI

    def Y(self, y):
        return self.h - (y - self.y0) / DPI

    def new_id(self):
        self.next_id += 1
        return self.next_id - 1

    def _char(self, size_px, color, bold):
        return ('<Section N="Character"><Row IX="0">%s%s%s%s</Row></Section>'
                % (cell("Font", "Calibri"), cell("Color", color), cell("Size", size_px / DPI, "PT"),
                   cell("Style", "1" if bold else "0")))

    def _para(self, align):
        return '<Section N="Paragraph"><Row IX="0">%s</Row></Section>' % cell("HorzAlign", str(align))

    def add_native(self, s):
        st = STENCILS[s["kind"]]
        w, h = s["w"] / DPI, s["h"] / DPI
        fill = s.get("fill") or st["fill"]
        line = s.get("line") or st["line"]
        lw = s.get("lw", 1.5) / DPI
        kind = s["kind"]
        cells = [cell("PinX", self.X(s["x"] + s["w"] / 2)), cell("PinY", self.Y(s["y"] + s["h"] / 2)),
                 cell("Width", w), cell("Height", h), cell("LocPinX", w / 2), cell("LocPinY", h / 2),
                 cell("FillForegnd", fill), cell("FillPattern", "0" if kind == "text" else "1"),
                 cell("LineColor", line), cell("LineWeight", lw, "PT"),
                 cell("LinePattern", "0" if kind == "text" else "2" if kind == "container" else "1")]
        if kind in ("rounded", "container"):
            cells.append(cell("Rounding", min(w, h) * (0.25 if kind == "rounded" else 0.05)))
        if kind == "container":
            cells += [cell("VerticalAlign", "0"), cell("TopMargin", 0.08), cell("LeftMargin", 0.12)]
        geom = self._geometry(kind, w, h)
        text = "\n".join(render.label_lines(s))
        size = s.get("font", 11) + (1 if kind == "container" else 0)
        color = line if kind == "container" else s.get("text_color", "#1a1a1a")
        vid = self.new_id()
        xml = ('<Shape ID="%d" NameU="%s" Name="%s" Type="Shape" LineStyle="0" FillStyle="0" TextStyle="0">%s%s%s%s'
               '<Text>%s</Text></Shape>'
               % (vid, escape(st["name"]), escape(st["name"]), "".join(cells), geom,
                  self._char(size, color, s.get("bold", False) or kind == "container"),
                  self._para(0 if kind == "container" else 1), escape(text)))
        self.shapes.append((0 if kind == "container" else 2, xml))
        return vid

    @staticmethod
    def _geometry(kind, w, h):
        if kind == "text":
            return ""
        if kind == "ellipse":
            return ('<Section N="Geometry" IX="0"><Row T="Ellipse" IX="1">%s%s%s%s%s%s</Row></Section>'
                    % (cell("X", w / 2), cell("Y", h / 2), cell("A", w), cell("B", h / 2),
                       cell("C", w / 2), cell("D", h)))
        if kind in ("diamond", "hexagon"):
            unit = STENCILS[kind]["prims"][0][1]
            pts = [(unit[i] * w, (1 - unit[i + 1]) * h) for i in range(0, len(unit), 2)]
        else:
            pts = [(0, 0), (w, 0), (w, h), (0, h)]
        pts.append(pts[0])
        rows = ['<Row T="MoveTo" IX="1">%s%s</Row>' % (cell("X", pts[0][0]), cell("Y", pts[0][1]))]
        rows += ['<Row T="LineTo" IX="%d">%s%s</Row>' % (i + 2, cell("X", x), cell("Y", y))
                 for i, (x, y) in enumerate(pts[1:])]
        return '<Section N="Geometry" IX="0">%s</Section>' % "".join(rows)

    def add_picture(self, s, png):
        """Device icon as an embedded picture with its label underneath."""
        self.media.append(png)
        rid = "rId%d" % len(self.media)
        w, h = s["w"] / DPI, s["h"] / DPI
        lines = render.label_lines(s)
        size = s.get("font", 11)
        th = max(0.01, len(lines) * size * render.LINE_H / DPI + 0.04)
        tw = max(w, max((len(l) for l in lines), default=1) * size * 0.6 / DPI + 0.1)
        cells = [cell("PinX", self.X(s["x"] + s["w"] / 2)), cell("PinY", self.Y(s["y"] + s["h"] / 2)),
                 cell("Width", w), cell("Height", h), cell("LocPinX", w / 2), cell("LocPinY", h / 2),
                 cell("ImgOffsetX", 0), cell("ImgOffsetY", 0), cell("ImgWidth", w), cell("ImgHeight", h),
                 cell("LinePattern", "0"), cell("FillPattern", "0"),
                 cell("TxtPinX", w / 2), cell("TxtPinY", -th / 2 - 0.02), cell("TxtWidth", tw),
                 cell("TxtHeight", th), cell("TxtLocPinX", tw / 2), cell("TxtLocPinY", th / 2),
                 cell("TopMargin", 0), cell("BottomMargin", 0)]
        name = escape((s.get("label") or "Device").split("\n")[0][:60])
        vid = self.new_id()
        xml = ('<Shape ID="%d" NameU="%s" Name="%s" Type="Foreign" LineStyle="0" FillStyle="0" TextStyle="0">%s%s%s'
               '<ForeignData ForeignType="Bitmap" CompressionType="PNG"><Rel r:id="%s"/></ForeignData>'
               '<Text>%s</Text></Shape>'
               % (vid, name, name, "".join(cells),
                  self._char(size, s.get("text_color", "#1a1a1a"), s.get("bold", False)), self._para(1),
                  rid, escape("\n".join(lines))))
        self.shapes.append((2, xml))
        return vid

    def add_line(self, c, pts, begin_vid=None, end_vid=None):
        """A link as a Visio 1-D connector on its routed path, glued to its shapes when their ids are given.

        Geometry is in the connector's local frame: x along begin -> end, Pin at the midpoint.
        """
        P = [(self.X(x), self.Y(y)) for x, y in pts]
        (bx, by), (ex, ey) = P[0], P[-1]
        length = math.hypot(ex - bx, ey - by)
        if length < 1e-4:
            ex, length = bx + 0.001, 0.001
        ang = math.atan2(ey - by, ex - bx)
        cs, sn = math.cos(ang), math.sin(ang)
        local = [((x - bx) * cs + (y - by) * sn, -(x - bx) * sn + (y - by) * cs) for x, y in P]
        color = c.get("color", "#2c3e50")
        arrow = c.get("arrow", "none")
        cells = [cell("BeginX", bx), cell("BeginY", by), cell("EndX", ex), cell("EndY", ey),
                 cell("PinX", (bx + ex) / 2), cell("PinY", (by + ey) / 2), cell("Width", length), cell("Height", 0),
                 cell("LocPinX", length / 2), cell("LocPinY", 0), cell("Angle", ang), cell("ObjType", "2"),
                 cell("LineColor", color), cell("LineWeight", c.get("width", 2) / DPI, "PT"),
                 cell("LinePattern", str(DASH_PATTERN.get(c.get("dash", "solid"), 1))), cell("FillPattern", "0"),
                 cell("BeginArrow", "13" if arrow in ("start", "both") else "0"),
                 cell("EndArrow", "13" if arrow in ("end", "both") else "0"), cell("TextBkgnd", "#FFFFFF")]
        rows = ['<Row T="MoveTo" IX="1">%s%s</Row>' % (cell("X", local[0][0]), cell("Y", local[0][1]))]
        rows += ['<Row T="LineTo" IX="%d">%s%s</Row>' % (i + 2, cell("X", x), cell("Y", y))
                 for i, (x, y) in enumerate(local[1:])]
        geom = '<Section N="Geometry" IX="0">%s%s</Section>' % (cell("NoFill", "1"), "".join(rows))
        vid = self.new_id()
        label = c.get("label", "")
        text = ('%s%s<Text>%s</Text>' % (self._char(c.get("font", 9), c.get("text_color", "#1a1a1a"), False),
                                          self._para(1), escape(label))) if label else ""
        name = "Dynamic connector" if begin_vid else "Line"
        xml = ('<Shape ID="%d" NameU="%s" Name="%s" Type="Shape" LineStyle="0" FillStyle="0" TextStyle="0">%s%s%s'
               '</Shape>' % (vid, name, name, "".join(cells), geom, text))
        self.shapes.append((1, xml))
        if begin_vid and end_vid:
            self.connects += [(vid, "BeginX", begin_vid), (vid, "EndX", end_vid)]
        # link label at the middle, port labels near each end
        size = c.get("font", 9)
        L = render.path_length(pts)
        for text, d in ((c.get("src_label", ""), min(22, L * 0.3)),
                        (c.get("dst_label", ""), max(L - 22, L * 0.7))):
            if text:
                x, y = render.point_along(pts, d)
                self.add_text(text, x, y, size, c.get("text_color", "#1a1a1a"))

    def add_text(self, text, x, y, size, color):
        lines = text.split("\n")
        tw = max(len(l) for l in lines) * size * 0.6 / DPI + 0.08
        th = len(lines) * size * render.LINE_H / DPI + 0.02
        cells = [cell("PinX", self.X(x)), cell("PinY", self.Y(y)), cell("Width", tw), cell("Height", th),
                 cell("LocPinX", tw / 2), cell("LocPinY", th / 2), cell("FillForegnd", "#ffffff"),
                 cell("FillPattern", "1"), cell("LinePattern", "0"),
                 cell("TopMargin", 0), cell("BottomMargin", 0), cell("LeftMargin", 0.02), cell("RightMargin", 0.02)]
        xml = ('<Shape ID="%d" NameU="Label" Name="Label" Type="Shape" LineStyle="0" FillStyle="0" TextStyle="0">%s%s%s'
               '<Text>%s</Text></Shape>' % (self.new_id(), "".join(cells), self._char(size, color, False),
                                            self._para(1), escape(text)))
        self.shapes.append((3, xml))

    def xml(self):
        body = "".join(x for _, x in sorted(self.shapes, key=lambda t: t[0]))
        return ('<?xml version="1.0" encoding="utf-8" standalone="yes"?>\n'
                '<PageContents %s><Shapes>%s</Shapes>%s</PageContents>' % (NS, body, self._connects()))

    def _connects(self):
        if not self.connects:
            return ""
        return "<Connects>%s</Connects>" % "".join(
            '<Connect FromSheet="%d" FromCell="%s" FromPart="%d" ToSheet="%d" ToCell="PinX" ToPart="3"/>'
            % (line, end, 9 if end == "BeginX" else 12, shape) for line, end, shape in self.connects)

    def rels(self, first_media):
        rows = "".join('<Relationship Id="rId%d" Type="http://schemas.openxmlformats.org/officeDocument/2006/'
                       'relationships/image" Target="../media/image%d.png"/>' % (i + 1, first_media + i)
                       for i in range(len(self.media)))
        return ('<?xml version="1.0" encoding="utf-8" standalone="yes"?>\n<Relationships xmlns="http://schemas.'
                'openxmlformats.org/package/2006/relationships">%s</Relationships>' % rows)


def _icon_png(s, images, scale=3.0):
    """Render one device icon (without its label) to PNG bytes with a transparent background."""
    from PIL import Image
    W, H = max(1, int(s["w"] * scale)), max(1, int(s["h"] * scale))
    if s["kind"].startswith("img:"):
        im = images.pil(s["kind"][4:])
        if im is not None:
            im = im.resize((W, H), Image.LANCZOS)
            buf = io.BytesIO()
            im.save(buf, "PNG")
            return buf.getvalue()
    big = Image.new("RGBA", (W * 2, H * 2), (255, 255, 255, 0))
    b = render.PilBackend(big, scale * 2, -s["x"] * scale * 2, -s["y"] * scale * 2, images)
    render.draw_shape(b, s, labels=False)
    buf = io.BytesIO()
    big.resize((W, H), Image.LANCZOS).save(buf, "PNG")
    return buf.getvalue()


STYLE_CELLS = ("".join(cell(n, v) for n, v in (
    ("EnableLineProps", "1"), ("EnableFillProps", "1"), ("EnableTextProps", "1"), ("HideForApply", "0"),
    ("LineWeight", 0.01041666666666667), ("LineColor", "0"), ("LinePattern", "1"), ("Rounding", 0),
    ("EndTrigger", "2"), ("BeginArrow", "0"), ("EndArrow", "0"), ("LineCap", "0"), ("BeginArrowSize", "2"),
    ("EndArrowSize", "2"), ("FillForegnd", "1"), ("FillBkgnd", "0"), ("FillPattern", "1"),
    ("LeftMargin", 0.05555555555555555), ("RightMargin", 0.05555555555555555),
    ("TopMargin", 0.05555555555555555), ("BottomMargin", 0.05555555555555555),
    ("VerticalAlign", "1"), ("TextBkgnd", "0"))))


def export(doc, images, path):
    pages = []
    for p in doc["pages"]:
        vp = _Page(p, images)
        paths = dm.connector_paths(p)
        vids = {}
        for s in dm.draw_order(p):
            if s["kind"] in NATIVE:
                vids[s["id"]] = vp.add_native(s)
            else:
                vids[s["id"]] = vp.add_picture(s, _icon_png(s, images))
        for ln in p.get("lines", []):
            vp.add_line(ln, [tuple(q) for q in ln["pts"]])
        for c in p["conns"]:
            if c["id"] in paths:
                vp.add_line(c, paths[c["id"]], vids.get(c["src"]), vids.get(c["dst"]))
        pages.append(vp)

    z = zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED)
    hdr = '<?xml version="1.0" encoding="utf-8" standalone="yes"?>\n'
    rel_ns = 'xmlns="http://schemas.openxmlformats.org/package/2006/relationships"'
    over = "".join('<Override PartName="/visio/pages/page%d.xml" ContentType="application/vnd.ms-visio.page+xml"/>'
                   % (i + 1) for i in range(len(pages)))
    z.writestr("[Content_Types].xml", hdr + (
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Default Extension="png" ContentType="image/png"/>'
        '<Override PartName="/visio/document.xml" ContentType="application/vnd.ms-visio.drawing.main+xml"/>'
        '<Override PartName="/visio/pages/pages.xml" ContentType="application/vnd.ms-visio.pages+xml"/>'
        '%s'
        '<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>'
        '<Override PartName="/docProps/app.xml" ContentType="application/vnd.openxmlformats-officedocument.extended-properties+xml"/>'
        '</Types>') % over)
    z.writestr("_rels/.rels", hdr + (
        '<Relationships %s>'
        '<Relationship Id="rId1" Type="http://schemas.microsoft.com/visio/2010/relationships/document" Target="visio/document.xml"/>'
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>'
        '<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/extended-properties" Target="docProps/app.xml"/>'
        '</Relationships>') % rel_ns)
    z.writestr("docProps/core.xml", hdr + (
        '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>Network diagram</dc:title></cp:coreProperties>'))
    z.writestr("docProps/app.xml", hdr + (
        '<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties">'
        '<Application>Microsoft Visio</Application><Template></Template></Properties>'))
    z.writestr("visio/_rels/document.xml.rels", hdr + (
        '<Relationships %s><Relationship Id="rId1" Type="http://schemas.microsoft.com/visio/2010/relationships/pages" '
        'Target="pages/pages.xml"/></Relationships>') % rel_ns)
    z.writestr("visio/document.xml", hdr + (
        '<VisioDocument %s><DocumentSettings TopPage="0" DefaultTextStyle="0" DefaultLineStyle="0" '
        'DefaultFillStyle="0" DefaultGuideStyle="0"><GlueSettings>9</GlueSettings><SnapSettings>65847</SnapSettings>'
        '<SnapExtensions>34</SnapExtensions><SnapAngles/><DynamicGridEnabled>1</DynamicGridEnabled>'
        '<ProtectStyles>0</ProtectStyles><ProtectShapes>0</ProtectShapes><ProtectMasters>0</ProtectMasters>'
        '<ProtectBkgnds>0</ProtectBkgnds></DocumentSettings>'
        '<Colors><ColorEntry IX="0" RGB="#000000"/><ColorEntry IX="1" RGB="#FFFFFF"/></Colors>'
        '<FaceNames><FaceName NameU="Calibri" UnicodeRanges="-536859905 -1073732485 9 0" CharSets="536871423 0" '
        'Panos="2 15 5 2 2 2 4 3 2 4" Flags="325"/></FaceNames>'
        '<StyleSheets><StyleSheet ID="0" NameU="No Style" IsCustomNameU="1" Name="No Style" IsCustomName="1">%s'
        '<Section N="Character"><Row IX="0">%s%s%s</Row></Section></StyleSheet></StyleSheets>'
        '</VisioDocument>') % (NS, STYLE_CELLS, cell("Font", "Calibri"), cell("Color", "0"),
                               cell("Size", 0.1666666666666667, "PT")))
    page_rows, page_rels, media_no = [], [], 1
    for i, vp in enumerate(pages):
        page_rows.append(
            '<Page ID="%d" NameU="%s" Name="%s" ViewScale="1" ViewCenterX="%s" ViewCenterY="%s"><PageSheet '
            'LineStyle="0" FillStyle="0" TextStyle="0">%s%s%s%s%s</PageSheet><Rel r:id="rId%d"/></Page>'
            % (i, escape(vp.page["name"]), escape(vp.page["name"]), _f(vp.w / 2), _f(vp.h / 2),
               cell("PageWidth", vp.w), cell("PageHeight", vp.h), cell("PageScale", 1, "IN"),
               cell("DrawingScale", 1, "IN"), cell("DrawingSizeType", "0"), i + 1))
        page_rels.append('<Relationship Id="rId%d" Type="http://schemas.microsoft.com/visio/2010/relationships/page" '
                         'Target="page%d.xml"/>' % (i + 1, i + 1))
        z.writestr("visio/pages/page%d.xml" % (i + 1), vp.xml())
        if vp.media:
            z.writestr("visio/pages/_rels/page%d.xml.rels" % (i + 1), vp.rels(media_no))
            for png in vp.media:
                z.writestr("visio/media/image%d.png" % media_no, png)
                media_no += 1
    z.writestr("visio/pages/pages.xml", hdr + '<Pages %s>%s</Pages>' % (NS, "".join(page_rows)))
    z.writestr("visio/pages/_rels/pages.xml.rels", hdr + '<Relationships %s>%s</Relationships>'
               % (rel_ns, "".join(page_rels)))
    z.close()
    return sum(len(vp.shapes) for vp in pages), len(pages)
