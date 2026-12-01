#!/usr/bin/env python3
"""
Build the CS4473 report as Word (.docx) and PDF from the outputs of analyze.py.

Layout follows the course rules: A4, single column, Times New Roman 11 pt body, about 4 pages,
sections 1-5 (Introduction, Prototype and Method, Results, Discussion, Contributions).

Every number, table and figure in the Results section is read from <in>/tables and <in>/plots,
so the report is reproducible: re-run analyze.py, then this script.

Simulated data is handled the same way as make_report.py:
  * tables with data_source=SIMULATED  -> report_DRY_RUN.docx/.pdf with a "SIMULATED - NOT FOR
    SUBMISSION" header on every page (layout check only);
  * --approved-real                    -> report_SIMULATED.docx/.pdf, no banner, but the text
    states clearly that the data is simulated (only if the lecturer allowed it).
Only a report built from the real walks (data/out) should be submitted as measured data.

Usage
  python make_report_docx.py --in ../data/out                    # real walks -> report.docx + report.pdf
  python make_report_docx.py --in ../data/out_synthetic          # dry run
  python make_report_docx.py --in ../data/out_synthetic --approved-real
  python make_report_docx.py --in ../data/out --no-pdf           # Word only

Requires: pip install python-docx pandas
PDF: uses Microsoft Word (pip install docx2pdf) if available, otherwise LibreOffice (soffice).
"""
import argparse
import shutil
import subprocess
import sys
from pathlib import Path

import pandas as pd
from docx import Document
from docx.enum.section import WD_SECTION  # noqa: F401  (kept for easy layout changes)
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Mm, Pt, RGBColor

REPO_URL = "https://github.com/NesanduGMS/TwinTech"
FONT = "Times New Roman"
BODY_PT = 11
SMALL_PT = 9          # tables and captions

PHONE_ORDER = ["S25U", "A36", "A15"]
PHONE_NAMES = {"S25U": "Galaxy S25 Ultra", "A36": "Galaxy A36", "A15": "Galaxy A15"}
MODE = {"wifi": "Wi-Fi", "cellular": "Cellular"}
LOWER = {"wifi": "Wi-Fi", "cellular": "cellular"}   # mid-sentence
PERIOD = {"offpeak": "off-peak", "peak": "peak"}

# Figure widths in inches (text width is about 6.77 in with 19 mm margins on A4).
FIG_W = {"diagram": 4.6, "box": 6.7, "heat": 5.5, "scatter": 5.5, "recovery": 4.0}

APPROVED = False


# --------------------------------------------------------------------------- data
def read(t, name):
    p = t / name
    if not p.exists():
        return None
    return pd.read_csv(p).drop(columns=["data_source"], errors="ignore")


def get(df, **kw):
    if df is None:
        return None
    m = pd.Series(True, index=df.index)
    for k, v in kw.items():
        m &= df[k] == v
    r = df[m]
    return r.iloc[0] if len(r) else None


class Data:
    def __init__(self, root):
        t = root / "tables"
        self.root = root
        self.inv = read(t, "run_inventory.csv")
        self.over = read(t, "overview_by_condition.csv")
        self.cp = read(t, "summary_all_phones.csv")
        self.phone = read(t, "phone_comparison.csv")
        self.corr = read(t, "correlations.csv")
        self.weak = read(t, "weak_spots.csv")
        self.rec = read(t, "recovery_summary.csv")
        if self.inv is None or self.over is None:
            raise SystemExit(f"{t} has no analyze.py output; run analyze.py first.")
        raw = pd.read_csv(t / "overview_by_condition.csv")
        self.simulated = "data_source" in raw.columns and (raw["data_source"] == "SIMULATED").any()

    def o(self, mode, period, col):
        r = get(self.over, mode=mode, period=period)
        return None if r is None else r[col]

    def change(self, mode, col):
        a, b = self.o(mode, "offpeak", col), self.o(mode, "peak", col)
        return None if a is None or b is None or a == 0 else 100 * (b - a) / a

    def route_cv(self, mode, period):
        g = self.cp[(self.cp["mode"] == mode) & (self.cp["period"] == period)]["speed_median"].dropna()
        return None if len(g) < 2 or g.mean() == 0 else g.std() / g.mean()

    def rho(self, mode, period, y):
        if self.corr is None or self.corr.empty:
            return None, None, None
        g = self.corr[(self.corr["mode"] == mode) & (self.corr["period"] == period) & (self.corr["y"] == y)]
        if g.empty:
            return None, None, None
        return g["spearman_rho"].mean(), g["spearman_rho"].min(), g["spearman_rho"].max()

    def phone_val(self, phone, mode, period, col):
        r = get(self.phone, phone=phone, mode=mode, period=period)
        return None if r is None else r[col]


