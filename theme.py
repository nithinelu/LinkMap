"""Look and feel: colours, the ttk theme and a few custom widgets (icon buttons, cards, tooltips)."""
import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk

UI = "Segoe UI"
UI_SEMI = "Segoe UI Semibold"

# palette
HEADER = "#13283f"       # title band
HEADER_TEXT = "#ffffff"
HEADER_MUTED = "#9fb3c8"
ACCENT = "#1a6fd1"
ACCENT_DARK = "#14569f"
ACCENT_SOFT = "#e4effc"  # selected / active background
HOVER = "#eef3f9"
BG = "#f3f5f8"           # window background
SURFACE = "#ffffff"      # ribbon, panels, cards
BORDER = "#dde3ea"
DESK = "#e3e8ee"         # canvas around the page
TEXT = "#1f2d3d"
MUTED = "#6b7a8c"
ICON = "#2d4159"

# icon glyphs (Segoe Fluent Icons / Segoe MDL2 Assets)
G = dict(download="", new="", open="", save="", undo="", redo="", delete="",
         pointer="", link="", front="", back="", align="", zoom_in="",
         zoom_out="", fit="", photo="", copy="", excel="", search="",
         add="", down="", right="", help="", page="", info="",
         network="", library="", edit="", pdf="", touch="", grid="",
         straight="", elbow="", cursor="", shapes="", select="")


def icon_font():
    fams = set(tkfont.families())
    for f in ("Segoe Fluent Icons", "Segoe MDL2 Assets"):
        if f in fams:
            return f
    return UI


def apply(root):
    """Configure the ttk theme and Tk option defaults."""
    st = ttk.Style(root)
    st.theme_use("clam")
    root.configure(bg=BG)
    root.option_add("*Font", (UI, 9))
    root.option_add("*TCombobox*Listbox.font", (UI, 9))
    root.option_add("*TCombobox*Listbox.background", SURFACE)
    root.option_add("*TCombobox*Listbox.selectBackground", ACCENT)
    root.option_add("*TCombobox*Listbox.selectForeground", "#ffffff")
    root.option_add("*TCombobox*Listbox.relief", "flat")
    root.option_add("*Menu.font", (UI, 9))
    root.option_add("*Menu.activeBackground", ACCENT)
    root.option_add("*Menu.activeForeground", "#ffffff")

    st.configure(".", background=BG, foreground=TEXT, font=(UI, 9), bordercolor=BORDER,
                 lightcolor=SURFACE, darkcolor=BORDER, troughcolor=BG, focuscolor=ACCENT,
                 selectbackground=ACCENT, selectforeground="#ffffff", insertcolor=TEXT)
    st.configure("TFrame", background=BG)
    st.configure("Surface.TFrame", background=SURFACE)
    st.configure("Card.TFrame", background=SURFACE)
    st.configure("TLabel", background=BG, foreground=TEXT)
    st.configure("Card.TLabel", background=SURFACE, foreground=TEXT)
    st.configure("CardMuted.TLabel", background=SURFACE, foreground=MUTED, font=(UI, 8))
    st.configure("Section.TLabel", background=SURFACE, foreground=MUTED, font=(UI_SEMI, 8))
    st.configure("PanelHead.TLabel", background=SURFACE, foreground=TEXT, font=(UI_SEMI, 12))
    st.configure("Small.TLabel", background=BG, foreground=MUTED, font=(UI, 8))
    st.configure("Status.TLabel", background=SURFACE, foreground=MUTED, font=(UI, 8))

    field = dict(fieldbackground=SURFACE, background=SURFACE, bordercolor=BORDER, lightcolor=SURFACE,
                 darkcolor=SURFACE, padding=(5, 3), arrowcolor=MUTED, arrowsize=12)
    focus = dict(bordercolor=[("focus", ACCENT), ("hover", "#b9c6d6")],
                 lightcolor=[("focus", ACCENT)], darkcolor=[("focus", ACCENT)])
    for s in ("TEntry", "TCombobox", "TSpinbox"):
        st.configure(s, **field)
        st.map(s, **focus)
    st.map("TCombobox", fieldbackground=[("readonly", SURFACE), ("disabled", BG)],
           foreground=[("disabled", MUTED)], selectbackground=[("readonly", SURFACE)],
           selectforeground=[("readonly", TEXT)])
    st.map("TEntry", fieldbackground=[("disabled", BG)])

    st.configure("TCheckbutton", background=SURFACE, foreground=TEXT, indicatorbackground=SURFACE,
                 indicatorforeground="#ffffff", indicatormargin=(0, 0, 6, 0), padding=2)
    st.map("TCheckbutton", indicatorbackground=[("selected", ACCENT), ("active", HOVER)],
           background=[("active", SURFACE)])

    st.configure("TButton", background=SURFACE, foreground=TEXT, bordercolor=BORDER, lightcolor=SURFACE,
                 darkcolor=SURFACE, padding=(10, 4), relief="flat")
    st.map("TButton", background=[("pressed", ACCENT_SOFT), ("active", HOVER)],
           bordercolor=[("active", "#b9c6d6")])
    st.configure("Accent.TButton", background=ACCENT, foreground="#ffffff", bordercolor=ACCENT,
                 lightcolor=ACCENT, darkcolor=ACCENT)
    st.map("Accent.TButton", background=[("pressed", ACCENT_DARK), ("active", ACCENT_DARK)],
           bordercolor=[("active", ACCENT_DARK)])

    for orient in ("Vertical", "Horizontal"):
        st.configure("%s.TScrollbar" % orient, gripcount=0, background="#cbd3dd", troughcolor=BG,
                     bordercolor=BG, lightcolor="#cbd3dd", darkcolor="#cbd3dd", arrowcolor=MUTED,
                     arrowsize=11, relief="flat")
        st.map("%s.TScrollbar" % orient, background=[("active", "#aab5c3")])
    st.configure("TSeparator", background=BORDER)
    st.configure("TPanedwindow", background=BORDER)
    st.configure("Sash", sashthickness=1, gripcount=0, background=BORDER, lightcolor=BORDER,
                 darkcolor=BORDER, bordercolor=BORDER)
    st.configure("Zoom.Horizontal.TScale", background=SURFACE, troughcolor="#d5dce5",
                 bordercolor=SURFACE, lightcolor=SURFACE, darkcolor=SURFACE, sliderlength=12,
                 sliderthickness=12, gripcount=0)
    st.map("Zoom.Horizontal.TScale", background=[("active", ACCENT_SOFT)])
    return st


