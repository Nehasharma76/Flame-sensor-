"""Builds the project report PDF (and its figures) from the REAL project code.

Run:  python docs/generate_report.py        (needs: reportlab, matplotlib; the app's own requirements)
All simulation figures and result tables are computed by importing the project modules, so the
report always matches the code.
"""
from __future__ import annotations

import sys
from datetime import datetime, timedelta
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch, Rectangle
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import cm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (BaseDocTemplate, Frame, Image, KeepTogether, PageBreak, PageTemplate, Paragraph,
                                Preformatted, Spacer, Table, TableStyle)
from reportlab.platypus.tableofcontents import TableOfContents

ROOT = Path(__file__).resolve().parent
APP = ROOT.parent / "smart_fire_system"
sys.path.insert(0, str(APP))

import config  # noqa: E402
from modules.building import Building  # noqa: E402
from modules.fire_detection import FireDetector  # noqa: E402
from modules.fire_spread import predict_fire_arrival  # noqa: E402
from modules.route_planner import format_route, plan_evacuation  # noqa: E402
from modules.simulator import SCENARIOS, SensorSimulator  # noqa: E402

FIG = ROOT / "figures"
SHOT = ROOT / "screenshots"
T0 = datetime(2026, 12, 8, 12, 0, 0)

# ------------------------------------------------------------------ fonts (DejaVu ships with matplotlib)
_fd = Path(matplotlib.get_data_path()) / "fonts" / "ttf"
for name, f in [("Serif", "DejaVuSerif.ttf"), ("Serif-B", "DejaVuSerif-Bold.ttf"), ("Serif-I", "DejaVuSerif-Italic.ttf"),
                ("Sans", "DejaVuSans.ttf"), ("Sans-B", "DejaVuSans-Bold.ttf"), ("Mono", "DejaVuSansMono.ttf")]:
    pdfmetrics.registerFont(TTFont(name, str(_fd / f)))
pdfmetrics.registerFontFamily("Serif", normal="Serif", bold="Serif-B", italic="Serif-I", boldItalic="Serif-B")

# =================================================================== data from the real code
B = Building.from_json(config.BUILDING_FILE)
NAMES = {r.id: r.name for r in B.rooms}


def simulate(setup, seconds, sensor):
    class Clk:
        t = 0.0

        def __call__(self):
            return self.t
    clk = Clk()
    sim = SensorSimulator(config.SENSOR_MAP, clock=clk)
    det = FireDetector(config.SENSOR_MAP, NAMES)
    setup(sim)
    rows, events = [], []
    for k in range(seconds):
        clk.t = float(k)
        ev = det.update(sim.read_sensor_data(), T0 + timedelta(seconds=k))
        s = det._sensors[sensor]
        rows.append((k, s.temp, s.smoke, s.flame, s.score, s.status))
        events += [(k, e.event) for e in ev if e.sensor_id == sensor]
    return rows, events


def run_scenario(sc):
    sim = SensorSimulator(config.SENSOR_MAP)
    sim.apply_scenario(sc)
    det = FireDetector(config.SENSOR_MAP, NAMES)
    det.update(sim.read_sensor_data(), T0)
    fires = det.fire_room_ids()
    bfs = plan_evacuation(B, fires, sc.blocked_nodes)
    spread = predict_fire_arrival(B, fires) if fires else {}
    td = plan_evacuation(B, fires, sc.blocked_nodes, spread=spread, horizon_s=60) if fires else bfs
    return det, fires, bfs, td


# =================================================================== figures
def box(ax, x, y, w, h, text, fc="#e0f2fe", ec="#0369a1", fs=8.5, bold=False):
    ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0.02,rounding_size=0.06", fc=fc, ec=ec, lw=1.4))
    ax.text(x + w / 2, y + h / 2, text, ha="center", va="center", fontsize=fs, fontweight="bold" if bold else "normal")


def arrow(ax, x0, y0, x1, y1, text="", c="#334155"):
    ax.annotate("", xy=(x1, y1), xytext=(x0, y0), arrowprops=dict(arrowstyle="-|>", color=c, lw=1.4))
    if text:
        ax.text((x0 + x1) / 2 + 0.05, (y0 + y1) / 2 + 0.08, text, fontsize=7, color=c, ha="left")


def fig_block():
    fig, ax = plt.subplots(figsize=(9, 6.2)); ax.set_xlim(0, 10); ax.set_ylim(0, 7); ax.axis("off")
    box(ax, 0.2, 5.6, 2.6, 1.1, "FLAME SENSORS\nKY-026 x 8\n(digital)", "#fee2e2", "#b91c1c")
    box(ax, 3.7, 5.6, 2.6, 1.1, "SMOKE SENSORS\nMQ-2 x 8\n(analog)", "#e2e8f0", "#475569")
    box(ax, 7.2, 5.6, 2.6, 1.1, "TEMPERATURE\nLM35 x 8\n(analog)", "#ffedd5", "#c2410c")
    box(ax, 2.9, 3.9, 4.2, 1.1, "ARDUINO MEGA 2560\nADC averaging | local buzzer\nUSB serial  S3:F=1,G=640,T=71.5", "#dcfce7", "#15803d", bold=True)
    for x in (1.5, 5.0, 8.5):
        arrow(ax, x, 5.6, 5.0, 5.0)
    box(ax, 0.2, 2.2, 3.6, 1.1, "SIMULATOR (no hardware)\nphysical fire-growth model\nsame text protocol", "#f3e8ff", "#7e22ce")
    box(ax, 3.2, 0.2, 3.6, 1.4, "FUSION DETECTOR\nscore -> NORMAL / WARNING / FIRE\ndebounce | hysteresis | OFFLINE", "#fef9c3", "#a16207", bold=True)
    arrow(ax, 5.0, 3.9, 5.0, 1.6, " read_sensor_data()")
    arrow(ax, 2.0, 2.2, 3.5, 1.6)
    box(ax, 7.2, 3.0, 2.6, 0.95, "FIRE-SPREAD\nPREDICTION\n(Dijkstra)", "#e0f2fe", "#0369a1")
    box(ax, 7.2, 1.7, 2.6, 0.95, "TIME-AWARE\nROUTING\n(Dijkstra / BFS)", "#e0f2fe", "#0369a1")
    box(ax, 7.2, 0.2, 2.6, 1.2, "ALERTS | ANALYTICS\nTelegram | e-mail | SMS\nwebhook | ESP32 | SQLite", "#e0f2fe", "#0369a1")
    arrow(ax, 6.8, 1.2, 7.2, 3.4); arrow(ax, 6.8, 1.0, 7.2, 2.2); arrow(ax, 6.8, 0.7, 7.2, 0.8)
    ax.text(0.2, 0.7, "Streamlit dashboard:\nmap | alert panel | sensor cards\nanalytics | history | export", fontsize=8, va="center")
    fig.tight_layout(); fig.savefig(FIG / "block_diagram.png", dpi=170); plt.close(fig)