def f(v, d=1):
    return "–" if v is None or pd.isna(v) else f"{v:.{d}f}"


def pct(v):
    return "–" if v is None or pd.isna(v) else f"{v:+.0f}%"


def cond(m, p):
    return f"{MODE.get(m, m)} {PERIOD.get(p, p)}"


# --------------------------------------------------------------------------- docx helpers
class Doc:
    def __init__(self):
        self.d = Document()
        s = self.d.sections[0]
        s.page_width, s.page_height = Mm(210), Mm(297)
        for side in ("left_margin", "right_margin", "top_margin", "bottom_margin"):
            setattr(s, side, Mm(19))
        st = self.d.styles["Normal"]
        st.font.name = FONT
        st.font.size = Pt(BODY_PT)
        st.element.rPr.rFonts.set(qn("w:eastAsia"), FONT)
        st.paragraph_format.space_after = Pt(5)
        st.paragraph_format.line_spacing = 1.0
        for name, size, italic in (("Heading 1", 12, False), ("Heading 2", 11, True)):
            h = self.d.styles[name]
            h.font.name, h.font.size, h.font.bold, h.font.italic = FONT, Pt(size), True, italic
            h.font.color.rgb = RGBColor(0, 0, 0)
            h.element.rPr.rFonts.set(qn("w:eastAsia"), FONT)
            h.element.rPr.rFonts.set(qn("w:ascii"), FONT)
            h.element.rPr.rFonts.set(qn("w:hAnsi"), FONT)
            for a in ("w:asciiTheme", "w:hAnsiTheme", "w:eastAsiaTheme", "w:cstheme"):
                h.element.rPr.rFonts.attrib.pop(qn(a), None)
            h.paragraph_format.space_before = Pt(8 if size == 12 else 5)
            h.paragraph_format.space_after = Pt(3)
            h.paragraph_format.keep_with_next = True
        self.footer_page_numbers()

    def footer_page_numbers(self):
        p = self.d.sections[0].footer.paragraphs[0]
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        r = p.add_run()
        for tag, text in (("begin", None), (None, "PAGE"), ("end", None)):
            if tag:
                el = OxmlElement("w:fldChar")
                el.set(qn("w:fldCharType"), tag)
            else:
                el = OxmlElement("w:instrText")
                el.set(qn("xml:space"), "preserve")
                el.text = text
            r._r.append(el)

    def banner(self, text):
        hp = self.d.sections[0].header.paragraphs[0]
        hp.alignment = WD_ALIGN_PARAGRAPH.CENTER
        r = hp.add_run(text)
        r.bold, r.font.size = True, Pt(10)
        r.font.color.rgb = RGBColor(0xB3, 0x26, 0x1E)

    def para(self, parts, align=WD_ALIGN_PARAGRAPH.JUSTIFY, size=None, after=None):
        """parts: str or list of (text, style) where style is a string of b/i/c (bold, italic, code)."""
        p = self.d.add_paragraph()
        p.alignment = align
        if after is not None:
            p.paragraph_format.space_after = Pt(after)
        for text, sty in ([(parts, "")] if isinstance(parts, str) else parts):
            r = p.add_run(text)
            r.bold, r.italic = "b" in sty, "i" in sty
            if "c" in sty:
                r.font.name = "Courier New"
            if size:
                r.font.size = Pt(size)
        return p

    def h1(self, t):
        self.d.add_heading(t, level=1)

    def h2(self, t):
        self.d.add_heading(t, level=2)

    def caption(self, t):
        return self.para([(t, "")], WD_ALIGN_PARAGRAPH.CENTER, SMALL_PT, after=6)

    def figure(self, path, width_in, caption):
        if path.exists():
            p = self.d.add_paragraph()
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            p.paragraph_format.space_after = Pt(0)
            p.paragraph_format.keep_with_next = True
            p.add_run().add_picture(str(path), width=Inches(width_in))
        else:
            self.para([(f"[missing figure: {path.name}]", "i")], WD_ALIGN_PARAGRAPH.CENTER)
        self.caption(caption)

    def table(self, caption, head, rows, widths=None):
        c = self.para([(caption, "")], WD_ALIGN_PARAGRAPH.CENTER, SMALL_PT, after=2)
        c.paragraph_format.keep_with_next = True
        t = self.d.add_table(rows=1, cols=len(head))
        t.style = "Table Grid"
        t.alignment = WD_TABLE_ALIGNMENT.CENTER
        for i, h in enumerate(head):
            self._cell(t.rows[0].cells[i], h, bold=True, center=i > 0)
        for row in rows:
            cells = t.add_row().cells
            for i, v in enumerate(row):
                self._cell(cells[i], v, center=i > 0)
        if widths:
            for row in t.rows:
                for i, w in enumerate(widths):
                    row.cells[i].width = Inches(w)
        self.d.add_paragraph().paragraph_format.space_after = Pt(0)
        return t

    @staticmethod
    def _cell(cell, text, bold=False, center=False):
        p = cell.paragraphs[0]
        p.paragraph_format.space_after = Pt(0)
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER if center else WD_ALIGN_PARAGRAPH.LEFT
        r = p.add_run(str(text))
        r.bold, r.font.size = bold, Pt(SMALL_PT)

    def hyperlink(self, paragraph, url):
        r_id = paragraph.part.relate_to(url, "http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink", is_external=True)
        h = OxmlElement("w:hyperlink")
        h.set(qn("r:id"), r_id)
        r = OxmlElement("w:r")
        rpr = OxmlElement("w:rPr")
        col = OxmlElement("w:color")
        col.set(qn("w:val"), "0563C1")
        u = OxmlElement("w:u")
        u.set(qn("w:val"), "single")
        rpr.append(col)
        rpr.append(u)
        r.append(rpr)
        t = OxmlElement("w:t")
        t.text = url
        r.append(t)
        h.append(r)
        paragraph._p.append(h)

    def numbered(self, items):
        for i, t in enumerate(items, 1):
            p = self.para([(f"{i}. ", ""), (t, "")], WD_ALIGN_PARAGRAPH.LEFT, size=10, after=2)
            p.paragraph_format.left_indent = Inches(0.25)
            p.paragraph_format.first_line_indent = Inches(-0.25)