class Tooltip:
    def __init__(self, widget, text):
        self.widget, self.text, self.win, self.after = widget, text, None, None
        widget.bind("<Enter>", self._enter, add="+")
        widget.bind("<Leave>", self._leave, add="+")
        widget.bind("<ButtonPress>", self._leave, add="+")

    def _enter(self, _):
        self.after = self.widget.after(550, self._show)

    def _show(self):
        w = self.widget
        self.win = t = tk.Toplevel(w)
        t.wm_overrideredirect(True)
        t.configure(bg="#1f2933")
        tk.Label(t, text=self.text, bg="#1f2933", fg="#ffffff", font=(UI, 8), padx=8, pady=4,
                 justify="left").pack()
        t.update_idletasks()
        x = w.winfo_rootx() + w.winfo_width() // 2 - t.winfo_width() // 2
        t.wm_geometry("+%d+%d" % (max(0, x), w.winfo_rooty() + w.winfo_height() + 6))

    def _leave(self, _):
        if self.after:
            self.widget.after_cancel(self.after)
            self.after = None
        if self.win:
            self.win.destroy()
            self.win = None


class IconButton(tk.Frame):
    """Ribbon button: an icon glyph with a caption under it. Optional toggle (radio) behaviour."""

    def __init__(self, parent, glyph, text, command, tip=None, variable=None, value=None, small=False):
        self.base = parent.cget("bg")
        super().__init__(parent, bg=self.base, cursor="hand2", padx=7 if not small else 4, pady=3)
        self.command, self.variable, self.value = command, variable, value
        self.hover = False
        self.icon = tk.Label(self, text=glyph, font=(icon_font(), 13 if small else 17), bg=self.base, fg=ICON)
        self.icon.pack(side="left" if small else "top")
        self.cap = tk.Label(self, text=text, font=(UI, 8), bg=self.base, fg=TEXT)
        if text:
            self.cap.pack(side="left" if small else "top", padx=(4, 0) if small else 0)
        for w in (self, self.icon, self.cap):
            w.bind("<Enter>", lambda e: self._set_hover(True))
            w.bind("<Leave>", lambda e: self._set_hover(False))
            w.bind("<ButtonRelease-1>", self._click)
        if tip:
            Tooltip(self, tip)
        if variable is not None:
            variable.trace_add("write", lambda *a: self._paint())
        self._paint()

    def _selected(self):
        return self.variable is not None and self.variable.get() == self.value

    def _set_hover(self, on):
        self.hover = on
        self._paint()

    def _paint(self):
        sel = self._selected()
        bg = ACCENT_SOFT if sel else HOVER if self.hover else self.base
        for w in (self, self.icon, self.cap):
            w.configure(bg=bg)
        self.icon.configure(fg=ACCENT if sel else ICON)
        self.cap.configure(fg=ACCENT_DARK if sel else TEXT)

    def _click(self, e):
        x, y = e.x_root - self.winfo_rootx(), e.y_root - self.winfo_rooty()
        if not (0 <= x <= self.winfo_width() and 0 <= y <= self.winfo_height()):
            return
        if self.variable is not None:
            self.variable.set(self.value)
        if self.command:
            self.command()


def ribbon_group(parent, title):
    """A titled group of ribbon buttons; returns the frame to put buttons in."""
    outer = tk.Frame(parent, bg=SURFACE)
    outer.pack(side="left", fill="y")
    inner = tk.Frame(outer, bg=SURFACE)
    inner.pack(side="top", fill="both", expand=True, padx=4)
    tk.Label(outer, text=title, font=(UI, 7), bg=SURFACE, fg=MUTED).pack(side="bottom", pady=(0, 1))
    tk.Frame(parent, bg=BORDER, width=1).pack(side="left", fill="y", pady=6)
    return inner


def card(parent, title):
    """White card with a small caps title; returns the body frame (grid-able)."""
    outer = tk.Frame(parent, bg=SURFACE, highlightthickness=1, highlightbackground=BORDER)
    outer.pack(fill="x", pady=(0, 8))
    tk.Label(outer, text=title.upper(), font=(UI_SEMI, 8), bg=SURFACE, fg=MUTED,
             anchor="w").pack(fill="x", padx=10, pady=(7, 2))
    body = tk.Frame(outer, bg=SURFACE)
    body.pack(fill="x", padx=10, pady=(0, 9))
    body.columnconfigure(1, weight=1)
    return body
