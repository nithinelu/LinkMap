"""LinkMap - a Visio-style editor for network diagrams.

Drag devices from the stencil palette, link them with connectors (Ctrl+3),
group them in zones, label interfaces and IPs, then export PNG / SVG / PDF,
copy the page to the clipboard, or export a device/link inventory to Excel.
"""
import base64
import copy
import json
import math
import os
import sys
import tkinter as tk
from tkinter import ttk, filedialog, messagebox, simpledialog, colorchooser

import diagram_model as dm
import render
import theme
from stencils import STENCILS, CATEGORIES

APP_NAME = "LinkMap"
APP_VERSION = "2.0.0"
AUTHOR = "Nithin Eluvathingal"
LICENSE_NAME = "MIT License"
COPYRIGHT_YEAR = "2026"
FILE_EXT = ".netdiag"
HERE = os.path.dirname(os.path.abspath(__file__))
ICON_DIR = os.path.join(HERE, "icons")
SETTINGS_DIR = os.path.join(os.environ.get("APPDATA", HERE), APP_NAME)
SETTINGS_FILE = os.path.join(SETTINGS_DIR, "settings.json")
# settings from before the rename to LinkMap, used once if LinkMap has none yet
OLD_SETTINGS_FILE = os.path.join(os.environ.get("APPDATA", HERE), "Network Diagram Designer", "settings.json")
GRID = 10
SEL = "#1a6fd1"
UNDO_LIMIT = 80
CUSTOM = "Custom icons"
HW_PREFIX = "HW - "             # icon folders made from Cisco product stencils
HW_GROUP = "Hardware panels"
TEXT_INPUTS = (tk.Entry, tk.Text, tk.Spinbox, ttk.Entry, ttk.Spinbox, ttk.Combobox)
KIND_BY_NAME = {v["name"]: k for k, v in STENCILS.items()}


def load_settings():
    for path in (SETTINGS_FILE, OLD_SETTINGS_FILE):
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            continue
    return {}


def save_settings(data):
    try:
        os.makedirs(SETTINGS_DIR, exist_ok=True)
        with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=1)
    except OSError:
        pass


def snap(v, on=True):
    return round(v / GRID) * GRID if on else v