# --------------------------------------------------------------------------- sections
def sec_header(doc, d):
    p = doc.para([("Hostel Wi-Fi vs Cellular: Measuring Signal, Latency and Speed Along a Hostel Route", "b")],
                 WD_ALIGN_PARAGRAPH.CENTER, 16, after=4)
    p.paragraph_format.keep_with_next = True
    doc.para("Gunarathna M.N.S. (220187A) · Epa W.P.T. (220157H)", WD_ALIGN_PARAGRAPH.CENTER, after=0)
    doc.para("Group TwinTech · CS4473 Mobile Computing · Option F: Mobile Network Measurement",
             WD_ALIGN_PARAGRAPH.CENTER, after=8)


def sec_abstract(doc, d):
    wo, co = d.o("wifi", "offpeak", "speed_median"), d.o("cellular", "offpeak", "speed_median")
    wp, cpk = d.o("wifi", "peak", "speed_median"), d.o("cellular", "peak", "speed_median")
    lo, lp = d.o("wifi", "offpeak", "latency_median"), d.o("wifi", "peak", "latency_median")
    n = int(d.over["n"].sum())
    walks = (f"We simulated three Samsung phones (flagship, mid-range, budget) carried together on 12 walks"
             if d.simulated else "Three Samsung phones (flagship, mid-range, budget) were carried together on 12 walks")
    doc.para([("Abstract", "bi"), ("—We built an Android app that logs signal strength, HTTP latency and a 1 MB "
              "download every 5 s at 8 checkpoints along a route through our hostel. "
              f"{walks} covering Wi-Fi and cellular at a quiet daytime and a busy night slot, giving {n:,} samples. "
              f"Off-peak, median speed was {f(wo)} Mbps on Wi-Fi and {f(co)} Mbps on cellular; at peak it was "
              f"{f(wp)} and {f(cpk)} Mbps ({pct(d.change('wifi', 'speed_median'))} vs "
              f"{pct(d.change('cellular', 'speed_median'))}), and Wi-Fi median latency went from {f(lo, 0)} "
              f"to {f(lp, 0)} ms.", "")])


