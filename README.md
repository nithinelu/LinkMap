# LinkMap

LinkMap is a Visio-style desktop editor for network diagrams (Python + Tkinter). Version 2.0.0.

## Start
- Desktop / Start Menu shortcut **LinkMap**, or `run_app.bat`.
- First time on a new PC: `setup.bat` (installs Pillow, openpyxl, pywin32 and olefile, adds the shortcuts,
  and makes `.netdiag` files open in the app).

## Drawing
| Action | How |
|---|---|
| Add a device | Drag it from the **Shapes** palette onto the page (or click it to drop it in the middle) |
| Link two devices | **Ctrl+3** (Connector tool), then drag from one shape to the other. **Esc** goes back to the pointer |
| Rename | Double-click or **F2**. Shift+Enter adds a new line |
| Device details | Properties panel: IP, model, serial, location, notes, colours, font, size |
| Link details | Properties panel: link label, **From port / To port** (e.g. Gi1/0/1), straight or right-angle routing, arrows, dashes, colour, width |
| Group a site / VLAN / DMZ | **Zone / Site** shape (Basic shapes). Moving a zone moves the devices inside it |
| Select several | Shift/Ctrl+click, or drag a box on empty space |
| Resize | Drag the handles (Shift keeps the proportions) |
| Nudge | Arrow keys (grid step), Shift+arrow (1 px). Hold **Alt** while dragging to turn snapping off |
| Align / distribute | **Arrange** menu (the first shape you selected is the reference) |
| Zoom / pan | Ctrl+wheel, Ctrl+ +/-, Fit button or the zoom slider. Wheel scrolls, Shift+wheel scrolls sideways, middle-drag pans |
| Pages | Tabs at the bottom: **+** adds a page; right-click a tab to rename, duplicate, move or delete it |

Several links between the same two devices (port-channels, redundant links) are spread apart automatically.

## Building a diagram from a file (File > Import, or the Import button)
- **Visio drawing (.vsdx)**, also through **File > Open**. Every page, with shapes, text, colours and line
  styles. Boxes that hold other boxes (racks, sites) become zones. Lines become real links: glued connectors
  link their two shapes; loose line segments are joined up and attached to the boxes they touch (a shared
  "bus" line becomes links from its hub to each box). Each link keeps its drawn route until you move one of its
  devices. Lines that join nothing (legend samples) stay as free lines you can move or delete. Stencil masters,
  groups and embedded pictures are supported. Old binary `.vsd` files must be saved as `.vsdx` in Visio first.
- **Device list / BOQ (Excel or CSV)**. LinkMap finds the header row and the columns it knows: Name/Hostname,
  Type/Role, Part Number/Model, Description, Qty, IP, Serial, Site/Page, Notes. Device types are recognised from
  roles, names or part numbers (C9300 = switch, FortiGate/FPR = firewall, C9800 = WLC, CP-... = phone, and so on).
  BOQ lines that are not devices (licences, optics, cables, network modules, support) are skipped and listed.
  Devices are laid out in tiers (WAN, routers, firewalls, core, distribution, access, servers and APs,
  endpoints), one page per site; large quantities become one "x N" node. Links come from a **Links** sheet
  (From / To device, ports, label) when there is one; otherwise LinkMap can draw them between the tiers.
  LinkMap's own inventory export (below) imports straight back.

## Icons
Click a category heading to open or close it; the search box looks inside every category.
- **Cisco 3D**: 135 icons from Cisco's PowerPoint icon library, Oct 2016 (the dark-navy "Default" style).
- **Cisco Classic**: 294 classic blue topology icons (the PMS 3015 JPG set), with the white background made transparent.
- **Fortinet Icons**: 66 Fortinet product and topology icons.
- **Hardware panels** (group): real front/rear-panel artwork, one category per product series.
  - **Fortinet** (included): 366 shapes in 14 series, including FortiGate, FortiSwitch, FortiAP, FortiAnalyzer /
    FortiManager / FortiAuthenticator / FortiMail, FortiWeb, FortiDDoS, FortiNAC, FortiProxy, FortiSandbox, FortiVoice,
    FortiExtender and accessories.
  - **Cisco** (build it yourself, about 3,500 shapes / 174 MB, so it is not in the repository): see below.