def fig_wiring():
    fig, ax = plt.subplots(figsize=(9, 6.6)); ax.set_xlim(0, 10); ax.set_ylim(0, 8); ax.axis("off")
    box(ax, 3.7, 1.2, 2.6, 5.6, "ARDUINO\nMEGA 2560\n\nD22-D29  <- flame D0\nA0-A7    <- MQ-2 AO\nA8-A15  <- LM35 OUT\nD30  -> buzzer\n5 V / GND\nUSB -> PC", "#dcfce7", "#15803d", fs=9, bold=True)
    for i in range(8):
        y = 6.6 - i * 0.62
        box(ax, 0.1, y - 0.22, 1.7, 0.44, f"KY-026  Room 10{i + 1}", "#fee2e2", "#b91c1c", fs=7)
        ax.plot([1.8, 3.7], [y, y], color="#b91c1c", lw=1); ax.text(2.75, y + 0.06, f"D{22 + i}", fontsize=6.5, ha="center")
        box(ax, 8.2, y - 0.22, 1.7, 0.44, f"MQ-2  A{i}", "#e2e8f0", "#475569", fs=7)
        ax.plot([6.3, 8.2], [y, y], color="#475569", lw=1)
    ax.text(5.0, 0.8, "LM35 sensors -> A8 ... A15 (one per room) | buzzer + 220 ohm -> D30 | all sensors on 5 V / GND",
            ha="center", fontsize=8)
    ax.text(5.0, 7.5, "Pin-level wiring (8 rooms x 3 sensors)", ha="center", fontsize=11, fontweight="bold")
    fig.tight_layout(); fig.savefig(FIG / "wiring.png", dpi=170); plt.close(fig)


def fig_flow():
    fig, ax = plt.subplots(figsize=(9, 6.4)); ax.set_xlim(0, 10); ax.set_ylim(0, 8); ax.axis("off")
    box(ax, 3.2, 7.0, 3.6, 0.8, "New sample of room: flame, smoke, temp", "#e0f2fe", "#0369a1")
    box(ax, 3.2, 5.8, 3.6, 0.8, "Sanitise: out-of-range value -> ignored (fault)", "#f1f5f9", "#475569")
    box(ax, 3.2, 4.6, 3.6, 0.8, "score = .40 flame + .30 smoke + .30 temp", "#fef9c3", "#a16207")
    box(ax, 3.2, 3.4, 3.6, 0.8, "+0.15 if temp rise > 8.3 C/min (least squares)", "#fef9c3", "#a16207")
    box(ax, 0.1, 1.9, 2.8, 1.0, "score >= 0.55  OR\nflame x3 in a row  OR\ntemp >= 80 C", "#fee2e2", "#b91c1c")
    box(ax, 3.6, 1.9, 2.8, 1.0, "score >= 0.20", "#ffedd5", "#c2410c")
    box(ax, 7.1, 1.9, 2.8, 1.0, "otherwise", "#dcfce7", "#15803d")
    box(ax, 0.1, 0.4, 2.8, 0.9, "FIRE (instant)", "#ef4444", "#7f1d1d", bold=True)
    box(ax, 3.6, 0.4, 2.8, 0.9, "WARNING (instant)", "#fbbf24", "#92400e", bold=True)
    box(ax, 7.1, 0.4, 2.8, 0.9, "NORMAL: needs 3 calm\nsamples to lower level", "#86efac", "#166534")
    for y0, y1 in [(7.0, 6.6), (5.8, 5.4), (4.6, 4.2)]:
        arrow(ax, 5, y0, 5, y1)
    arrow(ax, 4.2, 3.4, 1.5, 2.9); arrow(ax, 5, 3.4, 5, 2.9); arrow(ax, 5.8, 3.4, 8.5, 2.9)
    for x in (1.5, 5.0, 8.5):
        arrow(ax, x, 1.9, x, 1.3)
    fig.tight_layout(); fig.savefig(FIG / "fusion_flow.png", dpi=170); plt.close(fig)


def fig_timeline():
    rows, events = simulate(lambda s: s.trigger_fire("S3"), 40, "S3")
    k = [r[0] for r in rows]
    fig, axs = plt.subplots(3, 1, figsize=(8.5, 6.6), sharex=True)
    axs[0].plot(k, [r[1] for r in rows], color="#ea580c"); axs[0].set_ylabel("Temperature (°C)")
    axs[0].axhline(config.TEMP_WARN_C, ls=":", c="#d97706"); axs[0].axhline(config.TEMP_FIRE_C, ls=":", c="#dc2626")
    axs[1].plot(k, [r[2] for r in rows], color="#475569"); axs[1].set_ylabel("Smoke (ADC)")
    axs[1].axhline(config.SMOKE_WARN_ADC, ls=":", c="#d97706"); axs[1].axhline(config.SMOKE_FIRE_ADC, ls=":", c="#dc2626")
    axs[2].fill_between(k, [r[4] for r in rows], color="#a78bfa", alpha=.7); axs[2].set_ylabel("Fusion score")
    axs[2].axhline(config.WARN_SCORE, ls=":", c="#d97706"); axs[2].axhline(config.FIRE_SCORE, ls=":", c="#dc2626")
    axs[2].set_xlabel("Time since ignition (s)")
    for t, e in events:
        for a in axs:
            a.axvline(t, c="#dc2626" if e == "FIRE" else "#d97706", lw=1.2)
        axs[0].text(t + .3, axs[0].get_ylim()[1] * .9, e, fontsize=8, fontweight="bold")
    fig.suptitle("Simulated growing fire in Room 103 (sensor S3)", fontsize=10)
    fig.tight_layout(); fig.savefig(FIG / "timeline.png", dpi=170); plt.close(fig)
    return events