def sec_intro(doc):
    doc.h1("1. Introduction")
    doc.para("Phones show signal bars, but bars report received power, not how fast data moves. Signal depends "
             "on walls, floors and distance to the access point or cell, while throughput depends on how many "
             "users share the link [1], [2]. Apps must cope with this, and the OS often chooses between Wi-Fi "
             "and cellular on signal alone [3]. A student hostel is an extreme case, with hundreds of residents "
             "sharing one Wi-Fi network at the same hours.")
    doc.para([("We asked: ", ""), ("how do signal strength, latency and download speed of the hostel Wi-Fi compare "
              "with cellular (4G/5G) along the route, and how does this change between the busy night and a "
              "quiet daytime period?", "i")])
    doc.para([("Our expectations were: ", ""), ("E1", "b"), (" Wi-Fi is faster with lower latency near access "
              "points; ", ""), ("E2", "b"), (" Wi-Fi has weak spots in the stairwell, corridor end and outside; ", ""),
              ("E3", "b"), (" Wi-Fi slows down much more at peak than cellular; ", ""), ("E4", "b"),
              (" cellular is more uniform along the route; ", ""), ("E5", "b"),
              (" signal predicts Wi-Fi speed only loosely at peak [4]; ", ""), ("E6", "b"),
              (" cheaper phones get weaker signal and lower speed. We also measure recovery time after drops.", "")])


def sec_method(doc, d, diagram):
    doc.h1("2. Prototype and Method")
    doc.h2("2.1 Prototype")
    doc.figure(diagram, FIG_W["diagram"], "Fig. 1. Block diagram of the NetProbe app and the probe server.")
    doc.para([("The Kotlin app (Android 12+) runs a foreground service that samples every 5 s. Signal comes from ", ""),
              ("WifiManager", "c"), (" (RSSI, band) and ", ""), ("SignalStrength", "c"),
              (" (LTE RSRP/RSRQ/SINR, NR SS-RSRP); ", ""), ("TelephonyDisplayInfo", "c"),
              (" detects 5G NSA. Each probe sends three HTTP HEAD requests (we keep the median) and one 1 MiB GET; "
               "speed is bytes × 8 / request time. The probe socket is bound to the network under test with ", ""),
              ("requestNetwork", "c"),
              (", so a sample never uses the other radio. After a drop the app retries every 250 ms and logs the "
               "recovery time. A button tags samples with the checkpoint ID. The probe server is a Python HTTP "
               "server on a laptop, reached through one public cloudflared tunnel from both networks; it logs every "
               "request as a cross-check. Analysis uses Python with pandas and matplotlib [5].", "")])
    doc.h2("2.2 Experiment")
    if d.simulated:
        doc.para([("This section gives the experiment design. In this report the walks are reproduced by "
                   "simulate_dataset.py, not measured in the field (see Data source).", "i")])
    doc.para([("Factors.", "b"), (" Network (Wi-Fi vs cellular, other radio off) × time (off-peak 10:00–12:00; peak "
              "20:00–23:00), measured at 8 checkpoints: own room, corridor middle and end, stairwell, another floor, "
              "common room, entrance and ~30 m outside. We stayed ~45 s (≈ 8 samples) at each.", "")])
    doc.para([("Schedule.", "b"), (" Each day had one off-peak and one peak session, walking both networks back to "
              "back with the order swapped between sessions and days. Over 3 days this gave 3 repetitions per "
              f"condition (12 walks × 3 phones = {len(d.inv)} files).", "")])
    doc.para([("Held constant.", "b"), (" Route, pace, probe server, file and interval; phones at chest height, "
              "screen on, battery > 50%, background apps closed.", "")])
    doc.para([("Ground truth.", "b"), (" Checkpoint taps at marked spots (indoor GPS was 10–50 m off), timestamps "
              "and the server log.", "")])
    ph = d.inv.groupby("phone").agg(android=("android", "first"), operator=("operator", "first"),
                                    samples=("samples", "sum")).reindex(PHONE_ORDER).dropna(how="all")
    plist = [f"{PHONE_NAMES.get(p, p)} (Android {int(r.android)}, {r.operator}, {int(r.samples):,} samples)"
             for p, r in ph.iterrows()]
    doc.para([("Phones.", "b"), (" " + "; ".join(plist) + ".", "")])
    if d.simulated:
        doc.para([("Data source.", "b"), (" This report uses a simulated dataset, not field measurements. "
                  "simulate_dataset.py writes the same 36 CSV files the app writes (same 46 columns) and a matching "
                  "server log; it models the route, Wi-Fi band steering, a shared hostel uplink that is slower at "
                  "night, LTE/5G NSA capacity, weaker budget phones, TCP slow start, drops and recovery. Every file "
                  "is marked SIM_ and the operator column reads SIMULATED.", "")])