Cisco says its topology icons may be used freely but not altered
(https://www.cisco.com/c/en/us/about/brand-center/network-topology-icons.html). To refresh them, download
`icon-library-production-oct2016.zip` and `3015_jpeg.zip` from that page, extract them (the pptx into
`<work>\pptx\lib.pptx`, the JPGs into `<work>\jpg\`), then run `python tools\convert_cisco_icons.py <work> icons`.

### Adding hardware panels from Visio stencils (no Visio needed)
- **Cisco** (old binary `.vss`): download the stencil ZIPs from
  https://www.cisco.com/c/en/us/products/visio-stencil-listing.html into a folder, then run
  `python tools\convert_cisco_stencils.py <folder with the zips> icons`. `tools\vss_reader.py` reads the `.vss`
  files directly. Shapes are named from each shape's own Part Number and View properties (e.g. `C1000-24P Front`),
  blank overlay layers are dropped, and very old stencils (Visio 2002 and earlier) are skipped.
- **Fortinet or any modern `.vssx` stencil**: `python tools\convert_vssx_stencils.py "<Fortinet Visio Stencil.zip
  or folder>" icons Fortinet`. Fortinet's pack is at https://www.fortinet.com/resources/icon-library.

Any sub-folder of `icons\` shows up as its own palette category; folders named `HW - ...` go under Hardware panels.
Wide panels are placed about 320 px wide so the ports stay readable.

## Your own icons
Under **Custom icons** in the palette, choose **Import icon image...** and pick PNG/JPG files. They are copied
into `icons\` and stay in the palette. Each diagram stores its own copy of the icons it uses, so the `.netdiag`
file works on any PC.

## Output
- **File > Export page as PNG** (high resolution) or **SVG**.
- **File > Export all pages to PDF**.
- **Visio** (File > Export as Visio drawing): a `.vsdx` with every page. Zones and basic shapes become native,
  editable Visio shapes; device icons are pictures with their name/IP label underneath; links are Visio
  connectors glued to both devices, on the same route, with their labels.
- **Copy image** (Ctrl+Shift+C) puts the page on the clipboard so you can paste it into Word, PowerPoint or Outlook.
- **Inventory**: an Excel workbook with a *Devices* sheet (name, type, IP, model, serial, location, notes)
  and a *Links* sheet (device, port, device, port, label).

## Files
- `diagram_app.py`: the GUI (canvas, palette, properties, menus); `theme.py`: colours, icons and widgets
- `render.py`: drawing engine. The same routines draw the screen (Tk), PNG/PDF (Pillow) and SVG
- `stencils.py`: built-in icons, each made of simple shapes in a 0..1 box
- `diagram_model.py`: file format (`.netdiag` = JSON), exports, inventory
- `importers.py`: Visio and device-list / BOQ import; `vsdx_export.py`: Visio export
- `tools\`: icon and stencil converters
- Settings: `%APPDATA%\LinkMap\settings.json`

## Changelog
### 2.0.0
- Renamed to LinkMap, with a new look: ribbon toolbar, card-style properties, page on a desk, zoom slider,
  About window with author and MIT licence.
- Import: Visio drawings (.vsdx) and device lists / BOQs (Excel or CSV) with automatic tiered layout.
- Visio export: links are now glued connectors; free lines and imported routes are exported too.
- Free-standing lines (from imports) that can be selected, moved and deleted.
- Icons: Cisco 3D and Cisco Classic sets, Fortinet icons and Fortinet hardware panels; Hardware panels group;
  faster palette with search.
- Converters for Cisco `.vss` and any `.vssx` stencils.

## License
MIT License. Copyright (c) 2026 Nithin Eluvathingal. See [LICENSE](LICENSE).