class App:
    def __init__(self, root, path=None):
        self.root = root
        self.settings = load_settings()
        self.images = render.ImageStore()
        self.doc = dm.new_doc()
        self.page_idx = 0
        self.path = None
        self.modified = False
        self.zoom = 1.0
        self.sel = []                 # ordered ids (shapes and connectors)
        self.paths = {}               # connector id -> world points
        self.undo_stack, self.redo_stack = [], []
        self.drag = None
        self.clip = None
        self.paste_count = 0
        self._editor = None
        self._pal_drag = None
        self._prop_ids = []
        self._prop_loaded = {}
        self.region = (0, 0, 1600, 1100)

        self.tool = tk.StringVar(value="select")
        self.conn_style = tk.StringVar(value=self.settings.get("conn_style", "straight"))
        self.show_grid = tk.BooleanVar(value=self.settings.get("show_grid", True))
        self.snap_on = tk.BooleanVar(value=self.settings.get("snap", True))
        self.status = tk.StringVar()
        self.zoom_text = tk.StringVar(value="100%")
        self.pos_text = tk.StringVar()

        root.title(APP_NAME)
        try:
            root.iconbitmap(os.path.join(HERE, "app.ico"))
        except tk.TclError:
            pass
        root.geometry(self.settings.get("geometry", "1400x860"))
        if self.settings.get("zoomed", True):
            root.state("zoomed")
        self._styles()
        self._build_menu()
        self._build_toolbar()
        self._build_body()
        self._bind_keys()
        self._load_custom_icons()
        self.fill_palette()
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        self.tool.trace_add("write", lambda *a: self._tool_changed())

        if path and os.path.exists(path):
            root.after(50, lambda: self.open_file(path))
        else:
            root.after(50, self.redraw_all)
        self.rebuild_page_tabs()
        self.refresh_props()
        self.update_title()
        self.set_status("Drag devices from the left onto the page.  Ctrl+3 = connector tool, "
                        "middle-drag = pan, Ctrl+wheel = zoom.")

    # ================================================================= UI build
    def _styles(self):
        theme.apply(self.root)
        self.icon_font = theme.icon_font()

    def _cmd(self, fn):
        """Wrap a command so pending property edits are applied first."""
        def run(*_):
            self.end_edit(True)
            self.commit_props()
            fn()
            return "break"
        return run

    def _build_menu(self):
        m = tk.Menu(self.root)
        C = self._cmd

        f = tk.Menu(m, tearoff=0)
        f.add_command(label="New", accelerator="Ctrl+N", command=C(self.new_file))
        f.add_command(label="Open...", accelerator="Ctrl+O", command=C(self.open_dialog))
        imp = tk.Menu(f, tearoff=0)
        imp.add_command(label="Visio drawing (.vsdx)...", command=C(self.import_visio))
        imp.add_command(label="Device list / BOQ (Excel or CSV)...", command=C(self.import_devices))
        f.add_cascade(label="Import", menu=imp)
        f.add_command(label="Save", accelerator="Ctrl+S", command=C(self.save))
        f.add_command(label="Save As...", accelerator="Ctrl+Shift+S", command=C(self.save_as))
        f.add_separator()
        f.add_command(label="Export page as PNG...", command=C(self.export_png))
        f.add_command(label="Export page as SVG...", command=C(self.export_svg))
        f.add_command(label="Export all pages to PDF...", command=C(self.export_pdf))
        f.add_command(label="Export as Visio drawing (.vsdx)...", command=C(self.export_vsdx))
        f.add_command(label="Copy page as image", accelerator="Ctrl+Shift+C", command=C(self.copy_image))
        f.add_separator()
        f.add_command(label="Export device/link inventory to Excel...", command=C(self.export_inventory))
        f.add_separator()
        f.add_command(label="Exit", command=self.on_close)
        m.add_cascade(label="File", menu=f)

        e = tk.Menu(m, tearoff=0)
        e.add_command(label="Undo", accelerator="Ctrl+Z", command=C(self.undo))
        e.add_command(label="Redo", accelerator="Ctrl+Y", command=C(self.redo))
        e.add_separator()
        e.add_command(label="Cut", accelerator="Ctrl+X", command=C(self.cut))
        e.add_command(label="Copy", accelerator="Ctrl+C", command=C(self.copy))
        e.add_command(label="Paste", accelerator="Ctrl+V", command=C(self.paste))
        e.add_command(label="Duplicate", accelerator="Ctrl+D", command=C(self.duplicate))
        e.add_command(label="Delete", accelerator="Del", command=C(self.delete_selected))
        e.add_separator()
        e.add_command(label="Edit label", accelerator="F2", command=C(self.edit_selected_label))
        e.add_command(label="Select all", accelerator="Ctrl+A", command=C(self.select_all))
        m.add_cascade(label="Edit", menu=e)

        a = tk.Menu(m, tearoff=0)
        a.add_command(label="Bring to front", accelerator="Ctrl+Shift+F", command=C(self.bring_front))
        a.add_command(label="Send to back", accelerator="Ctrl+Shift+B", command=C(self.send_back))
        a.add_separator()
        for label, how in (("Align left", "left"), ("Align centre", "hcenter"), ("Align right", "right"),
                           ("Align top", "top"), ("Align middle", "vcenter"), ("Align bottom", "bottom")):
            a.add_command(label=label, command=C(lambda h=how: self.align(h)))
        a.add_separator()
        a.add_command(label="Distribute horizontally", command=C(lambda: self.distribute("h")))
        a.add_command(label="Distribute vertically", command=C(lambda: self.distribute("v")))
        a.add_command(label="Make same size", command=C(self.same_size))
        m.add_cascade(label="Arrange", menu=a)

        cm = tk.Menu(m, tearoff=0)
        cm.add_radiobutton(label="Pointer tool", accelerator="Ctrl+1", variable=self.tool, value="select")
        cm.add_radiobutton(label="Connector tool", accelerator="Ctrl+3", variable=self.tool, value="connect")
        cm.add_separator()
        cm.add_radiobutton(label="New connectors: straight", variable=self.conn_style, value="straight")
        cm.add_radiobutton(label="New connectors: right-angle", variable=self.conn_style, value="orthogonal")
        cm.add_separator()
        cm.add_command(label="Make selected straight", command=C(lambda: self.set_conn_field("style", "straight")))
        cm.add_command(label="Make selected right-angle",
                       command=C(lambda: self.set_conn_field("style", "orthogonal")))
        cm.add_command(label="Reverse selected", command=C(self.reverse_conns))
        m.add_cascade(label="Connectors", menu=cm)

        v = tk.Menu(m, tearoff=0)
        v.add_command(label="Zoom in", accelerator="Ctrl++", command=lambda: self.set_zoom(self.zoom * 1.25))
        v.add_command(label="Zoom out", accelerator="Ctrl+-", command=lambda: self.set_zoom(self.zoom / 1.25))
        v.add_command(label="Actual size", accelerator="Ctrl+0", command=lambda: self.set_zoom(1.0))
        v.add_command(label="Fit to window", accelerator="Ctrl+Shift+W", command=self.fit)
        v.add_separator()
        v.add_checkbutton(label="Show grid", variable=self.show_grid, command=self.redraw_all)
        v.add_checkbutton(label="Snap to grid", variable=self.snap_on)
        m.add_cascade(label="View", menu=v)

        p = tk.Menu(m, tearoff=0)
        p.add_command(label="New page", command=C(self.new_page))
        p.add_command(label="Duplicate page", command=C(self.duplicate_page))
        p.add_command(label="Rename page...", command=C(self.rename_page))
        p.add_command(label="Delete page", command=C(self.delete_page))
        m.add_cascade(label="Page", menu=p)

        h = tk.Menu(m, tearoff=0)
        h.add_command(label="How to use / shortcuts", command=self.show_help)
        h.add_separator()
        h.add_command(label="About %s" % APP_NAME, command=self.show_about)
        m.add_cascade(label="Help", menu=h)
        self.root.config(menu=m)

    def _build_toolbar(self):
        T = theme
        C = self._cmd
        # --- title band
        head = tk.Frame(self.root, bg=T.HEADER, height=38)
        head.pack(side="top", fill="x")
        head.pack_propagate(False)
        try:
            from PIL import Image, ImageTk
            im = Image.open(os.path.join(HERE, "app.ico"))
            im = im.convert("RGBA").resize((22, 22), Image.LANCZOS)
            self._logo = ImageTk.PhotoImage(im)
            tk.Label(head, image=self._logo, bg=T.HEADER).pack(side="left", padx=(12, 8))
        except Exception:
            pass
        tk.Label(head, text=APP_NAME, bg=T.HEADER, fg=T.HEADER_TEXT,
                 font=(T.UI_SEMI, 11)).pack(side="left")
        self.head_file = tk.Label(head, text="", bg=T.HEADER, fg=T.HEADER_MUTED, font=(T.UI, 10))
        self.head_file.pack(side="left", padx=(10, 0))
        hb = tk.Label(head, text=T.G["help"], font=(self.icon_font, 13), bg=T.HEADER, fg=T.HEADER_MUTED,
                      cursor="hand2")
        hb.pack(side="right", padx=14)
        hb.bind("<Button-1>", lambda e: self.show_help())
        hb.bind("<Enter>", lambda e: hb.configure(fg="#ffffff"))
        hb.bind("<Leave>", lambda e: hb.configure(fg=T.HEADER_MUTED))
        T.Tooltip(hb, "How to use / shortcuts")
        credit = tk.Label(head, text="© %s %s  ·  %s" % (COPYRIGHT_YEAR, AUTHOR, LICENSE_NAME),
                          bg=T.HEADER, fg=T.HEADER_MUTED, font=(T.UI, 9), cursor="hand2")
        credit.pack(side="right", padx=(0, 4))
        credit.bind("<Button-1>", lambda e: self.show_about())
        credit.bind("<Enter>", lambda e: credit.configure(fg="#ffffff"))
        credit.bind("<Leave>", lambda e: credit.configure(fg=T.HEADER_MUTED))
        T.Tooltip(credit, "About %s and its licence" % APP_NAME)

        # --- ribbon
        rib = tk.Frame(self.root, bg=T.SURFACE)
        rib.pack(side="top", fill="x")
        tk.Frame(self.root, bg=T.BORDER, height=1).pack(side="top", fill="x")
        B = T.IconButton
        g = T.ribbon_group(rib, "File")
        for glyph, text, cmd, tip in ((T.G["new"], "New", self.new_file, "New diagram (Ctrl+N)"),
                                      (T.G["open"], "Open", self.open_dialog, "Open a diagram (Ctrl+O)"),
                                      (T.G["save"], "Save", self.save, "Save (Ctrl+S)"),
                                      (T.G["download"], "Import", self._import_menu,
                                       "Build a diagram from a Visio drawing or a device list / BOQ")):
            B(g, glyph, text, C(cmd), tip).pack(side="left", pady=(4, 0))
        g = T.ribbon_group(rib, "Edit")
        for glyph, text, cmd, tip in ((T.G["undo"], "Undo", self.undo, "Undo (Ctrl+Z)"),
                                      (T.G["redo"], "Redo", self.redo, "Redo (Ctrl+Y)"),
                                      (T.G["copy"], "Duplicate", self.duplicate, "Duplicate selection (Ctrl+D)"),
                                      (T.G["delete"], "Delete", self.delete_selected, "Delete selection (Del)")):
            B(g, glyph, text, C(cmd), tip).pack(side="left", pady=(4, 0))
        g = T.ribbon_group(rib, "Tools")
        B(g, T.G["pointer"], "Pointer", None, "Select, move and resize (Ctrl+1)",
          variable=self.tool, value="select").pack(side="left", pady=(4, 0))
        B(g, T.G["link"], "Connector", None, "Drag from one shape to another to link them (Ctrl+3)",
          variable=self.tool, value="connect").pack(side="left", pady=(4, 0))
        seg = tk.Frame(g, bg=T.SURFACE)
        seg.pack(side="left", padx=(6, 2), pady=(6, 0))
        B(seg, "╱", "Straight", None, "New connectors are straight lines", self.conn_style,
          "straight", small=True).pack(side="top", fill="x")
        B(seg, "┐", "Right-angle", None, "New connectors bend at right angles", self.conn_style,
          "orthogonal", small=True).pack(side="top", fill="x")
        g = T.ribbon_group(rib, "Arrange")
        B(g, T.G["front"], "Front", C(self.bring_front), "Bring to front (Ctrl+Shift+F)").pack(side="left", pady=(4, 0))
        B(g, T.G["back"], "Back", C(self.send_back), "Send to back (Ctrl+Shift+B)").pack(side="left", pady=(4, 0))
        B(g, T.G["align"], "Align", lambda: self._align_menu(), "Align and distribute shapes"
          ).pack(side="left", pady=(4, 0))
        g = T.ribbon_group(rib, "Share")
        for glyph, text, cmd, tip in ((T.G["photo"], "PNG", self.export_png, "Export this page as a PNG image"),
                                      (T.G["copy"], "Copy image", self.copy_image,
                                       "Copy this page to the clipboard (paste into Word / PowerPoint / Outlook)"),
                                      (T.G["page"], "PDF", self.export_pdf, "Export all pages to one PDF"),
                                      (T.G["shapes"], "Visio", self.export_vsdx,
                                       "Export all pages as a Visio drawing (.vsdx)"),
                                      (T.G["excel"], "Inventory", self.export_inventory,
                                       "Export devices and links to Excel")):
            B(g, glyph, text, C(cmd), tip).pack(side="left", pady=(4, 0))

    def _align_menu(self):
        C = self._cmd
        m = tk.Menu(self.root, tearoff=0)
        for label, how in (("Align left", "left"), ("Align centre", "hcenter"), ("Align right", "right"),
                           ("Align top", "top"), ("Align middle", "vcenter"), ("Align bottom", "bottom")):
            m.add_command(label=label, command=C(lambda h=how: self.align(h)))
        m.add_separator()
        m.add_command(label="Distribute horizontally", command=C(lambda: self.distribute("h")))
        m.add_command(label="Distribute vertically", command=C(lambda: self.distribute("v")))
        m.add_command(label="Make same size", command=C(self.same_size))
        x, y = self.root.winfo_pointerxy()
        m.tk_popup(x, y)

    def _build_body(self):
        T = theme
        body = ttk.PanedWindow(self.root, orient="horizontal")
        body.pack(side="top", fill="both", expand=True)

        # palette
        pal = tk.Frame(body, bg=T.SURFACE, width=236)
        body.add(pal, weight=0)
        top = tk.Frame(pal, bg=T.SURFACE)
        top.pack(fill="x", padx=10, pady=(10, 6))
        hrow = tk.Frame(top, bg=T.SURFACE)
        hrow.pack(fill="x")
        tk.Label(hrow, text=T.G["shapes"], font=(self.icon_font, 12), bg=T.SURFACE, fg=T.ACCENT).pack(side="left")
        tk.Label(hrow, text="Shapes", font=(T.UI_SEMI, 12), bg=T.SURFACE, fg=T.TEXT).pack(side="left", padx=6)
        box = tk.Frame(top, bg=T.SURFACE, highlightthickness=1, highlightbackground=T.BORDER,
                       highlightcolor=T.ACCENT)
        box.pack(fill="x", pady=(8, 0))
        tk.Label(box, text=T.G["search"], font=(self.icon_font, 10), bg=T.SURFACE, fg=T.MUTED).pack(side="left",
                                                                                                    padx=(7, 2))
        self.pal_search = tk.StringVar()
        ent = tk.Entry(box, textvariable=self.pal_search, relief="flat", bd=0, bg=T.SURFACE, fg=T.TEXT,
                       font=(T.UI, 9), insertbackground=T.TEXT)
        ent.pack(side="left", fill="x", expand=True, ipady=5)
        ent.bind("<FocusIn>", lambda e: box.configure(highlightbackground=T.ACCENT), add="+")
        ent.bind("<FocusOut>", lambda e: box.configure(highlightbackground=T.BORDER), add="+")
        self._placeholder(ent, self.pal_search, "Search shapes and icons")
        self.pal_search.trace_add("write", lambda *a: self._search_soon())
        tk.Frame(pal, bg=T.BORDER, height=1).pack(fill="x")
        wrap = tk.Frame(pal, bg=T.BG)
        wrap.pack(fill="both", expand=True)
        self.pal_canvas = tk.Canvas(wrap, width=226, highlightthickness=0, bg=T.BG)
        sb = ttk.Scrollbar(wrap, orient="vertical", command=self.pal_canvas.yview)
        self.pal_canvas.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.pal_canvas.pack(side="left", fill="both", expand=True)
        self.pal_inner = tk.Frame(self.pal_canvas, bg=T.BG)
        self.pal_canvas.create_window(0, 0, window=self.pal_inner, anchor="nw")
        self.pal_inner.bind("<Configure>", lambda e: self.pal_canvas.configure(
            scrollregion=self.pal_canvas.bbox("all")))

        # drawing area
        mid = tk.Frame(body, bg=T.DESK)
        body.add(mid, weight=1)
        cv_wrap = tk.Frame(mid, bg=T.DESK)
        cv_wrap.pack(fill="both", expand=True)
        self.canvas = tk.Canvas(cv_wrap, bg=T.DESK, highlightthickness=0,
                                xscrollincrement=20, yscrollincrement=20)
        hs = ttk.Scrollbar(cv_wrap, orient="horizontal", command=self.canvas.xview)
        vs = ttk.Scrollbar(cv_wrap, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(xscrollcommand=hs.set, yscrollcommand=vs.set)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        vs.grid(row=0, column=1, sticky="ns")
        hs.grid(row=1, column=0, sticky="ew")
        cv_wrap.rowconfigure(0, weight=1)
        cv_wrap.columnconfigure(0, weight=1)

        # page tabs + status bar
        tk.Frame(mid, bg=T.BORDER, height=1).pack(fill="x")
        self.page_bar = tk.Frame(mid, bg=T.BG)
        self.page_bar.pack(fill="x")
        tk.Frame(mid, bg=T.BORDER, height=1).pack(fill="x")
        sbar = tk.Frame(mid, bg=T.SURFACE)
        sbar.pack(fill="x")
        tk.Label(sbar, text=T.G["info"], font=(self.icon_font, 9), bg=T.SURFACE, fg=T.ACCENT).pack(
            side="left", padx=(10, 4), pady=4)
        tk.Label(sbar, textvariable=self.status, bg=T.SURFACE, fg=T.MUTED, font=(T.UI, 8)).pack(side="left")
        zf = tk.Frame(sbar, bg=T.SURFACE)
        zf.pack(side="right", padx=(0, 10))

        def zbtn(glyph, cmd, tip):
            b = tk.Label(zf, text=glyph, font=(self.icon_font, 10), bg=T.SURFACE, fg=T.ICON, cursor="hand2",
                         padx=4)
            b.bind("<Button-1>", lambda e: cmd())
            b.bind("<Enter>", lambda e: b.configure(fg=T.ACCENT))
            b.bind("<Leave>", lambda e: b.configure(fg=T.ICON))
            T.Tooltip(b, tip)
            return b
        zbtn(T.G["fit"], self.fit, "Fit the diagram to the window (Ctrl+Shift+W)").pack(side="right", padx=(6, 0))
        tk.Label(zf, textvariable=self.zoom_text, width=5, bg=T.SURFACE, fg=T.TEXT,
                 font=(T.UI, 8)).pack(side="right")
        zbtn(T.G["zoom_in"], lambda: self.set_zoom(self.zoom * 1.25), "Zoom in (Ctrl++)").pack(side="right")
        self.zoom_scale = tk.Canvas(zf, width=120, height=18, bg=T.SURFACE, highlightthickness=0,
                                    cursor="hand2")
        self.zoom_scale.pack(side="right", padx=2)
        self.zoom_scale.bind("<Button-1>", self._zoom_slider)
        self.zoom_scale.bind("<B1-Motion>", self._zoom_slider)
        self.zoom_scale.bind("<ButtonRelease-1>", lambda e: self._paint_zoom_slider())
        T.Tooltip(self.zoom_scale, "Zoom (10% - 500%)")
        zbtn(T.G["zoom_out"], lambda: self.set_zoom(self.zoom / 1.25), "Zoom out (Ctrl+-)").pack(side="right")
        tk.Frame(sbar, bg=T.BORDER, width=1).pack(side="right", fill="y", pady=4, padx=8)
        tk.Label(sbar, textvariable=self.pos_text, bg=T.SURFACE, fg=T.MUTED, font=(T.UI, 8), width=16,
                 anchor="e").pack(side="right")

        c = self.canvas
        c.bind("<ButtonPress-1>", self.on_press)
        c.bind("<B1-Motion>", self.on_drag)
        c.bind("<ButtonRelease-1>", self.on_release)
        c.bind("<Double-Button-1>", self.on_double)
        c.bind("<ButtonPress-3>", self.on_context)
        c.bind("<ButtonPress-2>", lambda e: (c.scan_mark(e.x, e.y), c.config(cursor="fleur")))
        c.bind("<B2-Motion>", lambda e: c.scan_dragto(e.x, e.y, gain=1))
        c.bind("<ButtonRelease-2>", lambda e: c.config(cursor=self._cursor()))
        c.bind("<Motion>", self.on_motion)
        c.bind("<Leave>", lambda e: c.delete("hover"))
        self.root.bind_all("<MouseWheel>", self.on_wheel)

        # properties
        self.props = tk.Frame(body, bg=T.BG, width=290)
        body.add(self.props, weight=0)
        self._build_props()

        def place_sashes(_=None):
            W = body.winfo_width()
            if W > 900:
                body.sashpos(0, 238)
                body.sashpos(1, W - 300)
                body.unbind("<Configure>")
        body.bind("<Configure>", place_sashes)

    ZOOM_LO, ZOOM_HI = -1.0, math.log10(5)

    def _zoom_slider(self, e):
        """Click or drag on the zoom slider (log scale 10% .. 500%, 100% in the middle-ish)."""
        w = self.zoom_scale.winfo_width() - 14
        t = max(0.0, min(1.0, (e.x - 7) / w))
        z = 10 ** (self.ZOOM_LO + t * (self.ZOOM_HI - self.ZOOM_LO))
        if abs(z - 1) < 0.06:
            z = 1.0       # snap to 100%
        if abs(z - self.zoom) / self.zoom > 0.01:
            self.set_zoom(z)

    def _paint_zoom_slider(self):
        c = self.zoom_scale
        c.delete("all")
        w = int(c.cget("width"))
        x0, x1, y = 7, w - 7, 9
        t = (math.log10(self.zoom) - self.ZOOM_LO) / (self.ZOOM_HI - self.ZOOM_LO)
        kx = x0 + max(0.0, min(1.0, t)) * (x1 - x0)
        mid = x0 + (0 - self.ZOOM_LO) / (self.ZOOM_HI - self.ZOOM_LO) * (x1 - x0)
        c.create_line(x0, y, x1, y, fill="#d5dce5", width=3, capstyle="round")
        c.create_line(x0, y, kx, y, fill=theme.ACCENT, width=3, capstyle="round")
        c.create_line(mid, y - 4, mid, y + 4, fill="#aab5c3")
        c.create_oval(kx - 6, y - 6, kx + 6, y + 6, fill="#ffffff", outline=theme.ACCENT, width=2)

    def _placeholder(self, entry, var, text):
        def show(*_):
            if not var.get():
                entry.configure(foreground="#9aa6b4")
                var.set(text)
                entry._ph = True

        def hide(*_):
            if getattr(entry, "_ph", False):
                entry._ph = False
                var.set("")
                entry.configure(foreground=theme.TEXT)
        entry.bind("<FocusIn>", hide, add="+")
        entry.bind("<FocusOut>", show, add="+")
        entry._ph_text = text
        show()

    def _tooltip(self, widget, text):
        theme.Tooltip(widget, text)

    # ---------------------------------------------------------------- properties panel
    def _build_props(self):
        T = theme
        P = self.props
        head = tk.Frame(P, bg=T.SURFACE)
        head.pack(fill="x")
        tk.Frame(P, bg=T.BORDER, height=1).pack(fill="x")
        hrow = tk.Frame(head, bg=T.SURFACE)
        hrow.pack(fill="x", padx=12, pady=(10, 0))
        self.prop_icon = tk.Label(hrow, text=T.G["edit"], font=(self.icon_font, 12), bg=T.SURFACE, fg=T.ACCENT)
        self.prop_icon.pack(side="left")
        self.prop_title = tk.Label(hrow, text="Properties", font=(T.UI_SEMI, 12), bg=T.SURFACE, fg=T.TEXT)
        self.prop_title.pack(side="left", padx=6)
        self.prop_hint = tk.Label(head, text="Select a shape or connector.", font=(T.UI, 8), bg=T.SURFACE,
                                  fg=T.MUTED, wraplength=262, justify="left", anchor="w")
        self.prop_hint.pack(fill="x", padx=12, pady=(2, 10))
        content = tk.Frame(P, bg=T.BG)
        content.pack(fill="both", expand=True, padx=10, pady=10)
        self.vars = {}
        self.colors = {}
        self.color_btns = {}

        def lab(frame, text, r):
            tk.Label(frame, text=text, bg=T.SURFACE, fg=T.MUTED, font=(T.UI, 8), anchor="w").grid(
                row=r, column=0, sticky="nw", pady=3, padx=(0, 8))

        def row(frame, r, label, widget):
            lab(frame, label, r)
            widget.grid(row=r, column=1, sticky="ew", pady=3)
            return widget

        # --- empty state
        ef = self.empty_frame = tk.Frame(content, bg=T.BG)
        tk.Label(ef, text=T.G["touch"], font=(self.icon_font, 30), bg=T.BG, fg="#b7c3d1").pack(pady=(30, 6))
        tk.Label(ef, text="Nothing selected", font=(T.UI_SEMI, 11), bg=T.BG, fg=T.TEXT).pack()
        self.empty_text = tk.Label(ef, text="Click a device or link to see its details here.",
                                   font=(T.UI, 9), bg=T.BG, fg=T.MUTED, wraplength=240)
        self.empty_text.pack(pady=(2, 18))
        tips = T.card(ef, "Quick tips")
        for i, (k, d) in enumerate((("Drag", "a shape from the left onto the page"),
                                    ("Ctrl+3", "connector tool, drag between devices"),
                                    ("Double-click", "rename a device or link"),
                                    ("Ctrl+wheel", "zoom;  middle-drag to pan"),
                                    ("Ctrl+D", "duplicate;  arrows nudge"))):
            tk.Label(tips, text=k, bg=T.ACCENT_SOFT, fg=T.ACCENT_DARK, font=(T.UI_SEMI, 8), padx=5).grid(
                row=i, column=0, sticky="w", pady=2)
            tk.Label(tips, text=d, bg=T.SURFACE, fg=T.TEXT, font=(T.UI, 8), anchor="w", wraplength=150,
                     justify="left").grid(row=i, column=1, sticky="w", padx=(6, 0), pady=2)

        # --- shape panel
        sf = self.shape_frame = tk.Frame(content, bg=T.BG)
        d = T.card(sf, "Details")
        self.vars["kind"] = tk.StringVar()
        self.kind_cb = row(d, 0, "Type", ttk.Combobox(d, textvariable=self.vars["kind"], state="readonly",
                                                      values=[STENCILS[k]["name"] for k in STENCILS]))
        self.kind_cb.bind("<<ComboboxSelected>>", lambda e: self.commit_props())
        self.label_txt = row(d, 1, "Label", self._text(d, 2))
        for i, (key, text) in enumerate((("ip", "IP address"), ("model", "Model"), ("serial", "Serial no."),
                                         ("location", "Location")), start=2):
            self.vars[key] = tk.StringVar()
            self._entry_commit(row(d, i, text, ttk.Entry(d, textvariable=self.vars[key])))
        self.notes_txt = row(d, 6, "Notes", self._text(d, 3))
        self.vars["show_ip"] = tk.BooleanVar()
        row(d, 7, "", ttk.Checkbutton(d, text="Show IP under the label", variable=self.vars["show_ip"],
                                      command=self.commit_props))

        a = T.card(sf, "Appearance")
        crow = tk.Frame(a, bg=T.SURFACE)
        for key, text in (("fill", "Fill"), ("line", "Line"), ("text_color", "Text")):
            self.color_btns[key] = self._color_button(crow, key, text)
            self.color_btns[key].master.pack(side="left", padx=(0, 10))
        row(a, 0, "Colours", crow)
        frow = tk.Frame(a, bg=T.SURFACE)
        self.vars["font"] = tk.StringVar()
        self._entry_commit(self._spin(frow, self.vars["font"], 6, 48)).pack(side="left")
        self.vars["bold"] = tk.BooleanVar()
        ttk.Checkbutton(frow, text="Bold", variable=self.vars["bold"],
                        command=self.commit_props).pack(side="left", padx=10)
        row(a, 1, "Font size", frow)
        self.vars["lw"] = tk.StringVar()
        row(a, 2, "Line width", self._entry_commit(self._spin(a, self.vars["lw"], 0, 8, 0.5)))

        p = T.card(sf, "Position and size")
        grow = tk.Frame(p, bg=T.SURFACE)
        grow.grid(row=0, column=0, columnspan=2, sticky="ew")
        for i, key in enumerate(("x", "y", "w", "h")):
            tk.Label(grow, text=key.upper(), bg=T.SURFACE, fg=T.MUTED, font=(T.UI_SEMI, 8)).grid(
                row=0, column=i, sticky="w", padx=(0 if i == 0 else 6, 0))
            self.vars[key] = tk.StringVar()
            self._entry_commit(ttk.Entry(grow, textvariable=self.vars[key], width=6)).grid(
                row=1, column=i, sticky="ew", padx=(0 if i == 0 else 6, 0))
            grow.columnconfigure(i, weight=1)

        # --- connector panel
        cf = self.conn_frame = tk.Frame(content, bg=T.BG)
        d = T.card(cf, "Link")
        self.conn_ends = tk.Label(d, text="", bg=T.ACCENT_SOFT, fg=T.ACCENT_DARK, font=(T.UI_SEMI, 8),
                                  anchor="w", padx=6, pady=3, wraplength=240, justify="left")
        self.conn_ends.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 6))
        for i, (key, text) in enumerate((("c_label", "Label"), ("src_label", "From port"),
                                         ("dst_label", "To port")), start=1):
            self.vars[key] = tk.StringVar()
            self._entry_commit(row(d, i, text, ttk.Entry(d, textvariable=self.vars[key])))
        a = T.card(cf, "Line style")
        for i, (key, text, values) in enumerate((("style", "Routing", ("straight", "orthogonal")),
                                                 ("dash", "Pattern", tuple(render.DASHES)),
                                                 ("arrow", "Arrows", ("none", "end", "start", "both")))):
            self.vars[key] = tk.StringVar()
            w = row(a, i, text, ttk.Combobox(a, textvariable=self.vars[key], state="readonly", values=values))
            w.bind("<<ComboboxSelected>>", lambda e: self.commit_props())
        crow2 = tk.Frame(a, bg=T.SURFACE)
        for key, text in (("color", "Line"), ("c_text_color", "Text")):
            self.color_btns[key] = self._color_button(crow2, key, text)
            self.color_btns[key].master.pack(side="left", padx=(0, 10))
        row(a, 3, "Colours", crow2)
        self.vars["width"] = tk.StringVar()
        row(a, 4, "Width", self._entry_commit(self._spin(a, self.vars["width"], 0.5, 10, 0.5)))
        self.vars["c_font"] = tk.StringVar()
        row(a, 5, "Font size", self._entry_commit(self._spin(a, self.vars["c_font"], 6, 36)))
        ttk.Button(cf, text="⇄  Reverse direction", command=self._cmd(self.reverse_conns)).pack(anchor="w")

    def _text(self, parent, height):
        t = tk.Text(parent, height=height, width=24, wrap="word", font=(theme.UI, 9), relief="flat", bd=0,
                    highlightthickness=1, highlightbackground=theme.BORDER, highlightcolor=theme.ACCENT,
                    padx=5, pady=3, undo=True, fg=theme.TEXT, insertbackground=theme.TEXT)
        t.bind("<FocusOut>", lambda e: self.commit_props())
        return t

    def _spin(self, parent, var, lo, hi, inc=1):
        return ttk.Spinbox(parent, from_=lo, to=hi, increment=inc, textvariable=var, width=6,
                           command=self.commit_props)

    def _entry_commit(self, w):
        w.bind("<Return>", lambda e: self.commit_props())
        w.bind("<FocusOut>", lambda e: self.commit_props())
        return w

    def _color_button(self, parent, key, text=""):
        """Colour swatch with a caption; returns the swatch (its .master is the holder frame)."""
        holder = tk.Frame(parent, bg=theme.SURFACE, cursor="hand2")
        sw = tk.Label(holder, width=2, bg="#ffffff", highlightthickness=1,
                      highlightbackground="#b9c6d6", cursor="hand2")
        sw.pack(side="left", ipady=1)
        if text:
            cap = tk.Label(holder, text=text, bg=theme.SURFACE, fg=theme.TEXT, font=(theme.UI, 8), cursor="hand2")
            cap.pack(side="left", padx=(4, 0))
            cap.bind("<Button-1>", lambda e: self._pick_color(key))
        sw.bind("<Button-1>", lambda e: self._pick_color(key))
        sw.bind("<Enter>", lambda e: sw.configure(highlightbackground=theme.ACCENT))
        sw.bind("<Leave>", lambda e: sw.configure(highlightbackground="#b9c6d6"))
        return sw

    def _pick_color(self, key):
        if not self._prop_ids:
            return
        cur = self.colors.get(key) or "#ffffff"
        res = colorchooser.askcolor(cur, parent=self.root, title="Choose colour")
        if res and res[1]:
            self.colors[key] = res[1]
            self.color_btns[key].configure(bg=res[1])
            self.commit_props()

    # ================================================================= helpers
    @property
    def page(self):
        return self.doc["pages"][self.page_idx]

    def by_id(self):
        d = {s["id"]: s for s in self.page["shapes"]}
        d.update({c["id"]: c for c in self.page["conns"]})
        d.update({ln["id"]: ln for ln in self.page.get("lines", [])})
        return d

    def sel_lines(self):
        d = {ln["id"]: ln for ln in self.page.get("lines", [])}
        return [d[i] for i in self.sel if i in d]

    def sel_shapes(self):
        d = {s["id"]: s for s in self.page["shapes"]}
        return [d[i] for i in self.sel if i in d]

    def sel_conns(self):
        d = {c["id"]: c for c in self.page["conns"]}
        return [d[i] for i in self.sel if i in d]

    def world(self, e):
        return self.canvas.canvasx(e.x) / self.zoom, self.canvas.canvasy(e.y) / self.zoom

    def set_status(self, text):
        self.status.set(text)

    def _cursor(self):
        return "crosshair" if self.tool.get() == "connect" else ""

    def _tool_changed(self):
        self.canvas.config(cursor=self._cursor())
        self.canvas.delete("hover")
        if self.tool.get() == "connect":
            self.set_status("Connector tool: drag from one shape to another.  Esc returns to the pointer.")
        else:
            self.set_status("Pointer tool.")

    def update_title(self):
        name = os.path.basename(self.path) if self.path else "Untitled"
        self.root.title("%s%s - %s" % ("*" if self.modified else "", name, APP_NAME))
        if hasattr(self, "head_file"):
            self.head_file.configure(text="—   %s%s" % (name, "  • unsaved" if self.modified else ""))

    def snapshot(self):
        return json.dumps({"doc": self.doc, "page": self.page_idx})

    def push_undo(self, snap=None):
        self.undo_stack.append(snap or self.snapshot())
        if len(self.undo_stack) > UNDO_LIMIT:
            del self.undo_stack[0]
        self.redo_stack.clear()
        if not self.modified:
            self.modified = True
            self.update_title()

    def _restore(self, snap):
        data = json.loads(snap)
        self.doc = data["doc"]
        self.page_idx = min(data["page"], len(self.doc["pages"]) - 1)
        for k, v in self.doc.get("images", {}).items():
            self.images.register(k, v)
        ids = self.by_id()
        self.sel = [i for i in self.sel if i in ids]
        self.rebuild_page_tabs()
        self.redraw_all()
        self.refresh_props()

    def undo(self):
        if not self.undo_stack:
            return self.set_status("Nothing to undo.")
        self.redo_stack.append(self.snapshot())
        self._restore(self.undo_stack.pop())
        self.modified = True
        self.update_title()

    def redo(self):
        if not self.redo_stack:
            return self.set_status("Nothing to redo.")
        self.undo_stack.append(self.snapshot())
        self._restore(self.redo_stack.pop())
        self.modified = True
        self.update_title()

    # ================================================================= drawing
    def redraw_all(self):
        self.cancel_edit()
        c = self.canvas
        c.delete("all")
        self.paths = dm.connector_paths(self.page)
        self._update_region()
        self._draw_paper()
        b = render.TkBackend(c, self.zoom, images=self.images)
        for s in dm.draw_order(self.page):
            b.tags = (s["id"], "cont" if dm.is_container(s) else "shape")
            render.draw_shape(b, s)
        for ln in self.page.get("lines", []):
            b.tags = (ln["id"], "conn")
            render.draw_connector(b, ln, [tuple(q) for q in ln["pts"]])
        for cn in self.page["conns"]:
            if cn["id"] in self.paths:
                b.tags = (cn["id"], "conn")
                render.draw_connector(b, cn, self.paths[cn["id"]])
        self.restack()
        self.draw_overlay()
        self._hover_id = None
        self.zoom_text.set("%d%%" % round(self.zoom * 100))
        if hasattr(self, "zoom_scale"):
            self._paint_zoom_slider()

    def redraw_shape(self, s):
        self.canvas.delete(s["id"])
        b = render.TkBackend(self.canvas, self.zoom, images=self.images)
        b.tags = (s["id"], "cont" if dm.is_container(s) else "shape")
        render.draw_shape(b, s)

    def redraw_conns_for(self, shape_ids):
        self.paths = dm.connector_paths(self.page)
        b = render.TkBackend(self.canvas, self.zoom, images=self.images)
        for cn in self.page["conns"]:
            if cn["src"] in shape_ids or cn["dst"] in shape_ids:
                self.canvas.delete(cn["id"])
                b.tags = (cn["id"], "conn")
                render.draw_connector(b, cn, self.paths[cn["id"]])

    def restack(self):
        c = self.canvas
        shapes = dm.draw_order(self.page)
        for s in reversed([s for s in shapes if dm.is_container(s)]):
            c.tag_lower(s["id"])
        c.tag_lower("grid")
        c.tag_raise("conn")
        for s in shapes:
            if not dm.is_container(s):
                c.tag_raise(s["id"])
        c.tag_raise("overlay")

    def _update_region(self):
        bb = dm.page_bbox(self.page, self.paths) or (0, 0, 0, 0)
        self.paper = (min(bb[0] - 40, 0), min(bb[1] - 40, 0), max(bb[2] + 40, 1600), max(bb[3] + 40, 1100))
        x0, y0, x1, y1 = self.paper
        self.region = (x0 - 300, y0 - 300, x1 + 300, y1 + 300)
        z = self.zoom
        self.canvas.config(scrollregion=tuple(v * z for v in self.region))

    def _draw_paper(self):
        """White sheet with a soft shadow on the grey desk, the grid on the sheet, and an empty-page hint."""
        c, z = self.canvas, self.zoom
        x0, y0, x1, y1 = (v * z for v in self.paper)
        for off, col in ((7, "#d3dae3"), (4, "#c9d1db"), (2, "#bcc6d2")):
            c.create_rectangle(x0 + off, y0 + off, x1 + off, y1 + off, fill=col, outline="", tags="grid")
        c.create_rectangle(x0, y0, x1, y1, fill="#ffffff", outline="#c3ccd7", tags="grid")
        if self.show_grid.get():
            step = 20
            while step * z < 12:
                step *= 2
            px0, py0, px1, py1 = self.paper
            x = math.ceil(px0 / step) * step
            while x < px1:
                major = (x // step) % 5 == 0
                c.create_line(x * z, y0 + 1, x * z, y1 - 1, fill="#e3e9f0" if major else "#f1f4f8", tags="grid")
                x += step
            y = math.ceil(py0 / step) * step
            while y < py1:
                major = (y // step) % 5 == 0
                c.create_line(x0 + 1, y * z, x1 - 1, y * z, fill="#e3e9f0" if major else "#f1f4f8", tags="grid")
                y += step
        if not self.page["shapes"]:
            cx, cy = self.view_center() if c.winfo_ismapped() else (700, 400)
            cx = min(max(cx, self.paper[0] + 250), self.paper[2] - 250)
            cy = min(max(cy, self.paper[1] + 150), self.paper[3] - 150)
            X, Y = cx * z, cy * z
            c.create_text(X, Y - 46, text=theme.G["network"], font=(self.icon_font, 40), fill="#c3cfdc",
                          tags="grid")
            c.create_text(X, Y + 10, text="Start your diagram", font=(theme.UI_SEMI, 15), fill="#5f7085",
                          tags="grid")
            c.create_text(X, Y + 38, text="Drag devices from the Shapes panel onto the page, then press Ctrl+3 "
                          "to draw links.", font=(theme.UI, 10), fill="#8a97a8", tags="grid")

    def draw_overlay(self):
        c, z = self.canvas, self.zoom
        c.delete("overlay")
        shapes = self.sel_shapes()
        single = len(shapes) == 1 and len(self.sel) == 1
        for s in shapes:
            c.create_rectangle(s["x"] * z - 3, s["y"] * z - 3, (s["x"] + s["w"]) * z + 3,
                               (s["y"] + s["h"]) * z + 3, outline=SEL, width=1,
                               dash=() if single else (4, 2), tags="overlay")
        for cn in self.sel_conns():
            pts = self.paths.get(cn["id"])
            if not pts:
                continue
            flat = [v * z for p in pts for v in p]
            c.create_line(flat, fill=SEL, width=1, dash=(4, 3), tags="overlay")
            for (x, y) in (pts[0], pts[-1]):
                c.create_oval(x * z - 5, y * z - 5, x * z + 5, y * z + 5, fill="#ffffff", outline=SEL,
                              width=2, tags="overlay")
        for ln in self.sel_lines():
            flat = [v * z for q in ln["pts"] for v in q]
            c.create_line(flat, fill=SEL, width=1, dash=(4, 3), tags="overlay")
            for (x, y) in (ln["pts"][0], ln["pts"][-1]):
                c.create_rectangle(x * z - 4, y * z - 4, x * z + 4, y * z + 4, fill="#ffffff", outline=SEL,
                                   tags="overlay")
        if single:
            for _, (x, y) in self._handles(shapes[0]):
                c.create_rectangle(x - 4, y - 4, x + 4, y + 4, fill="#ffffff", outline=SEL, width=1.5,
                                   tags="overlay")
        n = len(self.sel)
        if n > 1:
            self.set_status("%d items selected" % n)

    def _handles(self, s):
        z = self.zoom
        x0, y0 = s["x"] * z - 3, s["y"] * z - 3
        x1, y1 = (s["x"] + s["w"]) * z + 3, (s["y"] + s["h"]) * z + 3
        mx, my = (x0 + x1) / 2, (y0 + y1) / 2
        return [("nw", (x0, y0)), ("n", (mx, y0)), ("ne", (x1, y0)), ("e", (x1, my)),
                ("se", (x1, y1)), ("s", (mx, y1)), ("sw", (x0, y1)), ("w", (x0, my))]

    # ================================================================= hit testing
    def hit_test(self, wx, wy):
        tol = 4 / self.zoom
        order = dm.draw_order(self.page)
        for s in reversed([s for s in order if not dm.is_container(s)]):
            if s["x"] - tol <= wx <= s["x"] + s["w"] + tol and s["y"] - tol <= wy <= s["y"] + s["h"] + tol:
                return s
            lb = render.label_box(s)
            if lb and lb[0] - tol <= wx <= lb[2] + tol and lb[1] <= wy <= lb[3]:
                return s
        for cn in reversed(self.page["conns"]):
            pts = self.paths.get(cn["id"])
            if pts and render.dist_to_polyline(pts, wx, wy) <= tol + cn.get("width", 2) / 2 + 1:
                return cn
        for ln in reversed(self.page.get("lines", [])):
            if render.dist_to_polyline([tuple(q) for q in ln["pts"]], wx, wy) <= tol + ln.get("width", 2) / 2 + 1:
                return ln
        edge = 8 / self.zoom
        for s in reversed([s for s in order if dm.is_container(s)]):
            x0, y0, x1, y1 = s["x"], s["y"], s["x"] + s["w"], s["y"] + s["h"]
            if x0 - tol <= wx <= x1 + tol and y0 - tol <= wy <= y1 + tol:
                near_edge = min(wx - x0, x1 - wx, wy - y0, y1 - wy) <= edge
                in_title = wy <= y0 + s.get("font", 13) * 2.2
                if near_edge or in_title:
                    return s
        return None

    def hit_shape(self, wx, wy):
        for s in reversed(dm.draw_order(self.page)):
            if s["x"] <= wx <= s["x"] + s["w"] and s["y"] <= wy <= s["y"] + s["h"]:
                return s
            lb = render.label_box(s)
            if lb and lb[0] <= wx <= lb[2] and lb[1] <= wy <= lb[3]:
                return s
        return None

    def hit_handle(self, e):
        shapes = self.sel_shapes()
        if len(shapes) != 1 or len(self.sel) != 1:
            return None
        cx, cy = self.canvas.canvasx(e.x), self.canvas.canvasy(e.y)
        for name, (x, y) in self._handles(shapes[0]):
            if abs(cx - x) <= 6 and abs(cy - y) <= 6:
                return name
        return None

    # ================================================================= mouse
    def on_press(self, e):
        self.end_edit(True)
        self.commit_props()
        self.canvas.focus_set()
        wx, wy = self.world(e)
        additive = bool(e.state & 0x0001) or bool(e.state & 0x0004)
        if self.tool.get() == "connect":
            s = self.hit_shape(wx, wy)
            if s:
                cx, cy = s["x"] + s["w"] / 2, s["y"] + s["h"] / 2
                z = self.zoom
                line = self.canvas.create_line(cx * z, cy * z, wx * z, wy * z, fill=SEL, width=2,
                                               dash=(4, 3), tags="overlay")
                self.drag = {"mode": "connect", "src": s["id"], "line": line, "c": (cx, cy)}
            return
        handle = self.hit_handle(e)
        if handle:
            s = self.sel_shapes()[0]
            self.drag = {"mode": "resize", "id": s["id"], "h": handle, "start": (wx, wy),
                         "orig": (s["x"], s["y"], s["w"], s["h"]), "undo": self.snapshot(), "moved": False}
            return
        item = self.hit_test(wx, wy)
        if item:
            iid = item["id"]
            if additive:
                if iid in self.sel:
                    self.sel.remove(iid)
                else:
                    self.sel.append(iid)
            elif iid not in self.sel:
                self.sel = [iid]
            shapes, lines = self.sel_shapes(), self.sel_lines()
            if iid in self.sel and ("kind" in item or "pts" in item) and (shapes or lines):
                ids = [s["id"] for s in shapes]
                for cont in [s for s in shapes if dm.is_container(s)]:
                    for s in self.page["shapes"]:
                        if s["id"] not in ids and self._inside(s, cont):
                            ids.append(s["id"])
                d = {s["id"]: s for s in self.page["shapes"]}
                self.drag = {"mode": "move", "ids": ids, "anchor": iid if "kind" in item else None,
                             "start": (wx, wy), "orig": {i: (d[i]["x"], d[i]["y"]) for i in ids},
                             "lines": {ln["id"]: [list(q) for q in ln["pts"]] for ln in lines},
                             "loff": (0, 0), "undo": self.snapshot(), "moved": False}
        else:
            if not additive:
                self.sel = []
            z = self.zoom
            rect = self.canvas.create_rectangle(wx * z, wy * z, wx * z, wy * z, outline=SEL,
                                                dash=(3, 2), fill="", tags="overlay")
            self.drag = {"mode": "rubber", "start": (wx, wy), "rect": rect, "base": list(self.sel)}
        self.draw_overlay()
        self.refresh_props()

    @staticmethod
    def _inside(s, cont):
        return (s is not cont and s["x"] >= cont["x"] and s["y"] >= cont["y"]
                and s["x"] + s["w"] <= cont["x"] + cont["w"] and s["y"] + s["h"] <= cont["y"] + cont["h"])

    def on_drag(self, e):
        d = self.drag
        if not d:
            return
        wx, wy = self.world(e)
        z = self.zoom
        self._autoscroll(e)
        if d["mode"] == "connect":
            cx, cy = d["c"]
            self.canvas.coords(d["line"], cx * z, cy * z, wx * z, wy * z)
            self._hover(wx, wy, exclude=d["src"])
        elif d["mode"] == "rubber":
            sx, sy = d["start"]
            self.canvas.coords(d["rect"], sx * z, sy * z, wx * z, wy * z)
        elif d["mode"] == "move":
            dx, dy = wx - d["start"][0], wy - d["start"][1]
            if not d["moved"] and math.hypot(dx, dy) * z < 3:
                return
            d["moved"] = True
            shapes = {s["id"]: s for s in self.page["shapes"]}
            a = shapes.get(d["anchor"])
            if a is not None:
                ax, ay = d["orig"][d["anchor"]]
                on = self.snap_on.get() and not (e.state & 0x0008)   # Alt disables snapping
                nx = snap(ax + dx + a["w"] / 2, on) - a["w"] / 2
                ny = snap(ay + dy + a["h"] / 2, on) - a["h"] / 2
                ddx, ddy = nx - ax, ny - ay
            else:                                                     # dragging a free line
                ddx, ddy = dx, dy
            lines = {ln["id"]: ln for ln in self.page.get("lines", [])}
            lx, ly = d["loff"]
            for lid, orig in d["lines"].items():
                if lid in lines:
                    lines[lid]["pts"] = [[x + ddx, y + ddy] for x, y in orig]
                    self.canvas.move(lid, (ddx - lx) * z, (ddy - ly) * z)
            d["loff"] = (ddx, ddy)
            for i in d["ids"]:
                s = shapes[i]
                ox, oy = d["orig"][i]
                mx, my = ox + ddx - s["x"], oy + ddy - s["y"]
                if mx or my:
                    s["x"], s["y"] = ox + ddx, oy + ddy
                    self.canvas.move(i, mx * z, my * z)
            self.redraw_conns_for(set(d["ids"]))
            self.restack()
            self.draw_overlay()
            if a is not None:
                self.pos_text.set("X %d  Y %d" % (a["x"], a["y"]))
        elif d["mode"] == "resize":
            self._do_resize(d, wx, wy, bool(e.state & 0x0001))

    def _do_resize(self, d, wx, wy, keep_ratio):
        s = {s["id"]: s for s in self.page["shapes"]}[d["id"]]
        ox, oy, ow, oh = d["orig"]
        dx, dy = wx - d["start"][0], wy - d["start"][1]
        if not d["moved"] and math.hypot(dx, dy) * self.zoom < 2:
            return
        d["moved"] = True
        x0, y0, x1, y1 = ox, oy, ox + ow, oy + oh
        h = d["h"]
        on = self.snap_on.get()
        if "w" in h:
            x0 = min(snap(x0 + dx, on), x1 - 10)
        if "e" in h:
            x1 = max(snap(x1 + dx, on), x0 + 10)
        if "n" in h:
            y0 = min(snap(y0 + dy, on), y1 - 10)
        if "s" in h:
            y1 = max(snap(y1 + dy, on), y0 + 10)
        if keep_ratio and len(h) == 2 and oh:
            ratio = ow / oh
            nh = (x1 - x0) / ratio
            if "n" in h:
                y0 = y1 - nh
            else:
                y1 = y0 + nh
        s["x"], s["y"], s["w"], s["h"] = x0, y0, x1 - x0, y1 - y0
        self.redraw_shape(s)
        self.redraw_conns_for({s["id"]})
        self.restack()
        self.draw_overlay()
        self.pos_text.set("W %d  H %d" % (s["w"], s["h"]))

    def on_release(self, e):
        d, self.drag = self.drag, None
        if not d:
            return
        wx, wy = self.world(e)
        if d["mode"] == "connect":
            self.canvas.delete(d["line"])
            self.canvas.delete("hover")
            t = self.hit_shape(wx, wy)
            if t and t["id"] != d["src"]:
                self.push_undo()
                cn = dm.new_conn(self.doc, d["src"], t["id"], self.conn_style.get())
                self.page["conns"].append(cn)
                self.sel = [cn["id"]]
                self.redraw_all()
                self.refresh_props()
            return
        if d["mode"] == "rubber":
            self.canvas.delete(d["rect"])
            sx, sy = d["start"]
            x0, x1 = sorted((sx, wx))
            y0, y1 = sorted((sy, wy))
            if (x1 - x0) * self.zoom < 3 and (y1 - y0) * self.zoom < 3:
                self.draw_overlay()
                return
            picked = [s["id"] for s in self.page["shapes"]
                      if s["x"] >= x0 and s["y"] >= y0 and s["x"] + s["w"] <= x1 and s["y"] + s["h"] <= y1]
            for cn in self.page["conns"]:
                pts = self.paths.get(cn["id"], [])
                if pts and all(x0 <= x <= x1 and y0 <= y <= y1 for x, y in pts):
                    picked.append(cn["id"])
            for ln in self.page.get("lines", []):
                if all(x0 <= x <= x1 and y0 <= y <= y1 for x, y in ln["pts"]):
                    picked.append(ln["id"])
            self.sel = d["base"] + [i for i in picked if i not in d["base"]]
            self.draw_overlay()
            self.refresh_props()
            return
        if d.get("moved"):
            self.push_undo(d["undo"])
            self.redraw_all()
            self.refresh_props()

    def _autoscroll(self, e):
        c = self.canvas
        w, h = c.winfo_width(), c.winfo_height()
        if e.x < 10:
            c.xview_scroll(-1, "units")
        elif e.x > w - 10:
            c.xview_scroll(1, "units")
        if e.y < 10:
            c.yview_scroll(-1, "units")
        elif e.y > h - 10:
            c.yview_scroll(1, "units")

    def _hover(self, wx, wy, exclude=None):
        c, z = self.canvas, self.zoom
        c.delete("hover")
        s = self.hit_shape(wx, wy)
        if s and s["id"] != exclude:
            c.create_rectangle(s["x"] * z - 4, s["y"] * z - 4, (s["x"] + s["w"]) * z + 4,
                               (s["y"] + s["h"]) * z + 4, outline="#27ae60", width=2, tags=("hover", "overlay"))

    def on_motion(self, e):
        wx, wy = self.world(e)
        self.pos_text.set("X %d  Y %d" % (wx, wy))
        if self.tool.get() == "connect":
            self._hover(wx, wy)
        else:
            item = None if self.drag else self.hit_test(wx, wy)
            hid = item["id"] if item and item["id"] not in self.sel else None
            if hid != getattr(self, "_hover_id", None):
                self._hover_id = hid
                self.canvas.delete("hover")
                if item and hid and "kind" in item:
                    z = self.zoom
                    self.canvas.create_rectangle(item["x"] * z - 4, item["y"] * z - 4,
                                                 (item["x"] + item["w"]) * z + 4, (item["y"] + item["h"]) * z + 4,
                                                 outline="#9cc2ef", width=2, tags=("hover", "overlay"))
            h = self.hit_handle(e)
            cur = {"n": "sb_v_double_arrow", "s": "sb_v_double_arrow", "e": "sb_h_double_arrow",
                   "w": "sb_h_double_arrow", "nw": "size_nw_se", "se": "size_nw_se",
                   "ne": "size_ne_sw", "sw": "size_ne_sw"}.get(h, "")
            if self.canvas.cget("cursor") != cur:
                self.canvas.config(cursor=cur)

    def on_double(self, e):
        wx, wy = self.world(e)
        item = self.hit_test(wx, wy) if self.tool.get() == "select" else None
        if item:
            self.sel = [item["id"]]
            self.draw_overlay()
            self.refresh_props()
            self.begin_edit(item)

    def on_wheel(self, e):
        try:
            w = self.root.winfo_containing(e.x_root, e.y_root)
        except (KeyError, tk.TclError):   # e.g. a combobox drop-down list
            return
        steps = -e.delta / 120
        if w is self.canvas:
            if e.state & 0x0004:
                f = 1.15 ** (e.delta / 120)
                self.set_zoom(self.zoom * f, e.x_root - self.canvas.winfo_rootx(),
                              e.y_root - self.canvas.winfo_rooty())
            elif e.state & 0x0001:
                self.canvas.xview_scroll(int(steps * 3), "units")
            else:
                self.canvas.yview_scroll(int(steps * 3), "units")
            return
        while w is not None:
            if w is self.pal_canvas:
                self.pal_canvas.yview_scroll(int(steps * 2), "units")
                return
            w = w.master

    def on_context(self, e):
        self.end_edit(True)
        self.commit_props()
        wx, wy = self.world(e)
        item = self.hit_test(wx, wy)
        if item and item["id"] not in self.sel:
            self.sel = [item["id"]]
            self.draw_overlay()
            self.refresh_props()
        C = self._cmd
        m = tk.Menu(self.root, tearoff=0)
        if item:
            m.add_command(label="Edit label", accelerator="F2", command=C(lambda: self.begin_edit(item)))
            if "src" in item:
                m.add_command(label="Straight", command=C(lambda: self.set_conn_field("style", "straight")))
                m.add_command(label="Right-angle", command=C(lambda: self.set_conn_field("style", "orthogonal")))
                m.add_command(label="Reverse direction", command=C(self.reverse_conns))
            else:
                m.add_command(label="Cut", command=C(self.cut))
                m.add_command(label="Copy", command=C(self.copy))
                m.add_command(label="Duplicate", command=C(self.duplicate))
                m.add_separator()
                m.add_command(label="Bring to front", command=C(self.bring_front))
                m.add_command(label="Send to back", command=C(self.send_back))
            m.add_separator()
            m.add_command(label="Delete", command=C(self.delete_selected))
        else:
            m.add_command(label="Paste here", command=C(lambda: self.paste(at=(wx, wy))),
                          state="normal" if self.clip else "disabled")
            m.add_command(label="Select all", command=C(self.select_all))
            m.add_command(label="Fit to window", command=self.fit)
        m.tk_popup(e.x_root, e.y_root)

    # ================================================================= zoom
    def set_zoom(self, z, cx=None, cy=None):
        z = max(0.1, min(5.0, z))
        c = self.canvas
        if cx is None:
            cx, cy = c.winfo_width() / 2, c.winfo_height() / 2
        wx, wy = c.canvasx(cx) / self.zoom, c.canvasy(cy) / self.zoom
        self.zoom = z
        self.redraw_all()
        self._scroll_to(wx * z - cx, wy * z - cy)

    def _scroll_to(self, left, top):
        x0, y0, x1, y1 = (v * self.zoom for v in self.region)
        self.canvas.xview_moveto((left - x0) / (x1 - x0))
        self.canvas.yview_moveto((top - y0) / (y1 - y0))

    def fit(self):
        bb = dm.page_bbox(self.page, self.paths)
        c = self.canvas
        c.update_idletasks()
        W, H = max(200, c.winfo_width()), max(200, c.winfo_height())
        if not bb:
            self.zoom = 1.0
            self.redraw_all()
            return self._scroll_to(-40, -40)
        bw, bh = bb[2] - bb[0] + 60, bb[3] - bb[1] + 60
        self.zoom = max(0.1, min(2.0, W / bw, H / bh))
        self.redraw_all()
        z = self.zoom
        self._scroll_to((bb[0] + bb[2]) / 2 * z - W / 2, (bb[1] + bb[3]) / 2 * z - H / 2)

    def view_center(self):
        c = self.canvas
        return (c.canvasx(c.winfo_width() / 2) / self.zoom, c.canvasy(c.winfo_height() / 2) / self.zoom)

    # ================================================================= inline label editor
    def begin_edit(self, item):
        self.end_edit(True)
        z = self.zoom
        if "src" in item:
            pts = self.paths.get(item["id"])
            if not pts:
                return
            x, y = render.point_along(pts, render.path_length(pts) / 2)
            anchor = "center"
        else:
            pos = render.label_pos(item)
            if pos == "top":
                x, y, anchor = item["x"] + 8, item["y"] + 4, "nw"
            elif pos == "inside":
                x, y, anchor = item["x"] + item["w"] / 2, item["y"] + item["h"] / 2, "center"
            else:
                x, y, anchor = item["x"] + item["w"] / 2, item["y"] + item["h"] + 2, "n"
        text = item.get("label", "")
        lines = text.split("\n")
        t = tk.Text(self.canvas, width=max(14, min(40, max(len(l) for l in lines) + 2)),
                    height=max(1, len(lines)), font=("Segoe UI", 10), relief="solid", bd=1,
                    wrap="none", undo=True)
        t.insert("1.0", text)
        t.tag_add("sel", "1.0", "end-1c")
        win = self.canvas.create_window(x * z, y * z, window=t, anchor=anchor, tags="editor")
        self._editor = (t, win, item["id"])
        t.focus_set()

        def grow(_=None):
            n = int(t.index("end-1c").split(".")[0])
            t.configure(height=max(1, n))
        t.bind("<Return>", lambda e: (self.end_edit(True), "break")[1])
        t.bind("<Shift-Return>", lambda e: (t.insert("insert", "\n"), grow(), "break")[2])
        t.bind("<Escape>", lambda e: (self.end_edit(False), "break")[1])
        t.bind("<FocusOut>", lambda e: self.end_edit(True))
        self.set_status("Editing label: Enter = done, Shift+Enter = new line, Esc = cancel.")

    def cancel_edit(self):
        if self._editor:
            t, win, _ = self._editor
            self._editor = None
            t.destroy()

    def end_edit(self, commit):
        if not self._editor:
            return
        t, win, iid = self._editor
        text = t.get("1.0", "end-1c").strip("\n")
        self._editor = None
        self.canvas.delete(win)
        t.destroy()
        item = self.by_id().get(iid)
        if commit and item is not None and text != item.get("label", ""):
            self.push_undo()
            item["label"] = text
            self.redraw_all()
            self.refresh_props()
        self.canvas.focus_set()

    def edit_selected_label(self):
        if len(self.sel) == 1:
            item = self.by_id().get(self.sel[0])
            if item:
                self.begin_edit(item)

    # ================================================================= properties load/commit
    def refresh_props(self):
        shapes, conns = self.sel_shapes(), self.sel_conns()
        self.shape_frame.pack_forget()
        self.conn_frame.pack_forget()
        self.empty_frame.pack_forget()
        self._prop_ids = []
        self._prop_loaded = {}
        if shapes and not conns:
            self._prop_ids = [s["id"] for s in shapes]
            self._load_shape_panel(shapes)
            self.shape_frame.pack(fill="x")
            self.prop_icon.configure(text=theme.G["network"])
        elif conns and not shapes:
            self._prop_ids = [c["id"] for c in conns]
            self._load_conn_panel(conns)
            self.conn_frame.pack(fill="x")
            self.prop_icon.configure(text=theme.G["link"])
        else:
            self.prop_icon.configure(text=theme.G["edit"])
            self.prop_title.configure(text="Properties")
            self.prop_hint.configure(text="Details of the selected device or link.")
            lines = self.sel_lines()
            if lines and len(lines) == len(self.sel):
                msg = "%d line%s selected. Drag to move, Delete to remove." % (len(lines), "s" * (len(lines) > 1))
            elif self.sel:
                msg = ("%d shapes and %d links selected. Select only shapes, or only links, to edit them "
                       "together." % (len(shapes), len(conns)))
            else:
                msg = "Click a device or link to see its details here."
            self.empty_text.configure(text=msg)
            self.empty_frame.pack(fill="x")
        self._prop_loaded = self._panel_values()

    def _set_text(self, widget, value, enabled=True):
        widget.configure(state="normal")
        widget.delete("1.0", "end")
        widget.insert("1.0", value)
        widget.edit_reset()
        widget.configure(state="normal" if enabled else "disabled",
                         bg="#ffffff" if enabled else "#f0f0f0")

    def _load_shape_panel(self, shapes):
        s = shapes[0]
        multi = len(shapes) > 1
        st = STENCILS.get(s["kind"])
        self.prop_title.configure(text="%d shapes" % len(shapes) if multi else
                                  (st["name"] if st else "%s icon" % (s["kind"][4:].split("/")[0]
                                                                      if "/" in s["kind"] else "Custom")))
        self.prop_hint.configure(text="Changes apply to all selected shapes." if multi else
                                 "Double-click the shape on the page to edit its label.")
        V = self.vars
        if s["kind"].startswith("img:"):
            V["kind"].set("Custom icon")
            self.kind_cb.configure(state="disabled")
        else:
            V["kind"].set(st["name"] if st else "")
            self.kind_cb.configure(state="readonly")
        self._set_text(self.label_txt, s.get("label", ""), not multi)
        d = s.get("data", {})
        for key in ("ip", "model", "serial", "location"):
            V[key].set(d.get(key, ""))
        self._set_text(self.notes_txt, d.get("notes", ""), not multi)
        V["show_ip"].set(s.get("show_ip", True))
        fill = s.get("fill") or (st["fill"] if st else "#ffffff")
        line = s.get("line") or (st["line"] if st else "#34495e")
        for key, val in (("fill", fill), ("line", line), ("text_color", s.get("text_color", "#1a1a1a"))):
            self.colors[key] = val
            self.color_btns[key].configure(bg=val)
        V["font"].set(s.get("font", 11))
        V["bold"].set(s.get("bold", False))
        V["lw"].set(s.get("lw", 1.5))
        for key in ("x", "y", "w", "h"):
            V[key].set("%g" % round(s[key], 1))

    def _load_conn_panel(self, conns):
        c = conns[0]
        multi = len(conns) > 1
        self.prop_title.configure(text="%d connectors" % len(conns) if multi else "Connector")
        self.prop_hint.configure(text="Changes apply to all selected connectors." if multi else
                                 "Port labels sit at each end of the link (e.g. Gi1/0/1).")
        V = self.vars
        V["c_label"].set(c.get("label", ""))
        V["src_label"].set(c.get("src_label", ""))
        V["dst_label"].set(c.get("dst_label", ""))
        shapes = {s["id"]: s for s in self.page["shapes"]}
        a, b = shapes.get(c["src"], {}), shapes.get(c["dst"], {})
        self.conn_ends.configure(text="" if multi else "%s  \u2192  %s" % (
            a.get("label", "?").replace("\n", " ") or "(unnamed)", b.get("label", "?").replace("\n", " ") or "(unnamed)"))
        V["style"].set(c.get("style", "straight"))
        V["dash"].set(c.get("dash", "solid"))
        V["arrow"].set(c.get("arrow", "none"))
        V["width"].set(c.get("width", 2))
        V["c_font"].set(c.get("font", 9))
        for key, val in (("color", c.get("color", "#2c3e50")), ("c_text_color", c.get("text_color", "#1a1a1a"))):
            self.colors[key] = val
            self.color_btns[key].configure(bg=val)

    def _panel_values(self):
        if not self._prop_ids:
            return {}
        V = self.vars
        first = self.by_id().get(self._prop_ids[0])
        if first is None:
            return {}
        if "src" in first:
            return {"label": V["c_label"].get(), "src_label": V["src_label"].get(),
                    "dst_label": V["dst_label"].get(), "style": V["style"].get(), "dash": V["dash"].get(),
                    "arrow": V["arrow"].get(), "width": V["width"].get(), "font": V["c_font"].get(),
                    "color": self.colors.get("color"), "text_color": self.colors.get("c_text_color")}
        vals = {"kind": V["kind"].get(), "label": self.label_txt.get("1.0", "end-1c"),
                "notes": self.notes_txt.get("1.0", "end-1c"), "show_ip": V["show_ip"].get(),
                "fill": self.colors.get("fill"), "line": self.colors.get("line"),
                "text_color": self.colors.get("text_color"), "font": V["font"].get(),
                "bold": V["bold"].get(), "lw": V["lw"].get()}
        for key in ("ip", "model", "serial", "location", "x", "y", "w", "h"):
            vals[key] = V[key].get()
        return vals

    def commit_props(self):
        if not self._prop_ids or not self._prop_loaded:
            return
        now = self._panel_values()
        changed = {k: v for k, v in now.items() if self._prop_loaded.get(k) != v}
        if not changed:
            return
        items = [i for i in (self.by_id().get(x) for x in self._prop_ids) if i is not None]
        if not items:
            return
        self.push_undo()
        for it in items:
            for k, v in changed.items():
                self._apply_field(it, k, v)
        self._prop_loaded = now
        self.redraw_all()

    @staticmethod
    def _num(v, lo, hi, default):
        try:
            return max(lo, min(hi, float(v)))
        except (TypeError, ValueError):
            return default

    def _apply_field(self, it, k, v):
        if "src" in it:
            if k in ("width",):
                it[k] = self._num(v, 0.5, 10, it.get(k, 2))
            elif k == "font":
                it[k] = int(self._num(v, 6, 36, it.get(k, 9)))
            else:
                it[k] = v
            return
        if k == "kind":
            kind = KIND_BY_NAME.get(v)
            if kind and not it["kind"].startswith("img:"):
                it["kind"] = kind
        elif k in ("ip", "model", "serial", "location", "notes"):
            it.setdefault("data", {})[k] = v.strip() if k != "notes" else v
        elif k in ("x", "y"):
            it[k] = self._num(v, -1e6, 1e6, it[k])
        elif k in ("w", "h"):
            it[k] = self._num(v, 8, 1e5, it[k])
        elif k == "font":
            it[k] = int(self._num(v, 6, 48, it.get(k, 11)))
        elif k == "lw":
            it[k] = self._num(v, 0, 8, it.get(k, 1.5))
        else:
            it[k] = v

    # ================================================================= palette
    def _load_custom_icons(self):
        """Icon library: icons\\*.png -> 'Custom icons'; icons\\<Folder>\\*.png -> category <Folder>.

        Library icons are keyed 'Folder/Name' (root ones just 'Name') and only decoded when shown.
        """
        self.libs = {CUSTOM: []}
        self.icon_files = {}
        if not os.path.isdir(ICON_DIR):
            return
        exts = (".png", ".gif", ".jpg", ".jpeg")
        for entry in sorted(os.listdir(ICON_DIR), key=str.lower):
            path = os.path.join(ICON_DIR, entry)
            if os.path.isdir(path):
                keys = []
                for fn in sorted(os.listdir(path), key=str.lower):
                    if fn.lower().endswith(exts):
                        key = "%s/%s" % (entry, os.path.splitext(fn)[0])
                        self.icon_files[key] = os.path.join(path, fn)
                        keys.append(key)
                if keys:
                    self.libs[entry] = keys
            elif entry.lower().endswith(exts):
                key = os.path.splitext(entry)[0]
                self.icon_files[key] = path
                self.libs[CUSTOM].append(key)

    def _ensure_icon(self, key):
        """Make sure a library icon's image data is loaded into the image store."""
        if key in self.images.data or key not in self.icon_files:
            return key in self.images.data
        path = self.icon_files[key]
        try:
            if path.lower().endswith(".png"):
                with open(path, "rb") as f:
                    data = base64.b64encode(f.read()).decode("ascii")
            else:
                data = self._icon_png_b64(path)
        except OSError:
            return False
        self.images.register(key, data)
        return True

    @staticmethod
    def _icon_png_b64(path):
        from PIL import Image
        import io
        im = Image.open(path).convert("RGBA")
        im.thumbnail((256, 256))
        buf = io.BytesIO()
        im.save(buf, "PNG")
        return base64.b64encode(buf.getvalue()).decode("ascii")

    def fill_palette(self):
        T = theme
        for w in self.pal_inner.winfo_children():
            w.destroy()
        q = self.pal_search.get().strip().lower()
        if q == "search shapes and icons":
            q = ""
        row = 0
        cats = [(c, [k for k, v in STENCILS.items() if v["cat"] == c]) for c in CATEGORIES]
        cats += [(c, ["img:" + n for n in names]) for c, names in self.libs.items() if c != CUSTOM]
        cats.append((CUSTOM, ["img:" + n for n in self.libs[CUSTOM]]))
        opened = self.settings.setdefault("pal_open", {})
        # the many "HW - <series>" hardware stencils live under one collapsible "Cisco hardware" group
        hw = [c for c in cats if c[0].startswith(HW_PREFIX)]
        hw_open = bool(q) or opened.get(HW_GROUP, False)
        if hw:
            at = cats.index(hw[0])
            cats = [c for c in cats if not c[0].startswith(HW_PREFIX)]
            cats.insert(at, (HW_GROUP, None))
        shown = 0
        for cat, keys in cats:
            if keys is None:              # the hardware group header
                if not q:
                    row = self._pal_header(row, HW_GROUP, "%d series" % len(hw), hw_open, HW_GROUP, 8)
                if not hw_open:
                    continue
                sub = hw
            else:
                sub = [(cat, keys)]
            for scat, skeys in sub:
                total = len(skeys)
                skeys = [k for k in skeys if not q or q in self._kind_name(k).lower() or q in scat.lower()]
                if not skeys and not (scat == CUSTOM and not q):
                    continue
                is_open = bool(q) or opened.get(scat, total <= 40 and not scat.startswith(HW_PREFIX))
                indent = 20 if scat.startswith(HW_PREFIX) and not q else 8
                label = scat[len(HW_PREFIX):] if scat.startswith(HW_PREFIX) and not q else scat
                row = self._pal_header(row, label, str(len(skeys) if q else total), is_open,
                                       None if q else scat, indent)
                cat, keys = scat, skeys
                row = self._pal_items(row, cat, keys, is_open, q, shown)
                if is_open:
                    shown += min(len(keys), max(0, 90 - shown)) if q else len(keys)
        if not shown and q:
            tk.Label(self.pal_inner, text='No shapes match "%s".' % q, bg=T.BG, fg=T.MUTED,
                     font=(T.UI, 9)).grid(row=row, column=0, columnspan=3, padx=10, pady=20)
        self.pal_canvas.yview_moveto(0)

    def _search_soon(self):
        """Refresh the palette once typing pauses, not on every key."""
        if getattr(self, "_search_job", None):
            self.root.after_cancel(self._search_job)
        self._search_job = self.root.after(250, self.fill_palette)

    def _pal_header(self, row, label, badge_text, is_open, toggle_key, indent):
        """One collapsible palette heading; returns the next free grid row."""
        T = theme
        head = tk.Frame(self.pal_inner, bg=T.BG, cursor="hand2")
        head.grid(row=row, column=0, columnspan=3, sticky="ew", padx=(indent, 4), pady=(10 if indent < 20 else 4, 4))
        arrow = tk.Label(head, text=T.G["down"] if is_open else T.G["right"], font=(self.icon_font, 8),
                         bg=T.BG, fg=T.MUTED, width=2)
        arrow.pack(side="left")
        name = tk.Label(head, text=label, font=(T.UI_SEMI if indent < 20 else T.UI, 9), bg=T.BG, fg=T.TEXT)
        name.pack(side="left")
        badge = tk.Label(head, text=badge_text, font=(T.UI, 7), bg="#e2e8ef", fg=T.MUTED, padx=5)
        badge.pack(side="right", padx=(0, 4))
        if toggle_key:
            for w in (head, arrow, name, badge):
                w.bind("<Button-1>", lambda e, c=toggle_key, o=is_open: self._toggle_category(c, not o))
                w.bind("<Enter>", lambda e, n=name: n.configure(fg=T.ACCENT))
                w.bind("<Leave>", lambda e, n=name: n.configure(fg=T.TEXT))
        return row + 1

    def _pal_items(self, row, cat, keys, is_open, q, shown):
        """The tiles of one open category; returns the next free grid row."""
        T = theme
        if not is_open:
            return row
        cut = bool(q) and shown + len(keys) > 90    # keep the palette quick for broad searches
        if cut:
            keys = keys[:max(0, 90 - shown)]
        for i, k in enumerate(keys):
            self._palette_item(k).grid(row=row + i // 3, column=i % 3,
                                       padx=(8 if i % 3 == 0 else 3, 3), pady=3)
        row += (len(keys) + 2) // 3
        if cut:
            tk.Label(self.pal_inner, text="More matches - type more of the name.", bg=T.BG,
                     fg=T.MUTED, font=(T.UI, 8)).grid(row=row, column=0, columnspan=3, pady=4)
            row += 1
        if cat == CUSTOM:
            imp = T.IconButton(self.pal_inner, T.G["add"], "Import icon images...",
                               self._cmd(self.import_icon), "Add your own PNG/JPG icons to the library",
                               small=True)
            imp.configure(highlightthickness=1, highlightbackground=T.BORDER)
            imp.grid(row=row, column=0, columnspan=3, sticky="ew", padx=(8, 4), pady=(4, 12))
            row += 1
        return row

    def _toggle_category(self, cat, is_open):
        self.settings.setdefault("pal_open", {})[cat] = is_open
        self.fill_palette()

    def _kind_name(self, k):
        return k[4:].split("/")[-1] if k.startswith("img:") else STENCILS[k]["name"]

    def _palette_item(self, kind):
        T = theme
        f = tk.Frame(self.pal_inner, bg=T.SURFACE, width=66, height=70, highlightthickness=1,
                     highlightbackground="#e3e8ef", cursor="hand2")
        f.grid_propagate(False)
        c = tk.Canvas(f, width=58, height=44, bg=T.SURFACE, highlightthickness=0, cursor="hand2")
        c.place(relx=0.5, y=4, anchor="n")
        lab = tk.Label(f, text=self._kind_name(kind), bg=T.SURFACE, font=(T.UI, 7), wraplength=62,
                       fg=T.TEXT, cursor="hand2")
        lab.place(relx=0.5, y=50, anchor="n")
        st = STENCILS.get(kind)
        w, h = (st["w"], st["h"]) if st else (40, 40)
        if not st and self._ensure_icon(kind[4:]):
            im = self.images.pil(kind[4:])
            if im:
                w, h = im.size
        sc = min(48 / w, 36 / h, 1.0)
        shape = {"id": "_", "kind": kind, "x": 0, "y": 0, "w": w, "h": h, "data": {},
                 "label": "Abc" if kind == "text" else "", "font": 11}
        b = render.TkBackend(c, sc, (58 - w * sc) / 2, (44 - h * sc) / 2, self.images)
        render.draw_shape(b, shape, labels=(kind == "text"))
        T.Tooltip(f, "%s\nDrag onto the page, or click to add" % self._kind_name(kind))

        def paint(on):
            col = T.ACCENT_SOFT if on else T.SURFACE
            for wdg in (f, c, lab):
                wdg.configure(bg=col)
            f.configure(highlightbackground="#9cc2ef" if on else "#e3e8ef")
        for wdg in (c, lab, f):
            wdg.bind("<ButtonPress-1>", lambda e, k=kind: self._pal_press(e, k))
            wdg.bind("<B1-Motion>", self._pal_motion)
            wdg.bind("<ButtonRelease-1>", self._pal_release)
            wdg.bind("<Enter>", lambda e: paint(True), add="+")
            wdg.bind("<Leave>", lambda e: paint(False), add="+")
            if kind.startswith("img:"):
                wdg.bind("<ButtonPress-3>", lambda e, k=kind: self._custom_menu(e, k))
        return f

    def _pal_press(self, e, kind):
        self._pal_drag = {"kind": kind, "x": e.x_root, "y": e.y_root, "moved": False}

    def _pal_motion(self, e):
        d = self._pal_drag
        if d and not d["moved"] and math.hypot(e.x_root - d["x"], e.y_root - d["y"]) > 5:
            d["moved"] = True
            self.root.config(cursor="plus")

    def _pal_release(self, e):
        d, self._pal_drag = self._pal_drag, None
        self.root.config(cursor="")
        if not d:
            return
        self.end_edit(True)
        self.commit_props()
        if d["moved"]:
            if self.root.winfo_containing(e.x_root, e.y_root) is not self.canvas:
                return
            cx, cy = e.x_root - self.canvas.winfo_rootx(), e.y_root - self.canvas.winfo_rooty()
            wx, wy = self.canvas.canvasx(cx) / self.zoom, self.canvas.canvasy(cy) / self.zoom
        else:
            wx, wy = self.view_center()
            n = sum(1 for s in self.page["shapes"]
                    if abs(s["x"] + s["w"] / 2 - snap(wx)) < 1 and abs(s["y"] + s["h"] / 2 - snap(wy)) < 1)
            wx, wy = wx + 30 * n, wy + 30 * n
        self.add_shape(d["kind"], wx, wy)

    def _custom_menu(self, e, kind):
        m = tk.Menu(self.root, tearoff=0)
        m.add_command(label="Remove '%s' from the icon library" % self._kind_name(kind),
                      command=lambda: self._remove_icon(kind[4:]))
        m.tk_popup(e.x_root, e.y_root)

    def _remove_icon(self, key):
        if not messagebox.askyesno(APP_NAME, "Remove icon '%s' from the library?\n"
                                   "Diagrams that already use it keep their copy." % key.split("/")[-1]):
            return
        path = self.icon_files.pop(key, None)
        if path and os.path.exists(path):
            os.remove(path)
        for cat in self.libs:
            self.libs[cat] = [k for k in self.libs[cat] if k != key]
        self.fill_palette()

    def import_icon(self):
        paths = filedialog.askopenfilenames(parent=self.root, title="Import icon images",
                                            filetypes=[("Images", "*.png *.gif *.jpg *.jpeg")])
        if not paths:
            return
        os.makedirs(ICON_DIR, exist_ok=True)
        added = 0
        for p in paths:
            name = os.path.splitext(os.path.basename(p))[0]
            try:
                data = self._icon_png_b64(p)
            except Exception as ex:
                messagebox.showerror(APP_NAME, "Could not read %s:\n%s" % (p, ex))
                continue
            path = os.path.join(ICON_DIR, name + ".png")
            with open(path, "wb") as f:
                f.write(base64.b64decode(data))
            self.images.register(name, data)
            self.icon_files[name] = path
            if name not in self.libs[CUSTOM]:
                self.libs[CUSTOM].append(name)
            added += 1
        self.fill_palette()
        self.set_status("Imported %d icon(s) into the Custom icons library." % added)

    # ================================================================= editing commands
    def add_shape(self, kind, wx, wy):
        self.push_undo()
        w = h = None
        if kind.startswith("img:"):
            name = kind[4:]
            if not self._ensure_icon(name):
                self.undo_stack.pop()
                return messagebox.showerror(APP_NAME, "The icon file for '%s' is missing." % name)
            self.doc["images"][name] = self.images.data[name]
            im = self.images.pil(name)
            if im:
                aspect = im.size[0] / max(1, im.size[1])
                if aspect >= 2.5:     # front/rear panels and line cards: keep them readable
                    w = round(min(320, 40 * aspect))
                    h = round(w / aspect)
                else:
                    sc = 64 / max(im.size)
                    w, h = round(im.size[0] * sc), round(im.size[1] * sc)
        s = dm.new_shape(self.doc, kind, snap(wx, self.snap_on.get()), snap(wy, self.snap_on.get()), w, h)
        if kind.startswith("img:"):
            s["label"] = self._kind_name(kind)
        self.page["shapes"].append(s)
        self.sel = [s["id"]]
        self.redraw_all()
        self.refresh_props()
        self.set_status("Added %s.  Double-click it to rename; Ctrl+3 to draw links." % self._kind_name(kind))

    def delete_selected(self):
        if not self.sel:
            return
        self.push_undo()
        gone = set(self.sel)
        self.page["shapes"] = [s for s in self.page["shapes"] if s["id"] not in gone]
        alive = {s["id"] for s in self.page["shapes"]}
        self.page["conns"] = [c for c in self.page["conns"]
                              if c["id"] not in gone and c["src"] in alive and c["dst"] in alive]
        self.page["lines"] = [ln for ln in self.page.get("lines", []) if ln["id"] not in gone]
        self.sel = []
        self.redraw_all()
        self.refresh_props()

    def select_all(self):
        self.sel = [s["id"] for s in self.page["shapes"]] + [c["id"] for c in self.page["conns"]] + \
                   [ln["id"] for ln in self.page.get("lines", [])]
        self.draw_overlay()
        self.refresh_props()

    def copy(self):
        shapes = self.sel_shapes()
        if not shapes:
            return
        ids = {s["id"] for s in shapes}
        conns = [c for c in self.page["conns"] if c["src"] in ids and c["dst"] in ids]
        used = {s["kind"][4:] for s in shapes if s["kind"].startswith("img:")}
        self.clip = {"shapes": copy.deepcopy(shapes), "conns": copy.deepcopy(conns),
                     "images": {k: v for k, v in self.doc["images"].items() if k in used}}
        self.paste_count = 0
        self.set_status("Copied %d shape(s)." % len(shapes))

    def cut(self):
        self.copy()
        if self.clip:
            self.delete_selected()

    def paste(self, at=None):
        if not self.clip:
            return
        if at:
            xs = [s["x"] + s["w"] / 2 for s in self.clip["shapes"]]
            ys = [s["y"] + s["h"] / 2 for s in self.clip["shapes"]]
            dx = snap(at[0] - (min(xs) + max(xs)) / 2, self.snap_on.get())
            dy = snap(at[1] - (min(ys) + max(ys)) / 2, self.snap_on.get())
        else:
            self.paste_count += 1
            dx = dy = 20 * self.paste_count
        self._insert_clones(self.clip["shapes"], self.clip["conns"], dx, dy, self.clip["images"])

    def duplicate(self):
        shapes = self.sel_shapes()
        if not shapes:
            return
        ids = {s["id"] for s in shapes}
        conns = [c for c in self.page["conns"] if c["src"] in ids and c["dst"] in ids]
        self._insert_clones(shapes, conns, 20, 20, {})

    def _insert_clones(self, shapes, conns, dx, dy, images):
        self.push_undo()
        for k, v in images.items():
            self.doc["images"].setdefault(k, v)
            self.images.register(k, self.doc["images"][k])
        ns, nc = dm.clone_items(self.doc, shapes, conns, dx, dy)
        self.page["shapes"].extend(ns)
        self.page["conns"].extend(nc)
        self.sel = [s["id"] for s in ns] + [c["id"] for c in nc]
        self.redraw_all()
        self.refresh_props()

    def nudge(self, dx, dy):
        shapes, lines = self.sel_shapes(), self.sel_lines()
        if not shapes and not lines:
            return
        self.push_undo()
        for s in shapes:
            s["x"] += dx
            s["y"] += dy
        for ln in lines:
            ln["pts"] = [[x + dx, y + dy] for x, y in ln["pts"]]
        self.redraw_all()
        self.refresh_props()

    def bring_front(self):
        ids = set(self.sel)
        if not ids:
            return
        self.push_undo()
        sh = self.page["shapes"]
        self.page["shapes"] = [s for s in sh if s["id"] not in ids] + [s for s in sh if s["id"] in ids]
        cn = self.page["conns"]
        self.page["conns"] = [c for c in cn if c["id"] not in ids] + [c for c in cn if c["id"] in ids]
        self.redraw_all()

    def send_back(self):
        ids = set(self.sel)
        if not ids:
            return
        self.push_undo()
        sh = self.page["shapes"]
        self.page["shapes"] = [s for s in sh if s["id"] in ids] + [s for s in sh if s["id"] not in ids]
        cn = self.page["conns"]
        self.page["conns"] = [c for c in cn if c["id"] in ids] + [c for c in cn if c["id"] not in ids]
        self.redraw_all()

    def align(self, how):
        shapes = self.sel_shapes()
        if len(shapes) < 2:
            return self.set_status("Select two or more shapes to align (the first selected is the reference).")
        self.push_undo()
        ref = shapes[0]
        for s in shapes[1:]:
            if how == "left":
                s["x"] = ref["x"]
            elif how == "right":
                s["x"] = ref["x"] + ref["w"] - s["w"]
            elif how == "hcenter":
                s["x"] = ref["x"] + ref["w"] / 2 - s["w"] / 2
            elif how == "top":
                s["y"] = ref["y"]
            elif how == "bottom":
                s["y"] = ref["y"] + ref["h"] - s["h"]
            elif how == "vcenter":
                s["y"] = ref["y"] + ref["h"] / 2 - s["h"] / 2
        self.redraw_all()
        self.refresh_props()

    def distribute(self, axis):
        shapes = self.sel_shapes()
        if len(shapes) < 3:
            return self.set_status("Select three or more shapes to distribute.")
        self.push_undo()
        k, size = ("x", "w") if axis == "h" else ("y", "h")
        shapes.sort(key=lambda s: s[k] + s[size] / 2)
        a = shapes[0][k] + shapes[0][size] / 2
        b = shapes[-1][k] + shapes[-1][size] / 2
        step = (b - a) / (len(shapes) - 1)
        for i, s in enumerate(shapes):
            s[k] = a + i * step - s[size] / 2
        self.redraw_all()
        self.refresh_props()

    def same_size(self):
        shapes = self.sel_shapes()
        if len(shapes) < 2:
            return
        self.push_undo()
        ref = shapes[0]
        for s in shapes[1:]:
            cx, cy = s["x"] + s["w"] / 2, s["y"] + s["h"] / 2
            s["w"], s["h"] = ref["w"], ref["h"]
            s["x"], s["y"] = cx - s["w"] / 2, cy - s["h"] / 2
        self.redraw_all()
        self.refresh_props()

    def set_conn_field(self, key, value):
        conns = self.sel_conns()
        if not conns:
            return self.set_status("Select one or more connectors first.")
        self.push_undo()
        for c in conns:
            c[key] = value
        self.redraw_all()
        self.refresh_props()

    def reverse_conns(self):
        conns = self.sel_conns()
        if not conns:
            return
        self.push_undo()
        for c in conns:
            c["src"], c["dst"] = c["dst"], c["src"]
            c["src_label"], c["dst_label"] = c.get("dst_label", ""), c.get("src_label", "")
        self.redraw_all()
        self.refresh_props()

    # ================================================================= pages
    def rebuild_page_tabs(self):
        T = theme
        bar = self.page_bar
        for w in bar.winfo_children():
            w.destroy()
        tk.Label(bar, text=T.G["page"], font=(self.icon_font, 10), bg=T.BG, fg=T.MUTED).pack(
            side="left", padx=(10, 4))
        for i, p in enumerate(self.doc["pages"]):
            cur = i == self.page_idx
            tab = tk.Frame(bar, bg=T.SURFACE if cur else T.BG, cursor="hand2")
            tab.pack(side="left", padx=(0, 2))
            tk.Frame(tab, bg=T.ACCENT if cur else T.BG, height=2).pack(fill="x")
            lab = tk.Label(tab, text=p["name"], bg=T.SURFACE if cur else T.BG, fg=T.TEXT if cur else T.MUTED,
                           font=(T.UI_SEMI if cur else T.UI, 9), padx=12, pady=4, cursor="hand2")
            lab.pack()
            for w in (tab, lab):
                w.bind("<Button-1>", lambda e, i=i: self._cmd(lambda: self.switch_page(i))())
                w.bind("<Double-Button-1>", lambda e: self._cmd(self.rename_page)())
                w.bind("<Button-3>", lambda e, i=i: self._page_menu(e, i))
                if not cur:
                    w.bind("<Enter>", lambda e, l=lab: l.configure(fg=T.ACCENT))
                    w.bind("<Leave>", lambda e, l=lab: l.configure(fg=T.MUTED))
        add = tk.Label(bar, text=T.G["add"], bg=T.BG, fg=T.ICON, font=(self.icon_font, 10), padx=8, pady=4,
                       cursor="hand2")
        add.pack(side="left", padx=4)
        add.bind("<Button-1>", lambda e: self._cmd(self.new_page)())
        add.bind("<Enter>", lambda e: add.configure(fg=T.ACCENT, bg=T.HOVER))
        add.bind("<Leave>", lambda e: add.configure(fg=T.ICON, bg=T.BG))
        self._tooltip(add, "Add a page")

    def _page_menu(self, e, i):
        self._cmd(lambda: self.switch_page(i))()
        C = self._cmd
        m = tk.Menu(self.root, tearoff=0)
        m.add_command(label="Rename...", command=C(self.rename_page))
        m.add_command(label="Duplicate", command=C(self.duplicate_page))
        m.add_command(label="Move left", command=C(lambda: self.move_page(-1)))
        m.add_command(label="Move right", command=C(lambda: self.move_page(1)))
        m.add_separator()
        m.add_command(label="Delete", command=C(self.delete_page))
        m.tk_popup(e.x_root, e.y_root)

    def switch_page(self, i):
        if i == self.page_idx:
            return
        self.page_idx = i
        self.sel = []
        self.rebuild_page_tabs()
        self.redraw_all()
        self.refresh_props()

    def new_page(self):
        self.push_undo()
        names = {p["name"] for p in self.doc["pages"]}
        n = len(self.doc["pages"]) + 1
        while "Page-%d" % n in names:
            n += 1
        self.doc["pages"].append(dm.new_page("Page-%d" % n))
        self.page_idx = len(self.doc["pages"]) - 1
        self.sel = []
        self.rebuild_page_tabs()
        self.redraw_all()
        self.refresh_props()

    def duplicate_page(self):
        self.push_undo()
        src = self.page
        ns, nc = dm.clone_items(self.doc, src["shapes"], src["conns"])
        nl = [dict(copy.deepcopy(ln), id=dm.next_id(self.doc, "l")) for ln in src.get("lines", [])]
        p = {"name": src["name"] + " (copy)", "shapes": ns, "conns": nc, "lines": nl}
        self.doc["pages"].insert(self.page_idx + 1, p)
        self.page_idx += 1
        self.sel = []
        self.rebuild_page_tabs()
        self.redraw_all()
        self.refresh_props()

    def rename_page(self):
        name = simpledialog.askstring(APP_NAME, "Page name:", initialvalue=self.page["name"], parent=self.root)
        if name and name.strip() and name.strip() != self.page["name"]:
            self.push_undo()
            self.page["name"] = name.strip()
            self.rebuild_page_tabs()

    def move_page(self, step):
        j = self.page_idx + step
        if 0 <= j < len(self.doc["pages"]):
            self.push_undo()
            pages = self.doc["pages"]
            pages[self.page_idx], pages[j] = pages[j], pages[self.page_idx]
            self.page_idx = j
            self.rebuild_page_tabs()

    def delete_page(self):
        if len(self.doc["pages"]) == 1:
            return messagebox.showinfo(APP_NAME, "A diagram needs at least one page.")
        if self.page["shapes"] and not messagebox.askyesno(APP_NAME, "Delete page '%s' and everything on it?"
                                                           % self.page["name"]):
            return
        self.push_undo()
        del self.doc["pages"][self.page_idx]
        self.page_idx = max(0, self.page_idx - 1)
        self.sel = []
        self.rebuild_page_tabs()
        self.redraw_all()
        self.refresh_props()

    # ================================================================= files
    def _confirm_discard(self):
        if not self.modified:
            return True
        ans = messagebox.askyesnocancel(APP_NAME, "Save changes to %s?" %
                                        (os.path.basename(self.path) if self.path else "this diagram"))
        if ans is None:
            return False
        return self.save() if ans else True

    def _reset(self, doc, path):
        self.doc = doc
        self.path = path
        self.page_idx = 0
        self.sel = []
        self.undo_stack.clear()
        self.redo_stack.clear()
        self.modified = False
        for k, v in doc.get("images", {}).items():
            self.images.register(k, v)
        self.rebuild_page_tabs()
        self.update_title()
        self.refresh_props()

    def _import_menu(self):
        C = self._cmd
        m = tk.Menu(self.root, tearoff=0)
        m.add_command(label="Visio drawing (.vsdx)...", command=C(self.import_visio))
        m.add_command(label="Device list / BOQ (Excel or CSV)...", command=C(self.import_devices))
        x, y = self.root.winfo_pointerxy()
        m.tk_popup(x, y)

    def import_visio(self):
        if not self._confirm_discard():
            return
        p = filedialog.askopenfilename(parent=self.root, title="Import a Visio drawing",
                                       initialdir=self.settings.get("last_dir"),
                                       filetypes=[("Visio drawings", "*.vsdx"), ("All files", "*.*")])
        if p:
            self._import_file(p, "visio", confirmed=True)

    def import_devices(self):
        if not self._confirm_discard():
            return
        p = filedialog.askopenfilename(parent=self.root, title="Import a device list or BOQ",
                                       initialdir=self.settings.get("last_dir"),
                                       filetypes=[("Excel or CSV", "*.xlsx *.xlsm *.csv"), ("All files", "*.*")])
        if p:
            self._import_file(p, "table", confirmed=True)

    def _import_file(self, p, how, confirmed=False):
        """Build a new, unsaved diagram from a Visio drawing or a device list / BOQ, then show what happened."""
        if not confirmed and not self._confirm_discard():
            return
        import importers
        self.settings["last_dir"] = os.path.dirname(p)
        try:
            self.root.config(cursor="watch")
            self.root.update_idletasks()
            if how == "visio":
                doc, report = importers.import_vsdx(p)
            else:
                auto = messagebox.askyesnocancel(
                    APP_NAME, "Draw links automatically between the tiers (WAN > routers > firewalls > core > "
                              "distribution > access > servers > endpoints)?\n\n"
                              "If the file has a Links sheet (From / To device), those links are used instead.")
                if auto is None:
                    return
                doc, report = importers.import_table(p, auto_links=auto)
        except Exception as ex:
            return messagebox.showerror(APP_NAME, "Could not import %s:\n%s" % (os.path.basename(p), ex))
        finally:
            self.root.config(cursor="")
        self._reset(doc, None)
        self.modified = True
        self.update_title()
        self.fit()
        self.set_status("Imported %s - save it to keep it as a LinkMap diagram." % os.path.basename(p))
        messagebox.showinfo(APP_NAME, "Imported %s\n\n%s" % (os.path.basename(p), "\n".join("- " + r for r in report)))

    def new_file(self):
        if not self._confirm_discard():
            return
        self._reset(dm.new_doc(), None)
        self.zoom = 1.0
        self.redraw_all()
        self._scroll_to(-40, -40)

    def open_dialog(self):
        if not self._confirm_discard():
            return
        p = filedialog.askopenfilename(parent=self.root, title="Open diagram",
                                       initialdir=self.settings.get("last_dir"),
                                       filetypes=[("LinkMap diagrams and Visio drawings", "*%s *.vsdx" % FILE_EXT),
                                                  ("LinkMap diagrams", "*" + FILE_EXT), ("Visio drawings", "*.vsdx"),
                                                  ("All files", "*.*")])
        if p:
            self.open_file(p)

    def open_file(self, p):
        ext = os.path.splitext(p)[1].lower()
        if ext in (".vsdx", ".vsd", ".vsdm"):
            return self._import_file(p, "visio", confirmed=True)
        if ext in (".xlsx", ".xlsm", ".csv"):
            return self._import_file(p, "table", confirmed=True)
        try:
            doc = dm.load(p)
        except Exception as ex:
            return messagebox.showerror(APP_NAME, "Could not open %s:\n%s" % (p, ex))
        self.settings["last_dir"] = os.path.dirname(p)
        self._reset(doc, p)
        self.fit()
        self.set_status("Opened %s" % p)

    def save(self):
        if not self.path:
            return self.save_as()
        try:
            dm.save(self.doc, self.path)
        except OSError as ex:
            messagebox.showerror(APP_NAME, "Could not save:\n%s" % ex)
            return False
        self.modified = False
        self.update_title()
        self.set_status("Saved %s" % self.path)
        return True

    def save_as(self):
        p = filedialog.asksaveasfilename(parent=self.root, title="Save diagram as", defaultextension=FILE_EXT,
                                         initialdir=self.settings.get("last_dir"),
                                         initialfile=os.path.basename(self.path) if self.path else "Network Diagram",
                                         filetypes=[("LinkMap diagrams", "*" + FILE_EXT)])
        if not p:
            return False
        self.path = p
        self.settings["last_dir"] = os.path.dirname(p)
        return self.save()

    def _export_name(self, ext, suffix=True):
        base = os.path.splitext(os.path.basename(self.path))[0] if self.path else "Network Diagram"
        if suffix and len(self.doc["pages"]) > 1:
            base += " - " + self.page["name"]
        return base + ext

    def _ask_export(self, ext, label, suffix=True):
        p = filedialog.asksaveasfilename(parent=self.root, title="Export " + label, defaultextension=ext,
                                         initialdir=self.settings.get("last_dir"),
                                         initialfile=self._export_name(ext, suffix),
                                         filetypes=[(label, "*" + ext)])
        if p:
            self.settings["last_dir"] = os.path.dirname(p)
        return p

    def export_png(self):
        p = self._ask_export(".png", "PNG image")
        if not p:
            return
        try:
            img = dm.page_to_image(self.page, self.images, scale=2.0)
            img.save(p, dpi=(192, 192))
        except Exception as ex:
            return messagebox.showerror(APP_NAME, "Export failed:\n%s" % ex)
        self.set_status("Exported %s (%d x %d px)" % (p, img.size[0], img.size[1]))

    def export_svg(self):
        p = self._ask_export(".svg", "SVG drawing")
        if not p:
            return
        try:
            svg = dm.page_to_svg(self.page, self.images)
            with open(p, "w", encoding="utf-8") as f:
                f.write(svg)
        except Exception as ex:
            return messagebox.showerror(APP_NAME, "Export failed:\n%s" % ex)
        self.set_status("Exported %s" % p)

    def export_pdf(self):
        p = self._ask_export(".pdf", "PDF document", suffix=False)
        if not p:
            return
        try:
            imgs = [dm.page_to_image(pg, self.images, scale=2.0).convert("RGB")
                    for pg in self.doc["pages"] if pg["shapes"]]
            if not imgs:
                raise ValueError("All pages are empty.")
            imgs[0].save(p, "PDF", resolution=192, save_all=True, append_images=imgs[1:])
        except Exception as ex:
            return messagebox.showerror(APP_NAME, "Export failed:\n%s" % ex)
        self.set_status("Exported %d page(s) to %s" % (len(imgs), p))

    def export_vsdx(self):
        if not any(pg["shapes"] for pg in self.doc["pages"]):
            return messagebox.showinfo(APP_NAME, "There is nothing to export yet.")
        p = self._ask_export(".vsdx", "Visio drawing", suffix=False)
        if not p:
            return
        try:
            import vsdx_export
            shapes, pages = vsdx_export.export(self.doc, self.images, p)
        except Exception as ex:
            return messagebox.showerror(APP_NAME, "Visio export failed:\n%s" % ex)
        self.set_status("Exported %d shapes on %d page(s) to %s" % (shapes, pages, p))

    def copy_image(self):
        try:
            import io
            import win32clipboard
            img = dm.page_to_image(self.page, self.images, scale=1.5).convert("RGB")
            buf = io.BytesIO()
            img.save(buf, "BMP")
            win32clipboard.OpenClipboard()
            try:
                win32clipboard.EmptyClipboard()
                win32clipboard.SetClipboardData(win32clipboard.CF_DIB, buf.getvalue()[14:])
            finally:
                win32clipboard.CloseClipboard()
        except ImportError:
            return messagebox.showerror(APP_NAME, "Copying images needs pywin32 (run setup.bat).")
        except Exception as ex:
            return messagebox.showerror(APP_NAME, "Copy failed:\n%s" % ex)
        self.set_status("Page copied to the clipboard - paste it into Word, PowerPoint or Outlook.")

    def export_inventory(self):
        p = self._ask_export(".xlsx", "Excel workbook", suffix=False)
        if not p:
            return
        try:
            nd, nl = dm.export_inventory(self.doc, p)
        except Exception as ex:
            return messagebox.showerror(APP_NAME, "Export failed:\n%s" % ex)
        self.set_status("Exported %d devices and %d links to %s" % (nd, nl, p))
        if messagebox.askyesno(APP_NAME, "Inventory exported (%d devices, %d links).\nOpen it now?" % (nd, nl)):
            os.startfile(p)

    # ================================================================= keys / close
    def _bind_keys(self):
        r = self.root
        C = self._cmd

        def guard(fn):
            def run(e):
                if isinstance(self.root.focus_get(), TEXT_INPUTS):
                    return None
                return C(fn)()
            return run

        for seq, fn in (("<Control-n>", self.new_file), ("<Control-o>", self.open_dialog),
                        ("<Control-s>", self.save), ("<Control-S>", self.save_as),
                        ("<Control-C>", self.copy_image), ("<Control-F>", self.bring_front),
                        ("<Control-B>", self.send_back), ("<Control-W>", self.fit)):
            r.bind(seq, C(fn))
        for seq, fn in (("<Control-z>", self.undo), ("<Control-y>", self.redo), ("<Control-c>", self.copy),
                        ("<Control-x>", self.cut), ("<Control-v>", self.paste), ("<Control-d>", self.duplicate),
                        ("<Control-a>", self.select_all), ("<Delete>", self.delete_selected),
                        ("<F2>", self.edit_selected_label)):
            r.bind(seq, guard(fn))
        r.bind("<Control-Key-1>", lambda e: self.tool.set("select"))
        r.bind("<Control-Key-3>", lambda e: self.tool.set("connect"))
        r.bind("<Escape>", lambda e: self._escape())
        for seq in ("<Control-plus>", "<Control-equal>", "<Control-KP_Add>"):
            r.bind(seq, lambda e: self.set_zoom(self.zoom * 1.25))
        for seq in ("<Control-minus>", "<Control-KP_Subtract>"):
            r.bind(seq, lambda e: self.set_zoom(self.zoom / 1.25))
        r.bind("<Control-Key-0>", lambda e: self.set_zoom(1.0))
        for key, dx, dy in (("Left", -1, 0), ("Right", 1, 0), ("Up", 0, -1), ("Down", 0, 1)):
            r.bind("<%s>" % key, guard(lambda dx=dx, dy=dy: self.nudge(dx * GRID, dy * GRID)))
            r.bind("<Shift-%s>" % key, guard(lambda dx=dx, dy=dy: self.nudge(dx, dy)))

    def _escape(self):
        if self.drag and self.drag["mode"] == "connect":
            self.canvas.delete(self.drag["line"])
            self.drag = None
        if self.tool.get() != "select":
            self.tool.set("select")
        elif self.sel and not isinstance(self.root.focus_get(), TEXT_INPUTS):
            self.sel = []
            self.draw_overlay()
            self.refresh_props()

    def show_about(self):
        """About window: app name, author and the full MIT licence text from LICENSE."""
        T = theme
        try:
            with open(os.path.join(HERE, "LICENSE"), encoding="utf-8") as f:
                licence = f.read().strip()
        except OSError:
            licence = "%s\n\nCopyright (c) %s %s" % (LICENSE_NAME, COPYRIGHT_YEAR, AUTHOR)
        win = tk.Toplevel(self.root)
        win.title("About %s" % APP_NAME)
        win.configure(bg=T.SURFACE)
        win.transient(self.root)
        win.resizable(False, False)
        try:
            win.iconbitmap(os.path.join(HERE, "app.ico"))
        except tk.TclError:
            pass
        head = tk.Frame(win, bg=T.HEADER)
        head.pack(fill="x")
        if getattr(self, "_logo", None):
            tk.Label(head, image=self._logo, bg=T.HEADER).pack(side="left", padx=(16, 8), pady=14)
        tk.Label(head, text=APP_NAME, bg=T.HEADER, fg="#ffffff", font=(T.UI_SEMI, 15)).pack(side="left")
        tk.Label(head, text="Version %s" % APP_VERSION, bg=T.HEADER, fg=T.HEADER_MUTED,
                 font=(T.UI, 10)).pack(side="left", padx=(10, 0), pady=(4, 0))
        body = tk.Frame(win, bg=T.SURFACE)
        body.pack(fill="both", expand=True, padx=18, pady=14)
        tk.Label(body, text="Visio-style network diagrams: devices, links, ports and IPs, with PNG, SVG, PDF,\n"
                            "Visio and Excel inventory export.", bg=T.SURFACE, fg=T.TEXT, font=(T.UI, 9),
                 justify="left").pack(anchor="w")
        tk.Label(body, text="Created by %s" % AUTHOR, bg=T.SURFACE, fg=T.TEXT, font=(T.UI_SEMI, 10)).pack(
            anchor="w", pady=(10, 0))
        tk.Label(body, text="Released under the %s" % LICENSE_NAME, bg=T.SURFACE, fg=T.MUTED,
                 font=(T.UI, 9)).pack(anchor="w", pady=(0, 8))
        box = tk.Text(body, width=88, height=22, wrap="word", font=(T.UI, 8), bg=T.BG, fg=T.TEXT, relief="flat",
                      highlightthickness=1, highlightbackground=T.BORDER, padx=8, pady=6)
        box.insert("1.0", licence)
        box.configure(state="disabled")
        box.pack(fill="both")
        ttk.Button(body, text="Close", style="Accent.TButton", command=win.destroy).pack(anchor="e", pady=(12, 0))
        win.bind("<Escape>", lambda e: win.destroy())
        win.update_idletasks()
        x = self.root.winfo_rootx() + (self.root.winfo_width() - win.winfo_width()) // 2
        y = self.root.winfo_rooty() + (self.root.winfo_height() - win.winfo_height()) // 3
        win.geometry("+%d+%d" % (max(0, x), max(0, y)))
        win.grab_set()

    def show_help(self):
        messagebox.showinfo(APP_NAME, (
            "Adding shapes\n"
            "  - Drag a shape from the palette onto the page, or click it to drop it in the middle.\n"
            "  - Import your own PNG icons (e.g. vendor icon sets) under Custom icons.\n\n"
            "Linking\n"
            "  - Ctrl+3 (Connector tool), then drag from one shape to another. Esc goes back.\n"
            "  - Set port labels (Gi1/0/1), link label, routing, arrows and dash in Properties.\n"
            "  - Several links between the same two devices are spread apart automatically.\n\n"
            "Editing\n"
            "  - Double-click or F2 to edit a label (Shift+Enter for a new line).\n"
            "  - Shift/Ctrl+click adds to the selection; drag on empty space to box-select.\n"
            "  - Drag the handles to resize (Shift keeps the proportions).\n"
            "  - Arrow keys nudge by the grid, Shift+arrow by 1 px; hold Alt while dragging to skip snapping.\n"
            "  - Zones move the devices inside them.  Align/distribute is under Arrange.\n\n"
            "View\n"
            "  - Ctrl+wheel zoom, wheel scroll, Shift+wheel horizontal, middle-drag pan.\n\n"
            "Output\n"
            "  - File > Export PNG / SVG / PDF (all pages), Copy page as image (Ctrl+Shift+C).\n"
            "  - File > Export inventory: Excel sheet of devices (IP, model, serial) and links."))

    def on_close(self):
        self.end_edit(True)
        self.commit_props()
        if not self._confirm_discard():
            return
        self.settings.update(conn_style=self.conn_style.get(), show_grid=self.show_grid.get(),
                             snap=self.snap_on.get(), zoomed=self.root.state() == "zoomed")
        if self.root.state() == "normal":
            self.settings["geometry"] = self.root.geometry()
        save_settings(self.settings)
        self.root.destroy()


def main():
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass
    root = tk.Tk()
    App(root, sys.argv[1] if len(sys.argv) > 1 else None)
    root.mainloop()


if __name__ == "__main__":
    main()