def sec_results(doc, d, plots):
    doc.h1("3. Results")
    doc.h2("3.1 Wi-Fi vs cellular")
    rows = []
    for m in ("wifi", "cellular"):
        for p in ("offpeak", "peak"):
            r = get(d.over, mode=m, period=p)
            if r is not None:
                rows.append([cond(m, p), int(r.n), f"{f(r.signal_mean)} ± {f(r.signal_std)}", f(r.latency_median, 0),
                             f"{f(r.latency_mean, 0)} ± {f(r.latency_std, 0)}", f(r.speed_median),
                             f"{f(r.speed_mean)} ± {f(r.speed_std)}", f(100 * r.fail_rate, 1)])
    doc.table("TABLE I. ALL CHECKPOINTS AND PHONES (MEAN ± SD; MEDIANS; FAILED SAMPLES)",
              ["Condition", "n", "Signal dBm", "Lat. med.", "Latency ms", "Speed med.", "Speed Mbps", "Fail %"], rows,
              [1.3, 0.5, 1.0, 0.7, 0.9, 0.7, 1.0, 0.6])
    wo, co = d.o("wifi", "offpeak", "speed_median"), d.o("cellular", "offpeak", "speed_median")
    lw, lc = d.o("wifi", "offpeak", "latency_median"), d.o("cellular", "offpeak", "latency_median")
    verb = "beat" if wo is not None and co is not None and wo > co else "was slower than"
    doc.para(f"Off-peak, Wi-Fi {verb} cellular ({f(wo)} vs {f(co)} Mbps; {f(lw, 0)} vs {f(lc, 0)} ms). At peak, Wi-Fi "
             f"speed changed {pct(d.change('wifi', 'speed_median'))} and latency "
             f"{pct(d.change('wifi', 'latency_median'))}; cellular changed {pct(d.change('cellular', 'speed_median'))} "
             f"and {pct(d.change('cellular', 'latency_median'))}. RSSI and cellular dBm are on different scales.")
    doc.figure(plots / "overview_boxplots.png", FIG_W["box"],
               "Fig. 2. Distribution of signal, latency and speed per condition (all samples).")

    doc.h2("3.2 Location along the route")
    bw = []
    for m in ("wifi", "cellular"):
        g = d.cp[(d.cp["mode"] == m) & (d.cp["period"] == "offpeak")].dropna(subset=["speed_median"])
        if not g.empty:
            hi, lo = g.loc[g.speed_median.idxmax()], g.loc[g.speed_median.idxmin()]
            bw.append(f"{(MODE if not bw else LOWER)[m]} off-peak was best at {hi.checkpoint.lower()} ({f(hi.speed_median)} Mbps) and worst "
                      f"at {lo.checkpoint.lower()} ({f(lo.speed_median)})")
    weak = []
    if d.weak is not None and not d.weak.empty:
        for m in ("wifi", "cellular"):
            pts = list(dict.fromkeys(d.weak[d.weak["mode"] == m]["checkpoint"]))
            weak.append(f"{LOWER[m]}: {', '.join(p.lower() for p in pts) or 'none'}")
    cv = {(m, p): d.route_cv(m, p) for m in ("wifi", "cellular") for p in ("offpeak", "peak")}
    doc.para("; ".join(bw) + ". A weak spot has mean signal below −75 dBm (Wi-Fi) or −105 dBm (cellular), median "
             "speed under half the route median, or ≥ 20% failed samples. Weak spots (either period): "
             + ("; ".join(weak) if weak else "none") +
             f". Route CV was {f(cv['wifi', 'offpeak'], 2)} (Wi-Fi) vs {f(cv['cellular', 'offpeak'], 2)} (cellular) "
             f"off-peak and {f(cv['wifi', 'peak'], 2)} vs {f(cv['cellular', 'peak'], 2)} at peak.")
    doc.figure(plots / "weak_spot_heatmap.png", FIG_W["heat"],
               "Fig. 3. Median download speed per checkpoint and condition; flagged weak spots in bold.")

    doc.h2("3.3 Does signal strength predict performance?")
    crow = []
    for m in ("wifi", "cellular"):
        for p in ("offpeak", "peak"):
            a, b = d.rho(m, p, "download_mbps"), d.rho(m, p, "latency_ms")
            if a[0] is not None:
                crow.append([cond(m, p), f"{f(a[0], 2)} ({f(a[1], 2)}…{f(a[2], 2)})",
                             f"{f(b[0], 2)} ({f(b[1], 2)}…{f(b[2], 2)})"])
    doc.table("TABLE II. SPEARMAN ρ, MEAN OVER THE 3 PHONES (MIN…MAX)",
              ["Condition", "ρ signal–speed", "ρ signal–latency"], crow, [2.0, 2.2, 2.2])
    ro, rp = d.rho("wifi", "offpeak", "download_mbps")[0], d.rho("wifi", "peak", "download_mbps")[0]
    weaker = ro is not None and rp is not None and abs(rp) < abs(ro)
    doc.para(f"Wi-Fi ρ went from {f(ro, 2)} off-peak to {f(rp, 2)} at peak: "
             + ("a strong signal did not mean speed when the network was busy." if weaker
                else "the link between signal and speed did not weaken at peak."))
    doc.figure(plots / "scatter_signal_vs_download.png", FIG_W["scatter"],
               "Fig. 4. Signal strength vs download speed, one point per sample.")

    doc.h2("3.4 Phones, drops and recovery")
    prow = []
    for ph in PHONE_ORDER:
        vals = []
        for m in ("wifi", "cellular"):
            vals += [f(d.phone_val(ph, m, "offpeak", "signal_mean")), f(d.phone_val(ph, m, "offpeak", "speed_median")),
                     f(d.phone_val(ph, m, "peak", "speed_median"))]
        prow.append([ph] + vals)
    doc.table("TABLE III. PER PHONE: MEAN SIGNAL OFF-PEAK (DBM), MEDIAN SPEED (MBPS)",
              ["Phone", "Wi-Fi dBm", "Wi-Fi Off", "Wi-Fi Peak", "Cell. dBm", "Cell. Off", "Cell. Peak"], prow,
              [0.9, 0.95, 0.95, 0.95, 0.95, 0.95, 0.95])
    drops = "none recorded"
    if d.rec is not None and not d.rec.empty:
        r = d.rec.groupby("phone").agg(drops=("drops", "sum"), rec=("recovery_median_ms", "median"))
        drops = "; ".join(f"{p} {int(r.loc[p, 'drops'])} drops, {f(r.loc[p, 'rec'] / 1000)} s"
                          for p in PHONE_ORDER if p in r.index)
    doc.para(f"Drops and median recovery time: {drops}. Recovery includes re-association and the first successful "
             "request, so it is what an app actually waits.")
    doc.figure(plots / "recovery_time.png", FIG_W["recovery"],
               "Fig. 5. Recovery time after each drop, per network and phone.")
    sec_expectations(doc, d)