def fig_false_alarms():
    out = {}
    for label, setup, sensor in [("Cooking smoke (S4)", lambda s: s.trigger_cooking_smoke("S4"), "S4"),
                                 ("Sun glare (S7)", lambda s: s.trigger_flame_glitch("S7"), "S7"),
                                 ("Real fire (S3)", lambda s: s.trigger_fire("S3"), "S3")]:
        rows, _ = simulate(setup, 120, sensor)
        out[label] = (sum(1 for r in rows if r[3] == 1), sum(1 for r in rows if r[5] == "WARNING"),
                      sum(1 for r in rows if r[5] == "FIRE"))
    fig, ax = plt.subplots(figsize=(8, 3.6))
    labels = list(out); x = range(len(labels)); w = .27
    ax.bar([i - w for i in x], [out[k][0] for k in labels], w, label="Flame-only detector (v1): alarm samples", color="#94a3b8")
    ax.bar(list(x), [out[k][1] for k in labels], w, label="Fusion: WARNING samples", color="#fbbf24")
    ax.bar([i + w for i in x], [out[k][2] for k in labels], w, label="Fusion: FIRE samples", color="#dc2626")
    ax.set_xticks(list(x)); ax.set_xticklabels(labels); ax.set_ylabel("samples in 120 s"); ax.legend(fontsize=7)
    fig.tight_layout(); fig.savefig(FIG / "false_alarms.png", dpi=170); plt.close(fig)
    return out


def fig_spread():
    fig, ax = plt.subplots(figsize=(4.6, 7.2))
    arr = predict_fire_arrival(B, ["ROOM_103"])
    cmap = matplotlib.colormaps["YlOrRd_r"]
    for n in B.nodes:
        t = arr.get(n.id)
        fc = "#ef4444" if t == 0 else ("#dcfce7" if t is None else cmap(min(t, 220) / 260))
        ax.add_patch(Rectangle((n.x0, n.y0), n.w, n.h, fc=fc, ec="#334155", lw=1.2))
        ax.text(n.x, n.y, n.name + ("\nFIRE" if t == 0 else (f"\n{t:.0f} s" if t else "")), ha="center", va="center", fontsize=7.5)
    ax.set_xlim(0, B.canvas_width); ax.set_ylim(0, B.canvas_height); ax.axis("off")
    ax.set_title("Predicted fire arrival time\n(fire in Room 103)", fontsize=9)
    fig.tight_layout(); fig.savefig(FIG / "spread.png", dpi=170); plt.close(fig)


def fig_routes():
    fig, ax = plt.subplots(figsize=(8, 3.4))
    labels, bfs_t, td_t = [], [], []
    for sc in SCENARIOS:
        det, fires, bfs, td = run_scenario(sc)
        if not fires or not td.routes[0].found or not bfs.routes[0].found:
            continue
        r = bfs.routes[0]
        labels.append(sc.title.split("(")[0].strip()[:18])
        bfs_t.append(sum(B.distance_m(a, c) for a, c in zip(r.path, r.path[1:])) / config.WALK_SPEED_MPS)
        td_t.append(td.routes[0].time_s)
    x = range(len(labels)); w = .38
    ax.bar([i - w / 2 for i in x], bfs_t, w, label="BFS (fewest doors)", color="#94a3b8")
    ax.bar([i + w / 2 for i in x], td_t, w, label="Time-aware Dijkstra", color="#2563eb")
    ax.set_xticks(list(x)); ax.set_xticklabels(labels, fontsize=7); ax.set_ylabel("walking time to exit (s)"); ax.legend(fontsize=8)
    fig.tight_layout(); fig.savefig(FIG / "routes.png", dpi=170); plt.close(fig)


# =================================================================== document
ACC = colors.HexColor("#b91c1c")
S = {
    "body": ParagraphStyle("body", fontName="Serif", fontSize=10.5, leading=16, alignment=TA_JUSTIFY, spaceAfter=7),
    "h1": ParagraphStyle("h1", fontName="Sans-B", fontSize=17, leading=22, textColor=ACC, spaceAfter=12, spaceBefore=4),
    "h2": ParagraphStyle("h2", fontName="Sans-B", fontSize=12, leading=16, textColor=colors.HexColor("#1e293b"), spaceBefore=8, spaceAfter=5),
    "cap": ParagraphStyle("cap", fontName="Serif-I", fontSize=9, leading=12, alignment=TA_CENTER, spaceAfter=10, textColor=colors.HexColor("#475569")),
    "bul": ParagraphStyle("bul", fontName="Serif", fontSize=10.5, leading=15, leftIndent=16, bulletIndent=4, spaceAfter=3, alignment=TA_JUSTIFY),
    "code": ParagraphStyle("code", fontName="Mono", fontSize=8, leading=10.5),
    "cell": ParagraphStyle("cell", fontName="Serif", fontSize=8.8, leading=11.5),
    "cellb": ParagraphStyle("cellb", fontName="Sans-B", fontSize=8.5, leading=11, textColor=colors.white),
    "ctr": ParagraphStyle("ctr", fontName="Serif", fontSize=12, leading=18, alignment=TA_CENTER, spaceAfter=6),
}


class Doc(BaseDocTemplate):
    def __init__(self, path):
        super().__init__(str(path), pagesize=A4, leftMargin=2.3 * cm, rightMargin=2.3 * cm, topMargin=2.3 * cm, bottomMargin=2.2 * cm,
                         title="Smart Fire Detection and Evacuation System - Advanced Version", author="Neha Sharma")
        self.addPageTemplates([PageTemplate("p", [Frame(self.leftMargin, self.bottomMargin, self.width, self.height, id="f")], onPage=self._deco)])

    def _deco(self, c, d):
        if d.page > 1:
            c.setFont("Sans", 8); c.setFillColor(colors.HexColor("#64748b"))
            c.drawString(2.3 * cm, A4[1] - 1.5 * cm, "Smart Fire Detection & Evacuation System - Advanced Version")
            c.drawRightString(A4[0] - 2.3 * cm, 1.3 * cm, f"{d.page}")
            c.setStrokeColor(colors.HexColor("#e2e8f0")); c.line(2.3 * cm, A4[1] - 1.7 * cm, A4[0] - 2.3 * cm, A4[1] - 1.7 * cm)

    def afterFlowable(self, f):
        if isinstance(f, Paragraph) and f.style.name == "h1":
            self.notify("TOCEntry", (0, f.getPlainText(), self.page))