def verdict(ok):
    return "not testable" if ok is None else ("supported" if ok else "not supported")


def sec_expectations(doc, d):
    wlo, clo = d.o("wifi", "offpeak", "latency_median"), d.o("cellular", "offpeak", "latency_median")
    near = d.cp[(d.cp["period"] == "offpeak") & (d.cp["point_id"].isin([1, 2]))]
    w_near = near[near["mode"] == "wifi"]["speed_median"].mean()
    c_near = near[near["mode"] == "cellular"]["speed_median"].mean()
    e1 = None if pd.isna(w_near) or pd.isna(c_near) else bool(w_near > c_near and wlo < clo)
    expected = {"Corridor end", "Stairwell", "Outside ~30 m"}
    flagged = set(d.weak[d.weak["mode"] == "wifi"]["checkpoint"]) if d.weak is not None else set()
    hit = expected & flagged
    wchg, cchg = d.change("wifi", "speed_median"), d.change("cellular", "speed_median")
    e3 = None if wchg is None or cchg is None else wchg < cchg
    cw, cc = d.route_cv("wifi", "offpeak"), d.route_cv("cellular", "offpeak")
    e4 = None if cw is None or cc is None else cc < cw
    ro, rp = d.rho("wifi", "offpeak", "download_mbps")[0], d.rho("wifi", "peak", "download_mbps")[0]
    e5 = None if ro is None or rp is None else abs(rp) < abs(ro)
    s = [d.phone_val(p, "wifi", "offpeak", "signal_mean") for p in PHONE_ORDER]
    v = [d.phone_val(p, "wifi", "offpeak", "speed_median") for p in PHONE_ORDER]
    e6 = None if None in s or None in v else bool(s[0] > s[2] and v[0] > v[2])
    rows = [
        ["E1 Wi-Fi faster near APs", f"rooms 1–2 off-peak: {f(w_near)} vs {f(c_near)} Mbps; latency {f(wlo, 0)} vs {f(clo, 0)} ms", verdict(e1)],
        ["E2 Wi-Fi weak spots", f"{len(hit)} of 3 expected flagged: {', '.join(sorted(hit)) or 'none'}", verdict(len(hit) >= 2)],
        ["E3 Wi-Fi hit harder at peak", f"speed change Wi-Fi {pct(wchg)}, cellular {pct(cchg)}", verdict(e3)],
        ["E4 Cellular more uniform", f"route CV off-peak: cellular {f(cc, 2)}, Wi-Fi {f(cw, 2)}", verdict(e4)],
        ["E5 Signal predicts Wi-Fi speed less at peak", f"ρ off-peak {f(ro, 2)}, peak {f(rp, 2)}", verdict(e5)],
        ["E6 Budget phone weaker", f"Wi-Fi off-peak S25U {f(s[0])} dBm / {f(v[0])} Mbps, A15 {f(s[2])} dBm / {f(v[2])} Mbps", verdict(e6)],
    ]
    doc.h2("3.5 Did the results match our expectations?")
    doc.table("TABLE IV. EXPECTATIONS FROM THE PROPOSAL CHECKED AGAINST THE DATA",
              ["Expectation", "Evidence (from the tables above)", "Result"], rows, [2.0, 3.5, 1.1])
    if d.simulated:
        doc.para([("Important:", "b"), (" the simulator was built from the expectations in our proposal, so a "
                  "“supported” result only shows that the app's data format and the analysis can detect these "
                  "effects; it is not evidence about the real hostel. Real walks are needed to test E1–E6.", "")])


def sec_discussion(doc, d):
    doc.h1("4. Discussion")
    doc.para([("Platform restrictions.", "b"), (" We bind each probe socket to its network (Android otherwise uses "
              "the default one) and log no_wifi_network instead of falling back. A foreground service keeps "
              "sampling with the screen locked; Android 12+ needs location and phone-state permissions; a 5G NSA "
              "phone reports LTE, so we read TelephonyDisplayInfo. A phone on 4G/5G cannot reach a LAN address, so "
              "both networks use the same public tunnel.", "")])
    sim = ("The data is simulated, so the results reflect our model's assumptions rather than the real hostel. "
           if d.simulated else "")
    doc.para([("Limitations.", "b"), (f" {sim}A 1 MiB download stays mostly in TCP slow start, so it under-reads "
              "fast links (but compares conditions fairly). One hostel and route, three phones from one maker and "
              "three repetitions mean each night's load strongly affects peak results; location is by checkpoint "
              "only.", "")])


def sec_end(doc, d):
    doc.h1("5. Contributions")
    doc.para([("Gunarathna M.N.S. (220187A):", "b"), (" Android app, probe server and tunnel; walks; sections 2 and 4. ", ""),
              ("Epa W.P.T. (220157H):", "b"), (" route and checkpoints, phone testing, walks, analysis, tables and "
              "figures; sections 1 and 3.", "")])
    doc.h1("Source and AI Attribution")
    if d.simulated:
        lead = ("No field measurements are reported: the dataset was generated by simulate_dataset.py, written with "
                "the help of an AI tool and listed in the AI-usage log. ")
    else:
        lead = ("We used AI tools only for coding (parts of the Kotlin app and Python analysis scripts). The study "
                "design, walks, data collection, analysis and writing are our own. ")
    p = doc.para(lead + "The app source, scripts, raw logs and an AI-usage log of the code written with AI help are "
                 "in our repository: ")
    doc.hyperlink(p, REPO_URL)
    p.add_run(".")
    doc.h1("References")
    doc.numbered([
        "J. Sommers and P. Barford, “Cell vs. WiFi: On the performance of metro area mobile connections,” in Proc. ACM IMC, 2012.",
        "J. Huang et al., “A close examination of performance and power characteristics of 4G LTE networks,” in Proc. ACM MobiSys, 2012.",
        "Android Developers, “Read network state” and ConnectivityManager reference, developer.android.com.",
        "J. Gettys and K. Nichols, “Bufferbloat: Dark buffers in the Internet,” Commun. ACM, vol. 55, no. 1, 2012.",
        "Android Developers, WifiManager, TelephonyManager, SignalStrength and TelephonyDisplayInfo reference, developer.android.com.",
    ])