def P(t, s="body"):
    return Paragraph(t, S[s])


def H1(t):
    return P(t, "h1")


def H2(t):
    return P(t, "h2")


def bullets(items):
    return [Paragraph(i, S["bul"], bulletText="•") for i in items]


def img(path, width_cm, cap):
    from PIL import Image as PI
    w, h = PI.open(path).size
    return KeepTogether([Image(str(path), width=width_cm * cm, height=width_cm * cm * h / w), P(cap, "cap")])


def table(rows, widths, head=True):
    data = [[Paragraph(str(c), S["cellb"] if (head and i == 0) else S["cell"]) for c in r] for i, r in enumerate(rows)]
    t = Table(data, colWidths=[w * cm for w in widths], repeatRows=1 if head else 0)
    st = [("GRID", (0, 0), (-1, -1), .5, colors.HexColor("#cbd5e1")), ("VALIGN", (0, 0), (-1, -1), "TOP"),
          ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f8fafc")]),
          ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3)]
    if head:
        st.append(("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1e293b")))
    t.setStyle(TableStyle(st))
    return t


def code(text):
    return KeepTogether([Preformatted(text, S["code"])])


def cropped(name):
    """Dashboard screenshot without the sidebar (keeps the report readable)."""
    from PIL import Image as PI
    im = PI.open(SHOT / name)
    w, h = im.size
    out = FIG / f"crop_{name}"
    im.crop((750, 270, min(w, 2880), min(h, 2360))).save(out)
    return out