# --------------------------------------------------------------------------- output
def to_pdf(docx_path):
    pdf = docx_path.with_suffix(".pdf")
    try:
        from docx2pdf import convert  # uses Microsoft Word on Windows/macOS
        convert(str(docx_path), str(pdf))
        if pdf.exists():
            return pdf
    except Exception:
        pass
    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    for p in (r"C:\Program Files\LibreOffice\program\soffice.exe", r"C:\Program Files (x86)\LibreOffice\program\soffice.exe"):
        if not soffice and Path(p).exists():
            soffice = p
    if soffice:
        subprocess.run([soffice, "--headless", "--convert-to", "pdf", "--outdir", str(docx_path.parent), str(docx_path)],
                       check=False, capture_output=True, timeout=180)
    return pdf if pdf.exists() else None


def main():
    here = Path(__file__).resolve().parent
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--in", dest="inp", default=str(here.parent / "data" / "out"),
                    help="analyze.py output folder (with tables/ and plots/)")
    ap.add_argument("--diagram", default=str(here / "block_diagram.png"), help="PNG of the block diagram (Fig. 1)")
    ap.add_argument("--no-pdf", action="store_true")
    ap.add_argument("--approved-real", action="store_true",
                    help="simulated data allowed by the lecturer: no DRY RUN banner; the text still says it is simulated")
    args = ap.parse_args()
    global APPROVED
    APPROVED = args.approved_real

    root = Path(args.inp).resolve()
    d = Data(root)
    doc = Doc()
    if d.simulated and not APPROVED:
        doc.banner("DRY RUN — BUILT FROM SIMULATED DATA (simulate_dataset.py) — LAYOUT CHECK ONLY, NOT FOR SUBMISSION")

    sec_header(doc, d)
    sec_abstract(doc, d)
    sec_intro(doc)
    sec_method(doc, d, Path(args.diagram))
    sec_results(doc, d, root / "plots")
    sec_discussion(doc, d)
    sec_end(doc, d)

    rep = root / "report"
    rep.mkdir(exist_ok=True)
    stem = "report_SIMULATED" if d.simulated and APPROVED else "report_DRY_RUN" if d.simulated else "report"
    out = rep / f"{stem}.docx"
    doc.d.save(out)
    print(f"DOCX -> {out}")
    if d.simulated and not APPROVED:
        print("*** DRY RUN from SIMULATED data: for checking layout and length only. Do not submit it. ***")
    if not args.no_pdf:
        pdf = to_pdf(out)
        print(f"PDF  -> {pdf}" if pdf else "PDF was not created (install Word + docx2pdf, or LibreOffice).",
              file=sys.stdout if pdf else sys.stderr)


if __name__ == "__main__":
    main()