def build():
    FIG.mkdir(exist_ok=True)
    fig_block(); fig_wiring(); fig_flow(); events = fig_timeline(); fa = fig_false_alarms(); fig_spread(); fig_routes()
    warn_t = next(t for t, e in events if e == "WARNING")
    fire_t = next(t for t, e in events if e == "FIRE")

    story = []
    # ---------------- title page
    story += [Spacer(1, 1.2 * cm), P("<font name='Sans-B' size=11>SHRI MATA VAISHNO DEVI UNIVERSITY, KATRA</font>", "ctr"),
              P("School of Electronics and Communication Engineering", "ctr"), Spacer(1, 1.6 * cm),
              P("<font name='Sans-B' size=22 color='#b91c1c'>SMART FIRE DETECTION,<br/>FIRE LOCALIZATION AND<br/>EVACUATION ROUTE SYSTEM</font>", "ctr"),
              Spacer(1, .4 * cm), P("<font name='Sans' size=13>Advanced Version (v2)</font>", "ctr"),
              P("Multi-sensor fusion · fire-spread prediction · time-aware routing · IoT alerts", "ctr"), Spacer(1, 1.4 * cm),
              Image(str(FIG / "block_diagram.png"), width=11 * cm, height=11 * cm * 6.2 / 9), Spacer(1, 1.2 * cm),
              P("Project Report submitted for the degree of <b>Bachelor of Technology</b><br/>in Electronics and Communication Engineering", "ctr"),
              Spacer(1, .8 * cm), table([["Submitted by", "Neha Sharma (Entry No. 23BEC036)"],
                                         ["Under the supervision of", "______________________________"],
                                         ["Date", "December 2026"]], [5, 9], head=False), PageBreak()]
    # ---------------- certificate
    story += [H1("CERTIFICATE"), Spacer(1, .6 * cm),
              P("This is to certify that the project report entitled <b>“Smart Fire Detection, Fire Localization and Evacuation Route System "
                "(Advanced Version)”</b> is a bonafide record of the work carried out by <b>Neha Sharma</b> (Entry No. 23BEC036), "
                "B.Tech Electronics and Communication Engineering, Shri Mata Vaishno Devi University, Katra, under my supervision and guidance."),
              Spacer(1, 3 * cm), table([["Supervisor", "Head of Department"], ["Name: ______________________", "Name: ______________________"],
                                        ["Signature: ________________", "Signature: ________________"]], [7, 7], head=False), PageBreak()]
    # ---------------- index
    toc = TableOfContents(); toc.levelStyles = [ParagraphStyle("t0", fontName="Sans", fontSize=10.5, leading=20)]
    story += [H1("INDEX"), toc, PageBreak()]
    # ---------------- acknowledgement + abstract
    story += [H1("ACKNOWLEDGEMENT"),
              P("I express my sincere gratitude to my project supervisor for guidance and encouragement throughout this work, and to the faculty of the "
                "Department of Electronics and Communication Engineering for providing the laboratory facilities and the academic environment in which "
                "this project could be completed. I also thank my friends and family for their continuous support. The first version of this project was "
                "built as a college prototype; this report describes the advanced version that extends it with sensor fusion, prediction, routing and "
                "alerting."), PageBreak(),
              H1("ABSTRACT"),
              P("Fires in buildings become dangerous because of two delays: the delay before a fire is <i>reliably</i> detected, and the delay before "
                "people know <i>where to go</i>. The first version of this project detected flames with one KY-026 sensor per room and showed the "
                "shortest route to an exit on a Streamlit dashboard. It had three weaknesses: a single sensor type produces false alarms (sunlight, "
                "lighters) and misses fires that smoulder; the shortest route may pass through a place the fire reaches first; and alerts were "
                "displayed only on the dashboard."),
              P("The advanced version addresses all three. Every room now carries a <b>flame sensor, an MQ-2 smoke sensor and an LM35 temperature sensor</b>, "
                "read by an Arduino Mega. A <b>sensor-fusion detector</b> combines the three values (with rate-of-rise, flame debounce and hysteresis) into "
                "NORMAL, WARNING or FIRE. A <b>fire-spread model</b> predicts when the fire will reach each corridor and room, and a <b>time-aware Dijkstra "
                "planner</b> finds the fastest route that stays ahead of the fire, falling back to a clearly marked risky route if none exists. Alerts are sent through "
                "<b>Telegram, e-mail, SMS, webhook and an ESP32 siren node</b> with cool-down, reminders and all-clear messages; events and readings are stored "
                "in <b>SQLite</b> and can be exported as CSV. A physical simulator allows the full system to be demonstrated without hardware."),
              P(f"In simulation, a growing fire in Room 103 raised an early WARNING after {warn_t} s and a confirmed FIRE after {fire_t} s, while a "
                "cooking-smoke event and a flickering flame sensor produced no FIRE in 120 s. All 53 automated tests pass. Hardware validation of the "
                "complete system is left as future work."),
              PageBreak()]

    # ---------------- Ch1
    story += [H1("CHAPTER 1: INTRODUCTION"), H2("1.1 Background"),
              P("Building fires spread through smoke and heat long before flames are visible everywhere. Modern fire-alarm panels therefore combine several "
                "kinds of evidence (smoke, heat, flame) and treat a rapid temperature rise as an early sign. Evacuation guidance, however, is usually "
                "static: a printed map on a wall that does not know where the fire actually is."),
              H2("1.2 Problem statement"),
              P("Design a low-cost system that (i) detects fire and locates the room reliably with few false alarms, (ii) predicts how the fire may spread, "
                "(iii) computes an evacuation route that avoids burning and soon-to-burn areas, and (iv) notifies people remotely, with every decision "
                "logged for later review."),
              H2("1.3 Objectives"),
              *bullets(["Fuse flame, smoke and temperature evidence per room and classify NORMAL / WARNING / FIRE.",
                        "Reject common false alarms (cooking smoke, sun glare) without delaying a real detection.",
                        "Predict the time at which fire reaches each corridor and room.",
                        "Plan evacuation routes with walking times that remain ahead of the predicted fire.",
                        "Send alerts to phones and a siren node; keep a persistent log with CSV export.",
                        "Remain backward-compatible with the original flame-only Arduino protocol."]),
              H2("1.4 What changed from version 1"),
              table([["Aspect", "Version 1", "Version 2 (this report)"],
                     ["Sensing", "Flame only (0/1 per room)", "Flame + MQ-2 smoke + LM35 temperature per room"],
                     ["Decision", "Arduino 0/1 trusted blindly", "Fusion score, debounce, hysteresis, rate-of-rise, fault filter"],
                     ["Levels", "NORMAL / FIRE", "NORMAL / WARNING / FIRE (+ sensor OFFLINE)"],
                     ["Routing", "BFS, fewest doors", "Dijkstra with walking time, must beat the predicted fire; risky fallback"],
                     ["Prediction", "None", "Fire-spread arrival times, forecast horizon on the map"],
                     ["Alerts", "Dashboard text only", "Telegram, e-mail, SMS, webhook, ESP32 siren (cool-down, reminder, all-clear)"],
                     ["Data", "Session memory", "SQLite log, live charts, CSV export"],
                     ["Demo", "6 click scenarios", "Physical simulator, 8 scenarios incl. false alarms"],
                     ["Quality", "Basic tests", "53 automated tests"]], [3, 4.6, 8.4]),
              PageBreak()]

    # ---------------- Ch2
    story += [H1("CHAPTER 2: BLOCK DIAGRAM"),
              P("Figure 2.1 shows the complete system. The three sensor groups feed an Arduino Mega, which streams text lines over USB. The "
                "<i>same</i> interface, <font name='Mono'>read_sensor_data()</font>, is provided by the built-in simulator, so the rest of the software cannot "
                "tell whether readings come from real hardware or from simulation. The fusion detector produces a level per room; the spread predictor, "
                "route planner and alert manager then act on those levels."),
              img(FIG / "block_diagram.png", 15.5, "Figure 2.1: System block diagram"),
              H2("2.1 Software architecture"),
              table([["Module", "Responsibility"],
                     ["building.py", "Loads building.json, validates it, builds the connection graph (NetworkX), distances in metres"],
                     ["fire_detection.py", "Sensor states, fusion, debounce, hysteresis, rate-of-rise, OFFLINE detection, events"],
                     ["fire_spread.py", "Multi-source Dijkstra: seconds until the fire reaches each place"],
                     ["route_planner.py", "BFS planner (v1) and time-aware Dijkstra planner with risky fallback"],
                     ["simulator.py", "Physical fire-growth model, noise, false-alarm generators, 8 scenarios"],
                     ["serial_reader.py", "Non-blocking Arduino reader; parses legacy and raw protocol; last-seen times"],
                     ["alerts.py / notifier.py", "Message generation; Telegram, e-mail, SMS, webhook, ESP32 channels; AlertManager"],
                     ["storage.py", "SQLite events + readings, size-bounded, CSV export"],
                     ["analytics.py / map_view.py / ui_components.py", "Charts, alarm sound, building map, dashboard widgets"],
                     ["app.py", "Streamlit page: sidebar, tabs, glue"]], [5, 11]),
              PageBreak()]

    # ---------------- Ch3
    story += [H1("CHAPTER 3: CIRCUIT DIAGRAM"),
              P("Eight rooms with three sensors each need 8 digital and 16 analog inputs, which is exactly what an Arduino Mega 2560 offers. "
                "Every sensor is powered from the 5 V rail. The flame module's digital output D0 is read as a 0/1 flag; the MQ-2 analog output and the LM35 "
                "output are each averaged over 8 ADC samples to reduce noise."),
              img(FIG / "wiring.png", 14.5, "Figure 3.1: Wiring of the 8 sensor nodes to the Arduino Mega"),
              table([["Signal", "Mega pin", "Notes"],
                     ["KY-026 flame D0, rooms 1–8", "D22 … D29", "Many modules pull the pin LOW on flame; set FLAME_ACTIVE_LOW in the sketch"],
                     ["MQ-2 analog AO, rooms 1–8", "A0 … A7", "Needs 24–48 h first burn-in and ≈2 min warm-up each time"],
                     ["LM35 OUT, rooms 1–8", "A8 … A15", "10 mV per °C; T = ADC × 500 / 1023 with the 5 V reference"],
                     ["Local buzzer (with 220 Ω)", "D30", "Sounds on flame AND (smoke or heat) even if the PC is off"],
                     ["USB cable", "—", "9600 baud, lines such as S3:F=1,G=640,T=71.5"]], [5.5, 2.7, 7.8]),
              P("<i>Smaller setups:</i> the original Arduino Uno flame-only sketch is kept in <font name='Mono'>firmware/fire_node_uno_legacy</font> and works "
                "unchanged with the new software (the dashboard trusts its 0/1 verdict directly)."),
              PageBreak()]

    # ---------------- Ch4
    story += [H1("CHAPTER 4: WORKING PRINCIPLE"), H2("4.1 Serial protocol"),
              P("Two line formats are accepted and may be mixed. The raw format carries measurements; the legacy format carries a ready verdict."),
              code("S3:F=1,G=640,T=71.5     F = flame 0/1, G = MQ-2 ADC 0-1023, T = deg C  (any field may be omitted)\nS3:1                    legacy verdict from the v1 sketch (1 = fire)"),
              Spacer(1, 6), H2("4.2 Multi-sensor fusion"),
              P("For every room the detector normalises the smoke and temperature readings between a <i>warning</i> and a <i>fire</i> value and forms a weighted score:"),
              code("smoke_n = clamp((smoke - 300) / (600 - 300))        temp_n = clamp((temp - 40) / (65 - 40))\n"
                   "score   = 0.40*flame + 0.30*smoke_n + 0.30*temp_n  (+0.15 if temperature rises faster than 8.3 deg C/min)"),
              Spacer(1, 6),
              P("The weights express how strongly each kind of evidence indicates a fire: an actual flame is the strongest single indicator, smoke and heat "
                "together equally strong. No single sensor can reach the FIRE threshold (0.55) alone, which is the key to false-alarm rejection. The "
                "rate-of-rise term uses the least-squares slope of the last 10 s of temperature, which is far less sensitive to noise than the difference of two "
                "readings. The value 8.3 °C/min corresponds to the commonly used 15 °F/min rate-of-rise heat-detector setting. The weights and thresholds are "
                "design choices that were tuned on the simulator and should be re-tuned with real recorded data."),
              img(FIG / "fusion_flow.png", 13.5, "Figure 4.1: Fusion decision flow for one room"),
              H2("4.3 Making the decision robust"),
              *bullets(["<b>Flame debounce:</b> a flame alone becomes FIRE only after 3 consecutive samples; a flicker (sun glare, lighter) never does.",
                        "<b>Hysteresis:</b> the level goes <i>up</i> immediately but comes <i>down</i> only after 3 calm samples, so the alarm does not flicker.",
                        "<b>Sensor-fault filter:</b> values outside the plausible range (temperature −40…125 °C, smoke 0…1023) are ignored as an open or shorted circuit.",
                        "<b>Offline detection:</b> a sensor that sends nothing for 5 s is shown OFFLINE. A sensor that was in FIRE <i>stays</i> in FIRE: a burnt-out sensor must never clear a fire.",
                        "<b>Hard limit:</b> ≥ 80 °C is FIRE regardless of the score."]),
              H2("4.4 Fire-spread prediction"),
              P("Fire is assumed to travel through the same connections people use. Entering a corridor takes 30 s and entering a room 60 s (values in "
                "<font name='Mono'>config.py</font>); exits never burn. A multi-source Dijkstra algorithm starting from all burning rooms at t = 0 gives the "
                "predicted arrival time for every place. This is an explainable teaching model, not a physical fire simulation: real spread depends on fuel, "
                "ventilation, open doors and sprinklers."),
              img(FIG / "spread.png", 6.2, "Figure 4.2: Predicted fire arrival times for a fire in Room 103 (computed by fire_spread.py)"),
              H2("4.5 Time-aware evacuation routing"),
              P("Version 1 used Breadth-First Search, which minimises the number of doors. Version 2 gives every connection a walking time "
                "(distance ÷ walking speed, 1.2 m/s by default) and runs <b>Dijkstra's algorithm</b> [1] with one extra rule: a place may be entered only if the "
                "evacuee arrives at least 5 s <i>before</i> the predicted fire arrival. Because arriving earlier is never worse, Dijkstra remains optimal under "
                "these time windows. If no such route exists, the planner falls back to the fastest route that merely avoids blocked places and marks it "
                "<b>RISKY</b>, so people are warned instead of being told nothing. If every exit is unreachable the dashboard shows NO AVAILABLE ROUTE FOUND."),
              code("def find_safe_route(building, start, blocked, arrival, walk_speed, margin_s):\n"
                   "    heap = [(0.0, start)]\n"
                   "    while heap:\n"
                   "        t, node = heappop(heap)\n"
                   "        if node in exits: return path_to(node), t\n"
                   "        for nb in neighbours(node):\n"
                   "            nt = t + distance(node, nb) / walk_speed\n"
                   "            if nb in blocked or nt + margin_s > arrival.get(nb, inf): continue  # fire first\n"
                   "            if nt < best[nb]: best[nb] = nt; heappush(heap, (nt, nb))"),
              Spacer(1, 6), H2("4.6 Alert delivery"),
              P("The <i>AlertManager</i> sends a message when a room newly starts burning, repeats it every 120 s while the fire is active, and sends an "
                "<i>all-clear</i> afterwards; two messages are never closer than 15 s, so a flickering sensor cannot spam people. Sending runs in background "
                "threads so a slow network never freezes the dashboard, and a failing channel never blocks the others. Credentials are read from environment "
                "variables, never stored in the code. The message contains the location, the recommended exit, the route with its estimated walking time, and the "
                "places the fire may reach next. The network channels were tested with mocked network calls; live delivery needs the user's own tokens."),
              H2("4.7 Persistence and analytics"),
              P("Every event (FIRE, WARNING, CLEARED, SENSOR OFFLINE, BLOCKED, ALERT SENT, …) and a sensor snapshot every 5 s are stored in a SQLite file "
                "that is size-limited to 200 000 readings. The Analytics tab plots temperature, smoke and the fusion score with the threshold lines; the History "
                "tab exports events and readings as CSV."),
              PageBreak()]

    # ---------------- Ch5
    story += [H1("CHAPTER 5: COMPONENTS"), H2("5.1 Hardware"),
              table([["Component", "Qty", "Function"],
                     ["Arduino Mega 2560", "1", "Reads 8 flame, 8 smoke and 8 temperature sensors; USB serial to the PC"],
                     ["KY-026 flame sensor module", "8", "Infrared flame detection (digital output D0)"],
                     ["MQ-2 gas / smoke sensor module", "8", "Smoke, LPG and CO sensitivity; analog output"],
                     ["LM35 temperature sensor", "8", "Linear 10 mV/°C output"],
                     ["Active buzzer + 220 Ω resistor", "1", "Local audible alarm independent of the PC"],
                     ["Optional ESP32 board + relay + siren", "1", "Remote siren node switched by an HTTP request"],
                     ["USB cable, 5 V supply, jumper wires, breadboard", "—", "Power and wiring"]], [6.4, 1.4, 8.2]),
              H2("5.2 Software"),
              table([["Software", "Use"],
                     ["Python 3.10+", "Main language"], ["Streamlit", "Interactive dashboard and auto-refreshing fragments"],
                     ["Plotly", "Building map and live charts"], ["NetworkX", "Building graph"], ["pandas", "Tables and CSV export"],
                     ["pyserial", "Arduino serial communication"], ["SQLite (standard library)", "Persistent event/reading storage"],
                     ["urllib / smtplib (standard library)", "Telegram, SMS, webhook, e-mail delivery without extra packages"],
                     ["Arduino IDE", "Firmware upload"]], [6, 10]),
              PageBreak()]

    # ---------------- Ch6
    story += [H1("CHAPTER 6: ADVANTAGES, DISADVANTAGES AND APPLICATIONS"), H2("6.1 Advantages"),
              *bullets(["Far fewer false alarms than a flame-only system, without delaying a real detection.",
                        "Early WARNING before a fire is confirmed gives people time to check the area.",
                        "Routes are checked against the predicted fire, not only against the present fire.",
                        "Works with no hardware (simulator) and with the old Uno sketch.",
                        "Low cost: hobby-grade sensors and open-source software.",
                        "Every decision is logged; thresholds can be tuned in one file."]),
              H2("6.2 Disadvantages and limitations"),
              *bullets(["Hobby-grade sensors drift; MQ-2 needs burn-in and calibration; the system is not certified.",
                        "The spread model is simplified; the building is a single floor; walking times use room-centre distances.",
                        "Needs a PC running the dashboard (a Raspberry Pi would remove this limit).",
                        "Alert channels need internet access and, for SMS, a paid service.",
                        "Evaluated by simulation and automated tests so far; field tests with real fires are not part of this work."]),
              H2("6.3 Applications"),
              *bullets(["Hostels, laboratories, offices and small commercial buildings.", "Warehouses and server rooms (smoke + heat early warning).",
                        "Teaching platform for sensor fusion, graph algorithms and IoT alerting."]),
              PageBreak()]

    # ---------------- Ch7
    story += [H1("CHAPTER 7: RESULTS AND PROJECT IMAGES"),
              P("All results below were produced by the simulator driving the real fusion, spread and routing code. They demonstrate the logic; they are "
                "not measurements from real fires."),
              H2("7.1 Detection timeline"),
              P(f"Figure 7.1 shows a fire triggered in Room 103. The fire intensity grows over 30 s. The early WARNING appears after <b>{warn_t} s</b> "
                f"(temperature and smoke rising, rate-of-rise bonus active) and the confirmed FIRE after <b>{fire_t} s</b>, when the flame sensor sees the fire "
                "and the score crosses 0.55."),
              img(FIG / "timeline.png", 14, "Figure 7.1: NORMAL → WARNING → FIRE escalation of a simulated growing fire"),
              H2("7.2 False-alarm rejection"),
              img(FIG / "false_alarms.png", 14, "Figure 7.2: 120 s of cooking smoke, sun glare and a real fire (flame-only v1 detector vs fusion)"),
              table([["Case (120 s)", "v1 flame-only alarm samples", "Fusion WARNING samples", "Fusion FIRE samples"]] +
                    [[k, str(v[0]), str(v[1]), str(v[2])] for k, v in fa.items()], [4.8, 4, 3.8, 3.4]),
              Spacer(1, 6),
              P("A flame-only detector raises an alarm on every glare flicker. Fusion marks it at most as WARNING and never as FIRE, while the real fire is still detected. "
                "Cooking smoke alone is a WARNING, never a FIRE. An idle building produced no event at all in a 10-minute simulation."),
              H2("7.3 Routing results")]
    rows = [["Scenario", "Fire rooms", "Time-aware route", "Time", "Notes"]]
    for sc in SCENARIOS:
        det, fires, bfs, td = run_scenario(sc)
        if not fires:
            rows.append([sc.title, "—", "—", "—", "no evacuation required" + (" (early warning)" if det.active_warnings() else "")])
            continue
        r = td.routes[0]
        rows.append([sc.title, ", ".join(NAMES[f] for f in fires), format_route(B, r.path) if r.found else "NO ROUTE FOUND",
                     f"{r.time_s:.0f} s" if r.found else "—",
                     "RISKY" if r.risky else ("blocked: " + ", ".join(B.name(b) for b in sc.blocked_nodes) if sc.blocked_nodes else "")])
    story += [table(rows, [3.4, 2.3, 5.4, 1.1, 4.2]), Spacer(1, 6),
              img(FIG / "routes.png", 13.5, "Figure 7.3: Walking time of the BFS route and the time-aware route (scenarios with a route)"),
              P("The time-aware planner is never slower than the fewest-doors route and, unlike BFS, checks every step against the predicted fire arrival."),
              PageBreak(), H2("7.4 Dashboard screenshots")]
    for f, cap in [("02_single_fire.png", "Figure 7.4: Fire in Room 103 – route, walking time and predicted spread (Corridor 2 at risk in ~30 s)"),
                   ("05_growing_warning.png", "Figure 7.5: Early WARNING while a fire is still growing (Room 101)"),
                   ("06_growing_fire.png", "Figure 7.6: The same fire after confirmation"),
                   ("03_blocked_exit.png", "Figure 7.7: Blocked exit – route switches to EXIT 2"),
                   ("04_cooking_warning.png", "Figure 7.8: Cooking smoke – early warning only, no fire declared"),
                   ("07_analytics.png", "Figure 7.9: Sensor analytics tab with thresholds"),
                   ("08_history.png", "Figure 7.10: Stored event history with CSV export")]:
        story.append(img(cropped(f), 11.3, cap))
    story += [PageBreak(), H2("7.5 Automated testing"),
              P("Running <font name='Mono'>python -m unittest discover tests -v</font> executes <b>53 tests</b>, all passing. They cover: fusion (calm room, flame persistence, "
                "flicker rejection, heat + flame, smoke-only warning, hard limit, rate-of-rise, hysteresis, fault filter, legacy verdicts, offline and fail-safe); the simulator "
                "(escalation order, 10 minutes without false alarms, false-alarm generators); spread and routing (arrival times, route fastest and ahead of fire, rejection when "
                "the fire is first, risky fallback, BFS equivalence with NetworkX for every start and every single block); the protocol and serial reader; every alert channel "
                "with mocked network, including failure isolation; the AlertManager rules; and the SQLite store."),
              PageBreak()]

    # ---------------- Ch8
    story += [H1("CHAPTER 8: CONCLUSION AND FUTURE SCOPE"),
              P("The advanced system turns a flame-only prototype into a more complete fire-safety demonstrator. Fusing three kinds of evidence, with debounce, hysteresis "
                "and fault handling, produced no false FIRE in the simulated false-alarm cases while still detecting a growing fire; predicting the spread lets the route planner "
                "choose paths that stay ahead of the fire and warn when none can; and remote alerts plus a persistent log close the loop between detection and "
                "action. The design stays modular: the building is a JSON file, every threshold is in one configuration file, and simulation and hardware share one interface."),
              H2("Future scope"),
              *bullets(["Hardware validation with real sensors, calibration of MQ-2 and threshold tuning from recorded data.",
                        "Multiple floors, stairs and lifts (blocked in fire) in the building graph.",
                        "Occupancy-aware routing to avoid crowding a single exit.",
                        "Wireless ESP32 sensor nodes over MQTT; a Raspberry Pi hosting the dashboard.",
                        "A camera and a small CNN flame/smoke classifier as a fourth fusion input.",
                        "Automatic actuation: sprinkler valve, door closing, ventilation shutdown.",
                        "Learning the fusion weights from labelled data (logistic regression) instead of fixing them by hand."]),
              Spacer(1, .5 * cm), H1("BIBLIOGRAPHY"),
              *[P(t) for t in [
                  "[1] E. W. Dijkstra, “A note on two problems in connexion with graphs,” <i>Numerische Mathematik</i>, vol. 1, pp. 269–271, 1959.",
                  "[2] T. H. Cormen, C. E. Leiserson, R. L. Rivest and C. Stein, <i>Introduction to Algorithms</i>, MIT Press (Breadth-First Search and Dijkstra's algorithm).",
                  "[3] National Fire Protection Association, <i>NFPA 72: National Fire Alarm and Signaling Code</i> (heat detectors, rate-of-rise operation, multi-criteria detection).",
                  "[4] Texas Instruments, <i>LM35 Precision Centigrade Temperature Sensors</i>, datasheet.",
                  "[5] Hanwei Electronics, <i>MQ-2 Semiconductor Sensor for Combustible Gas</i>, datasheet.",
                  "[6] Arduino, <i>Arduino Mega 2560 Rev3</i>, product documentation, arduino.cc.",
                  "[7] A. Hagberg, D. Schult and P. Swart, “Exploring network structure, dynamics, and function using NetworkX,” <i>Proc. 7th Python in Science Conf. (SciPy)</i>, 2008.",
                  "[8] Streamlit and Plotly documentation, docs.streamlit.io and plotly.com/python.",
                  "[9] N. Sharma, <i>Smart-Fire-System</i> (version 1), github.com/Nehasharma76/Smart-Fire-System."]],
              PageBreak(), H1("APPENDIX A: KEY CONFIGURATION VALUES"),
              table([["Parameter", "Value", "Meaning"],
                     ["W_FLAME / W_SMOKE / W_TEMP", "0.40 / 0.30 / 0.30", "Fusion weights"],
                     ["SMOKE_WARN_ADC / SMOKE_FIRE_ADC", "300 / 600", "Smoke range mapped to 0…1"],
                     ["TEMP_WARN_C / TEMP_FIRE_C / TEMP_HARD_C", "40 / 65 / 80 °C", "Heat range; hard FIRE limit"],
                     ["RATE_THRESHOLD_C_PER_MIN / RATE_BONUS", "8.3 / 0.15", "Rate-of-rise rule"],
                     ["WARN_SCORE / FIRE_SCORE", "0.20 / 0.55", "Level thresholds"],
                     ["FLAME_CONFIRM_SAMPLES / CLEAR_CONFIRM_SAMPLES", "3 / 3", "Debounce and hysteresis"],
                     ["SENSOR_TIMEOUT_S", "5 s", "Silent sensor becomes OFFLINE"],
                     ["SPREAD_SECONDS", "corridor 30 s, room 60 s", "Fire-spread model"],
                     ["WALK_SPEED_MPS / SAFETY_MARGIN_S", "1.2 m/s / 5 s", "Routing"],
                     ["ALERT_COOLDOWN_S / ALERT_REPEAT_S", "15 s / 120 s", "Alert manager"]], [6.6, 4, 5.4]),
              H1("APPENDIX B: PROJECT FILE STRUCTURE"),
              code("Smart-Fire-System/\n├── smart_fire_system/\n│   ├── app.py, config.py, requirements.txt, README.md\n│   ├── data/building.json\n"
                   "│   ├── modules/  building, fire_detection, fire_spread, route_planner, simulator,\n│   │             serial_reader, alerts, notifier, storage, analytics, map_view, ui_components\n"
                   "│   └── tests/    test_scenarios.py, test_advanced.py\n├── firmware/ fire_node_mega/, fire_node_uno_legacy/\n└── docs/     generate_report.py, figures/, screenshots/, report PDF")]

    out = ROOT / "Smart_Fire_System_Advanced_Report.pdf"
    Doc(out).multiBuild(story)
    print("wrote", out)


if __name__ == "__main__":
    build()
