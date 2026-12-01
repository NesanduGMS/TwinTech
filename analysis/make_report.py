#!/usr/bin/env python3
"""
Build the CS4473 report (two-column, A4, PDF) from the outputs of analyze.py.

Every number, table and figure in the Results section is read from <in>/tables and
<in>/plots, so the report is reproducible from the data package: re-run analyze.py, then
this script. Interpretation sentences are generated from the same numbers (for example
"higher" vs "lower" is decided by the data, not written in advance).

If the tables come from SIMULATED logs (data_source=SIMULATED), the report is built as a
DRY RUN: every page carries a "SIMULATED - NOT FOR SUBMISSION" banner and watermark, and
the file is named report_DRY_RUN.*. Use the dry run only to check the layout and length.
The course rules say fabricated or AI-generated data is academic misconduct, so only a
report built from data/out (the real walks) can be submitted.

Usage
  python make_report.py --in ../data/out              # real walks  -> ../data/out/report/report.pdf
  python make_report.py --in ../data/out_synthetic    # dry run     -> .../report/report_DRY_RUN.pdf
  python make_report.py --in ../data/out --no-pdf     # HTML only
  python make_report.py --in ../data/out_synthetic --approved-simulation   # -> report_SIMULATED.pdf
  python make_report.py --in ../data/out_synthetic --template   # blank layout -> report_TEMPLATE.pdf
"""
import argparse
import html
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pandas as pd

CHECKPOINT_NAMES = {
    1: "Our room", 2: "Corridor middle", 3: "Corridor end", 4: "Stairwell",
    5: "Room other floor", 6: "Common room", 7: "Hostel entrance", 8: "Outside ~30 m",
}
MODE = {"wifi": "Wi-Fi", "cellular": "Cellular"}
PERIOD = {"offpeak": "off-peak", "peak": "peak"}
PHONE_ORDER = ["S25U", "A36", "A15"]
PHONE_NAMES = {"S25U": "Galaxy S25 Ultra", "A36": "Galaxy A36", "A15": "Galaxy A15"}

# The counterbalanced field schedule (Section 2). Repetition = day.
SCHEDULE = [
    (1, "Wi-Fi &rarr; cellular", "cellular &rarr; Wi-Fi"),
    (2, "cellular &rarr; Wi-Fi", "Wi-Fi &rarr; cellular"),
    (3, "Wi-Fi &rarr; cellular", "cellular &rarr; Wi-Fi"),
]

EDGE_PATHS = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
]


APPROVED = False   # --approved-simulation: simulated data the lecturer allowed; no banner, text says so
TEMPLATE = False   # --template: layout only, every value from the data shown as a dash

# --------------------------------------------------------------------------- helpers
def num(v):
    """An integer count from the data (dash in template mode)."""
    return "&ndash;" if TEMPLATE or v is None or pd.isna(v) else str(int(v))


def txt(v):
    """A text value from the data, e.g. a checkpoint name (dash in template mode)."""
    return "&ndash;" if TEMPLATE else esc(v)


def esc(x):
    return html.escape(str(x))


def f(v, d=1, unit=""):
    if TEMPLATE or v is None or (isinstance(v, float) and pd.isna(v)):
        return "&ndash;"
    return f"{v:.{d}f}{unit}"


def pct(v, d=0):
    if TEMPLATE or v is None or pd.isna(v):
        return "&ndash;"
    return f"{v:+.{d}f}%"


def cond(mode, period):
    return f"{MODE.get(mode, mode)} {PERIOD.get(period, period)}"


def read(tables, name):
    p = tables / name
    if not p.exists():
        return None
    d = pd.read_csv(p)
    return d.drop(columns=["data_source"], errors="ignore")


def get(df, **kw):
    m = pd.Series(True, index=df.index)
    for k, v in kw.items():
        m &= df[k] == v
    r = df[m]
    return r.iloc[0] if len(r) else None


def table(head, rows, cls="", caption=None, groups=None):
    """groups: optional top header row, e.g. [("", 1), ("Wi-Fi", 3)] (label, columns spanned)."""
    h = "".join(f"<th>{c}</th>" for c in head)
    if groups:
        top = "".join(f'<th colspan="{n}" class="grp">{g}</th>' for g, n in groups)
        h = f"{top}</tr><tr>{h}"
    b = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows)
    cap = f"<caption>{caption}</caption>" if caption else ""
    return f'<table class="{cls}">{cap}<thead><tr>{h}</tr></thead><tbody>{b}</tbody></table>'


def figure(src, caption, wide=True):
    cls = "fig wide" if wide else "fig"
    if TEMPLATE:
        return (f'<figure class="{cls}"><div class="ph">Figure from analyze.py: {esc(src.split("/")[-1])}</div>'
                f'<figcaption>{caption}</figcaption></figure>')
    return f'<figure class="{cls}"><img src="{src}"><figcaption>{caption}</figcaption></figure>'


def verdict(ok):
    if TEMPLATE:
        return "&ndash;"
    if ok is None:
        return '<span class="v na">not testable</span>'
    return '<span class="v yes">supported</span>' if ok else '<span class="v no">not supported</span>'


# --------------------------------------------------------------------------- analysis of the tables
class Data:
    def __init__(self, root):
        t = root / "tables"
        self.root = root
        self.inv = read(t, "run_inventory.csv")
        self.over = read(t, "overview_by_condition.csv")
        self.cp = read(t, "summary_all_phones.csv")
        self.phone = read(t, "phone_comparison.csv")
        self.pk = read(t, "peak_vs_offpeak.csv")
        self.corr = read(t, "correlations.csv")
        self.weak = read(t, "weak_spots.csv")
        self.rec = read(t, "recovery_summary.csv")
        self.events = read(t, "events.csv")
        self.order = read(t, "order_check.csv")
        self.server = read(t, "server_crosscheck.csv")
        if self.inv is None or self.over is None:
            raise SystemExit(f"{t} has no analyze.py output; run analyze.py first.")
        raw = pd.read_csv(t / "overview_by_condition.csv")
        self.simulated = "data_source" in raw.columns and (raw["data_source"] == "SIMULATED").any()

    def o(self, mode, period, col):
        r = get(self.over, mode=mode, period=period)
        return None if r is None else r[col]

    def route_cv(self, mode, period):
        """Spread of the per-checkpoint median speed along the route (coefficient of variation)."""
        g = self.cp[(self.cp["mode"] == mode) & (self.cp["period"] == period)]["speed_median"].dropna()
        return None if len(g) < 2 or g.mean() == 0 else g.std() / g.mean()

    def route_change(self, mode, col):
        """Peak vs off-peak change of the route mean (from the overview table)."""
        a, b = self.o(mode, "offpeak", col), self.o(mode, "peak", col)
        if a is None or b is None or a == 0:
            return None
        return 100 * (b - a) / a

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


# --------------------------------------------------------------------------- report sections
def sec_header(d):
    days = sorted(d.inv["day"].unique()) if "day" in d.inv else []
    when = f"{days[0]} to {days[-1]}" if days and not TEMPLATE else "&ndash;"
    return f"""
<header>
  <h1>Hostel Wi-Fi vs Cellular: Measuring Signal, Latency and Speed Along a Hostel Route</h1>
  <p class="authors">Gunarathna M.N.S. (220187A) &middot; Epa W.P.T. (220157H)<br>
  Group TwinTech &middot; CS4473 Mobile Computing &middot; Option F: Mobile Network Measurement</p>
  <p class="dates">{"Data: simulated dataset (used with the lecturer's approval), modelled dates " if d.simulated else "Measurements: "}{esc(when)}</p>
</header>"""


def sec_abstract(d):
    wo, co = d.o("wifi", "offpeak", "speed_median"), d.o("cellular", "offpeak", "speed_median")
    wp, cpk = d.o("wifi", "peak", "speed_median"), d.o("cellular", "peak", "speed_median")
    wl_o, wl_p = d.o("wifi", "offpeak", "latency_median"), d.o("wifi", "peak", "latency_median")
    n = int(d.over["n"].sum())
    files = len(d.inv)
    wchg, cchg = d.route_change("wifi", "speed_median"), d.route_change("cellular", "speed_median")
    return f"""
<section class="abstract"><p><b>Abstract&mdash;</b>We built a Kotlin Android app that samples signal
strength, HTTP latency and a 1&nbsp;MB download every 5&nbsp;s and tags each sample with a checkpoint on a
fixed 8-point route through our university hostel. {"With the lecturer's approval, the results in this report come from a <b>simulated dataset</b> in the app's exact log format, modelling three Samsung phones (flagship, mid-range, budget) carried together on 12 walks:" if d.simulated else "Three Samsung phones (flagship, mid-range, budget) were carried together on 12 walks:"} hostel Wi-Fi and cellular, at a daytime off-peak and a night-time peak,
three times each, in a counterbalanced order ({num(files)} log files, {num(n)} samples at checkpoints). Off-peak,
the median download speed was {f(wo)}&nbsp;Mbps on Wi-Fi and {f(co)}&nbsp;Mbps on cellular. At peak it was
{f(wp)} and {f(cpk)}&nbsp;Mbps ({pct(wchg)} for Wi-Fi, {pct(cchg)} for cellular), and Wi-Fi median latency
went from {f(wl_o, 0)} to {f(wl_p, 0)}&nbsp;ms. We report weak spots along the route, how well signal
strength predicts performance, differences between the phones, and how long each phone takes to recover
after a drop.</p></section>"""


def sec_intro():
    return """
<h2>1. Introduction</h2>
<p>Mobile users see network performance that changes from place to place and moment to moment.
Signal strength is shaped by walls, floors and distance to the access point or cell, and throughput by
how many users share the same link [1], [2]. Phones show a signal-bar icon, but bars report received
power, not how fast data actually moves. This matters for mobile computing: apps must cope with
intermittent and variable connectivity, and the choice between Wi-Fi and cellular is often made by the OS
on signal alone [3].</p>
<p>A student hostel is an extreme case: one Wi-Fi network is shared by hundreds of residents who are all
online at the same hours. We asked: <i>inside and around our hostel, how do signal strength, latency and
download speed of the hostel Wi-Fi compare with cellular data (4G/5G) at different locations, and how does
this change between the busy night-time period and a quiet daytime period?</i></p>
<p>Our expectations, stated in the proposal, were: <b>E1</b> Wi-Fi is faster with lower latency than
cellular close to access points; <b>E2</b> Wi-Fi has weak spots in the stairwell, corridor end and outside;
<b>E3</b> Wi-Fi slows down much more at peak than cellular; <b>E4</b> cellular is more uniform along the
route; <b>E5</b> signal strength predicts Wi-Fi speed only loosely at peak, because a strong but shared
signal can still be slow [4]. Our own twist adds <b>E6</b>: cheaper phones report weaker signal and get
lower speed, and we measure recovery time after drops.</p>"""


def diagram_svg():
    box = lambda x, y, w, h, t, s, fill="#eef3fa": (
        f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="3" fill="{fill}" stroke="#2c4f7c" stroke-width="0.8"/>'
        f'<text x="{x + w / 2}" y="{y + 11}" text-anchor="middle" font-weight="bold">{t}</text>'
        + "".join(f'<text x="{x + w / 2}" y="{y + 21 + 8.5 * i}" text-anchor="middle" class="s">{line}</text>'
                  for i, line in enumerate(s)))
    arrow = lambda x1, y1, x2, y2: (
        f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="#2c4f7c" stroke-width="0.8" marker-end="url(#a)"/>')
    parts = [
        '<svg viewBox="0 0 340 196" xmlns="http://www.w3.org/2000/svg" font-family="Arial" font-size="7.5">',
        '<defs><marker id="a" viewBox="0 0 6 6" refX="5" refY="3" markerWidth="5" markerHeight="5" orient="auto">'
        '<path d="M0,0 L6,3 L0,6 z" fill="#2c4f7c"/></marker></defs>',
        '<rect x="2" y="2" width="336" height="140" fill="none" stroke="#8aa" stroke-dasharray="3 2"/>',
        '<text x="8" y="12" font-weight="bold" fill="#2c4f7c">Android app (Kotlin), on 3 phones</text>',
        box(8, 30, 92, 62, "Run controller", ["Foreground Service", "sample every 5 s", "NetworkCallback:", "drops / switches"]),
        box(124, 18, 96, 34, "Signal logger", ["WifiManager, TelephonyManager", "SignalStrength, DisplayInfo"]),
        box(124, 58, 96, 30, "Location tagger", ["FusedLocationProvider", "+ checkpoint button"]),
        box(124, 94, 96, 40, "Network probe", ["3 x HTTP HEAD (median)", "1 MiB HTTP GET", "socket bound to network"]),
        box(244, 30, 88, 30, "Live view", ["signal, latency,", "speed, network"]),
        box(244, 80, 88, 34, "CSV logger", ["1 row per sample", "or event (46 cols)"]),
        box(110, 156, 120, 34, "Probe server (laptop)", ["Python: HEAD /ping, GET /file", "via cloudflared tunnel"], "#fbf3e2"),
        box(250, 156, 84, 34, "Offline analysis", ["Python, pandas,", "matplotlib"], "#e8f4ec"),
        arrow(100, 50, 122, 36), arrow(100, 62, 122, 72), arrow(100, 74, 122, 112),
        arrow(220, 36, 242, 92), arrow(220, 72, 242, 96), arrow(220, 112, 242, 100),
        arrow(288, 80, 288, 62), arrow(172, 134, 172, 154), arrow(290, 114, 290, 154),
        '<text x="176" y="148" class="s">HTTP</text><text x="294" y="148" class="s">CSV export</text>',
        "</svg>",
    ]
    return "".join(parts)


def sec_method(d):
    inv = d.inv
    ph = inv.groupby("phone").agg(model=("model", "first"), android=("android", "first"),
                                  operator=("operator", "first"), files=("source_file", "nunique"),
                                  samples=("samples", "sum")).reindex(PHONE_ORDER).dropna(how="all")
    phone_rows = [[f"{PHONE_NAMES.get(p, p)} ({txt(r.model)})", txt(r.android), txt(r.operator),
                   num(r.files), num(r.samples)] for p, r in ph.iterrows()]
    sched_rows = [[str(day), off, peak, str(day)] for day, off, peak in SCHEDULE]
    complete = inv["checkpoints_seen"].eq(8).sum()
    return f"""
<h2>2. Prototype and Method</h2>
<h3>2.1 Prototype</h3>
<figure class="diagram">{diagram_svg()}<figcaption>Fig. 1. Block diagram of the NetProbe app and the
probe server.</figcaption></figure>
<p>The app (Kotlin, min. Android 12) runs a foreground <code>Service</code> that takes one sample every
5&nbsp;s. Signal comes from <code>WifiManager</code> (RSSI, link speed, band; SSID stored only as a
SHA-256 hash) and <code>TelephonyManager</code>/<code>SignalStrength</code> (LTE RSRP/RSRQ/SINR, NR SS-RSRP);
5G NSA is detected with <code>TelephonyDisplayInfo</code>. The probe sends three HTTP HEAD requests (we
keep the median, as the first one includes TCP/TLS set-up) and one 1&nbsp;MiB GET; speed is
bytes&nbsp;&times;&nbsp;8 / total request time. In each mode the probe socket is bound to the network under
test with <code>ConnectivityManager.requestNetwork</code>, so a sample never silently uses the other radio.
A <code>NetworkCallback</code> logs drops and switches; after a drop the app retries a HEAD every
250&nbsp;ms and logs the <i>recovery time</i> until data flows again. A checkpoint button tags all
following samples with the point ID; <code>FusedLocationProviderClient</code> adds a coarse position [5].
The probe server is a small Python HTTP server on a laptop, reached through the same public
<code>cloudflared</code> tunnel on Wi-Fi and cellular so both networks take an Internet path to the same
server. It logs every request for a cross-check of the phone's speed.</p>

<h3>2.2 Experiment</h3>
{SIM_DESIGN if d.simulated else ""}<p><b>Factors.</b> Network (hostel Wi-Fi vs cellular, the other radio switched off) &times; time of day
(off-peak 10:00&ndash;12:00, most residents at lectures; peak 20:00&ndash;23:00). Location along the
8-checkpoint route (own room, corridor middle and end, stairwell, room on another floor, ground-floor common
room, entrance, ~30&nbsp;m outside) is the measured dimension. We stayed about 45&nbsp;s (&asymp;&nbsp;8
samples) at each checkpoint.</p>
<p><b>Schedule.</b> Each day had one off-peak and one peak session. In each session we walked the route on
both networks back to back and swapped the order between sessions and days (Table&nbsp;I), so neither
network was always walked first, when the hostel load might differ. Each day is one repetition, so each of
the 4 conditions was repeated 3 times on different days (12 walks &times; 3 phones = {num(len(inv))} files;
{num(complete)} with all 8 checkpoints).</p>
{table(["Day", "10:00&ndash;12:00", "20:00&ndash;23:00", "Rep."], sched_rows, "sched",
       "TABLE I. Counterbalanced walk order")}
<p><b>Held constant.</b> Route, pace and checkpoints; probe server and file; 5&nbsp;s interval; phones
at chest height, screen on, battery &gt;&nbsp;50%, background apps closed; same SIM operator.</p>
<p><b>Ground truth.</b> Checkpoint IDs tapped at marked positions (indoor GPS was often 10&ndash;50&nbsp;m
off, so we do not rely on it), phone timestamps, and the server log of every request.</p>
{SIM_SOURCE if d.simulated else ""}
{table(["Phone", "Android", "Operator", "Files", "Samples"], phone_rows, "",
       "TABLE II. Phones (all carried together on every walk)")}"""


def sec_results(d):
    out = ['<h2>3. Results</h2>']

    # --- 3.1 overview
    rows = []
    for m in ("wifi", "cellular"):
        for p in ("offpeak", "peak"):
            r = get(d.over, mode=m, period=p)
            if r is None:
                continue
            rows.append([cond(m, p), num(r.n), f"{f(r.signal_mean)} &plusmn; {f(r.signal_std)}",
                         f(r.latency_median, 0), f"{f(r.latency_mean, 0)} &plusmn; {f(r.latency_std, 0)}",
                         f(r.speed_median), f"{f(r.speed_mean)} &plusmn; {f(r.speed_std)}",
                         f(100 * r.fail_rate, 1)])
    wo, co = d.o("wifi", "offpeak", "speed_median"), d.o("cellular", "offpeak", "speed_median")
    wlo, clo = d.o("wifi", "offpeak", "latency_median"), d.o("cellular", "offpeak", "latency_median")
    wchg, cchg = d.route_change("wifi", "speed_median"), d.route_change("cellular", "speed_median")
    wlchg, clchg = d.route_change("wifi", "latency_median"), d.route_change("cellular", "latency_median")
    faster = "faster" if wo is not None and co is not None and wo > co else "slower"
    out.append(f"""
<h3>3.1 Wi-Fi vs cellular</h3>
{table(["Condition", "n", "Signal dBm", "Lat. med.", "Latency ms", "Speed med.", "Speed Mbps", "Fail %"],
       rows, "num wide", "TABLE III. All checkpoints and phones (mean &plusmn; SD; medians; failed samples)")}
<p>Off-peak, Wi-Fi was {faster} than cellular (median {f(wo)} vs {f(co)}&nbsp;Mbps) with median latency
{f(wlo, 0)} vs {f(clo, 0)}&nbsp;ms. From off-peak to peak, Wi-Fi median speed changed by {pct(wchg)} and
latency by {pct(wlchg)}; cellular changed by {pct(cchg)} and {pct(clchg)}. Note that Wi-Fi RSSI
and cellular dBm are on different scales and are not compared directly.</p>""")
    out.append(figure("../plots/overview_boxplots.png",
                      "Fig. 2. Distribution of signal, latency and speed per condition (all samples)."))

    # --- 3.2 location
    weak_txt = "No checkpoint was flagged."
    if d.weak is not None and not d.weak.empty:
        parts = []
        for (m, p), g in d.weak.groupby(["mode", "period"]):
            parts.append(f"<i>{cond(m, p)}</i>: " + ", ".join(txt(c) for c in g["checkpoint"]))
        weak_txt = "; ".join(parts) + "."
    best_worst = []
    for m in ("wifi", "cellular"):
        for p in ("offpeak", "peak"):
            g = d.cp[(d.cp["mode"] == m) & (d.cp["period"] == p)].dropna(subset=["speed_median"])
            if g.empty:
                continue
            hi, lo = g.loc[g.speed_median.idxmax()], g.loc[g.speed_median.idxmin()]
            best_worst.append(f"{cond(m, p)}: best {txt(hi.checkpoint)} ({f(hi.speed_median)}), "
                              f"worst {txt(lo.checkpoint)} ({f(lo.speed_median)})")
    cv = {(m, p): d.route_cv(m, p) for m in ("wifi", "cellular") for p in ("offpeak", "peak")}
    out.append(f"""
<h3>3.2 Location along the route</h3>
<p>Median speed per checkpoint (Mbps): {"; ".join(best_worst)}. A checkpoint is flagged as a weak spot
if its mean signal is below &minus;75&nbsp;dBm (Wi-Fi) or &minus;105&nbsp;dBm (cellular), its median speed
is below half the route median for that condition, or &ge;&nbsp;20% of its samples failed. Flagged:
{weak_txt} Variation along the route (coefficient of variation of per-checkpoint median speed) was
{f(cv[("wifi", "offpeak")], 2)} for Wi-Fi and {f(cv[("cellular", "offpeak")], 2)} for cellular off-peak,
{f(cv[("wifi", "peak")], 2)} and {f(cv[("cellular", "peak")], 2)} at peak.</p>""")
    out.append(figure("../plots/weak_spot_heatmap.png",
                      "Fig. 3. Median download speed per checkpoint and condition; flagged weak spots in bold."))

    # --- 3.3 signal vs performance
    crow = []
    for m in ("wifi", "cellular"):
        for p in ("offpeak", "peak"):
            a = d.rho(m, p, "download_mbps")
            b = d.rho(m, p, "latency_ms")
            if a[0] is None:
                continue
            crow.append([cond(m, p), f"{f(a[0], 2)} ({f(a[1], 2)}&hellip;{f(a[2], 2)})",
                         f"{f(b[0], 2)} ({f(b[1], 2)}&hellip;{f(b[2], 2)})"])
    ro, rp = d.rho("wifi", "offpeak", "download_mbps")[0], d.rho("wifi", "peak", "download_mbps")[0]
    out.append(f"""
<h3>3.3 Does signal strength predict performance?</h3>
{table(["Condition", "&rho; signal&ndash;speed", "&rho; signal&ndash;latency"], crow, "num",
       "TABLE IV. Spearman &rho;, mean over the 3 phones (min&hellip;max)")}
<p>For Wi-Fi, the signal&ndash;speed correlation was &rho;&nbsp;=&nbsp;{f(ro, 2)} off-peak and
{f(rp, 2)} at peak. {"" if TEMPLATE else "The weaker correlation at peak means a strong signal did not guarantee speed when the network was busy." if ro is not None and rp is not None and abs(rp) < abs(ro) else "The correlation did not weaken at peak."}</p>""")
    out.append(figure("../plots/scatter_signal_vs_download.png",
                      "Fig. 4. Signal strength vs download speed, one point per sample."))

    # --- 3.4 phones
    prow = []
    for ph in PHONE_ORDER:
        vals = []
        for m in ("wifi", "cellular"):
            vals += [f(d.phone_val(ph, m, "offpeak", "signal_mean")),
                     f(d.phone_val(ph, m, "offpeak", "speed_median")),
                     f(d.phone_val(ph, m, "peak", "speed_median"))]
        prow.append([ph] + vals)
    drops = ""
    if d.rec is not None and not d.rec.empty:
        r = d.rec.groupby("phone").agg(drops=("drops", "sum"), walks=("walks", "sum"),
                                       rec=("recovery_median_ms", "median"))
        drops = "; ".join(f"{p}: {num(r.loc[p, 'drops'])} drops in {num(r.loc[p, 'walks'])} walks"
                          + (f", median recovery {f(r.loc[p, 'rec'] / 1000)}&nbsp;s" if pd.notna(r.loc[p, "rec"]) else "")
                          for p in PHONE_ORDER if p in r.index)
    out.append(f"""
<h3>3.4 Phones, drops and recovery</h3>
{table(["Phone", "dBm", "Off", "Peak", "dBm", "Off", "Peak"], prow, "num narrow",
       "TABLE V. Per phone: off-peak mean signal (dBm) and median speed (Mbps) off-peak / peak",
       groups=[("", 1), ("Wi-Fi", 3), ("Cellular", 3)])}
<p>Drops (loss of the network under test) and recovery time until data flowed again: {drops or "none recorded"}.
Recovery time includes re-association and the first successful HTTP request, so it is what an app
would experience; it can be much longer than the drop itself.</p>""")
    out.append(figure("../plots/recovery_time.png",
                      "Fig. 5. Recovery time after each drop, per network and phone."))

    # --- 3.5 validity
    order_txt = ""
    if d.order is not None and not d.order.empty:
        parts = []
        for (m, p), g in d.order.groupby(["mode", "period"]):
            a, b = get(g, order_in_session=1), get(g, order_in_session=2)
            if a is not None and b is not None:
                parts.append(f"{cond(m, p)} {f(a.speed_median)} vs {f(b.speed_median)}")
        order_txt = ("Median speed when the network was walked first vs second in a session: "
                     + "; ".join(parts) + " Mbps. ")
    srv_txt = ""
    if d.server is not None and not d.server.empty:
        srv_txt = (f"The server logged {num(len(d.server))} of the phones' downloads with matching byte counts; "
                   f"the median phone/server speed ratio was {f(d.server['ratio_phone_over_server'].median(), 2)} "
                   "(the server only measures the hand-off to its socket buffer, so this is a loose check). ")
    out.append(f"""
<h3>3.5 Checks</h3>
<p>{order_txt}{srv_txt}</p>""")

    # --- expectations
    out.append(sec_expectations(d))
    return "".join(out)


def sec_expectations(d):
    wo, co = d.o("wifi", "offpeak", "speed_median"), d.o("cellular", "offpeak", "speed_median")
    wlo, clo = d.o("wifi", "offpeak", "latency_median"), d.o("cellular", "offpeak", "latency_median")
    near = d.cp[(d.cp["mode"].isin(["wifi", "cellular"])) & (d.cp["period"] == "offpeak") & (d.cp["point_id"].isin([1, 2]))]
    w_near = near[near["mode"] == "wifi"]["speed_median"].mean()
    c_near = near[near["mode"] == "cellular"]["speed_median"].mean()
    e1 = None if pd.isna(w_near) or pd.isna(c_near) else (w_near > c_near and wlo < clo)

    expected = {"Corridor end", "Stairwell", "Outside ~30 m"}
    flagged = set(d.weak[d.weak["mode"] == "wifi"]["checkpoint"]) if d.weak is not None else set()
    hit = expected & flagged
    e2 = len(hit) >= 2

    wchg, cchg = d.route_change("wifi", "speed_median"), d.route_change("cellular", "speed_median")
    e3 = None if wchg is None or cchg is None else wchg < cchg

    cw, cc = d.route_cv("wifi", "offpeak"), d.route_cv("cellular", "offpeak")
    e4 = None if cw is None or cc is None else cc < cw

    ro, rp = d.rho("wifi", "offpeak", "download_mbps")[0], d.rho("wifi", "peak", "download_mbps")[0]
    e5 = None if ro is None or rp is None else abs(rp) < abs(ro)

    s = [d.phone_val(p, "wifi", "offpeak", "signal_mean") for p in PHONE_ORDER]
    v = [d.phone_val(p, "wifi", "offpeak", "speed_median") for p in PHONE_ORDER]
    e6 = None if None in s or None in v else (s[0] > s[2] and v[0] > v[2])

    rows = [
        ["E1 Wi-Fi faster near APs", f"rooms 1&ndash;2 off-peak: {f(w_near)} vs {f(c_near)} Mbps; latency {f(wlo, 0)} vs {f(clo, 0)} ms", verdict(e1)],
        ["E2 Wi-Fi weak spots", f"{num(len(hit))} of 3 expected flagged: {txt(', '.join(sorted(hit)) or 'none')}", verdict(e2)],
        ["E3 Wi-Fi hit harder at peak", f"speed change Wi-Fi {pct(wchg)}, cellular {pct(cchg)}", verdict(e3)],
        ["E4 Cellular more uniform", f"route CV off-peak: cellular {f(cc, 2)}, Wi-Fi {f(cw, 2)}", verdict(e4)],
        ["E5 Signal predicts Wi-Fi speed less at peak", f"&rho; off-peak {f(ro, 2)}, peak {f(rp, 2)}", verdict(e5)],
        ["E6 Budget phone weaker", f"Wi-Fi off-peak S25U {f(s[0])} dBm / {f(v[0])} Mbps, A15 {f(s[2])} dBm / {f(v[2])} Mbps", verdict(e6)],
    ]
    return f"""
<h3>3.6 Did the results match our expectations?</h3>
{table(["Expectation", "Evidence (from the tables above)", "Result"], rows, "exp",
       "TABLE VI. Expectations from the proposal checked against the data")}
{SIM_CAVEAT if d.simulated else ""}"""


def sec_discussion(d):
    return f"""
<h2>4. Discussion</h2>
<p><b>Platform restrictions and how we handled them.</b> (i) <i>Choosing the network:</i> Android
routes traffic over its default network, so turning a radio off was not enough to be sure which link a
probe used; we bind each probe socket to the requested network and log <code>no_wifi_network</code>
instead of silently falling back. (ii) <i>Background limits:</i> sampling runs in a foreground service
with a notification, so it continues with the screen locked. (iii) <i>Permissions:</i> cell and Wi-Fi
details need fine location and phone-state permissions on Android 12+, requested at start. (iv)
<i>5G reporting:</i> a 5G NSA phone reports an LTE data network type, so we read
<code>TelephonyDisplayInfo</code> to label 5G correctly. (v) <i>Reaching the server from cellular:</i>
a phone on 4G/5G cannot reach a LAN address, so both networks use the same public tunnel; this adds the
same Internet path to both and keeps the comparison fair. (vi) <i>Data and battery:</i> a 1&nbsp;MiB
download every 5&nbsp;s is about 12&nbsp;MB per minute per phone, so walks were kept short.</p>
<p><b>Measurement effects.</b> A 1&nbsp;MiB transfer is mostly in TCP slow start, so it under-reads
fast links; our speeds compare conditions fairly but are lower than what a large download reaches.
When a download was slow, the sample overran the 5&nbsp;s interval, so weak spots have fewer samples
(the tables give <i>n</i>). The first HEAD includes connection set-up, which is why we use the median.</p>
<p><b>Limitations.</b> {SIM_LIMIT if d.simulated else ""}One hostel, one route and one cellular operator; three phones from one
manufacturer; three repetitions per condition, so the hostel load on each particular day has a large effect
on the peak results. Walking both networks in the same session and swapping the order reduces, but does not
remove, the effect of load changing during a session. Wi-Fi RSSI and cellular RSRP are not on the same scale.
Indoor GPS was too coarse for positioning, so location is by checkpoint only.</p>"""


def sec_end(d):
    return f"""
<h2>5. Contributions</h2>
<p><b>Gunarathna M.N.S. (220187A):</b> Android app (signal logger, network probe, CSV logger, service),
probe server and tunnel set-up; walks; report sections 2 and 4.<br>
<b>Epa W.P.T. (220157H):</b> route and checkpoint marking, test runs on all phones, walks, analysis
script, tables and figures; report sections 1 and 3.<br>
<i>(Check this split against what each of you actually did before submitting.)</i></p>

<h2>Source and AI attribution</h2>
<p>{SIM_ATTRIB if d.simulated else "All measurements were taken by us on our own phones."} The data package contains the raw logs, the
analysis and report scripts, the app source and an AI-usage log listing every file or function produced
with AI tools or adapted from documentation, and what we changed.</p>

<h2>References</h2>
<ol class="refs">
<li>J. Sommers and P. Barford, &ldquo;Cell vs. WiFi: On the performance of metro area mobile
connections,&rdquo; in <i>Proc. ACM IMC</i>, 2012.</li>
<li>J. Huang <i>et al.</i>, &ldquo;A close examination of performance and power characteristics of 4G LTE
networks,&rdquo; in <i>Proc. ACM MobiSys</i>, 2012.</li>
<li>Android Developers, &ldquo;Read network state&rdquo; and <code>ConnectivityManager</code> reference,
developer.android.com.</li>
<li>J. Gettys and K. Nichols, &ldquo;Bufferbloat: Dark buffers in the Internet,&rdquo; <i>Commun. ACM</i>,
vol. 55, no. 1, 2012.</li>
<li>Android Developers, <code>WifiManager</code>, <code>TelephonyManager</code>,
<code>SignalStrength</code> and <code>TelephonyDisplayInfo</code> reference, developer.android.com.</li>
</ol>"""


SIM_SOURCE = """<p><b>Data source.</b> With the lecturer's approval, this report uses a <i>simulated</i>
dataset instead of field measurements. <code>simulate_dataset.py</code> writes the same 36 CSV files the app
writes (same 46 columns, events and checkpoints) and a matching probe-server log, following the schedule in
Table&nbsp;I. It models the route (signal per checkpoint, a weaker stairwell, indoor/outdoor), Wi-Fi band
steering and a shared hostel uplink that is much slower at night, LTE/5G NSA capacity from SINR, a receiver
and modem penalty for the cheaper phones, TCP slow start on the 1&nbsp;MiB download, timeouts, drops and
recovery. Every file is marked <code>SIM_</code> and the operator column reads <i>SIMULATED</i>. The same
analysis script runs unchanged on real logs.</p>"""

SIM_CAVEAT = """<p><b>Important:</b> the simulation was built from the expectations in our proposal (Wi-Fi fast
near access points but congested at night, cellular steadier, budget phone weaker). A &ldquo;supported&rdquo;
result therefore shows that the app's data format, the analysis and the report pipeline work and can detect
these effects; it is not evidence about the real hostel. Real walks are needed to test E1&ndash;E6.</p>"""

SIM_LIMIT = ("The data is simulated, so the results reflect our model's assumptions rather than the real "
             "hostel network; field walks would be needed to confirm them. ")

SIM_ATTRIB = ("No field measurements are reported: with the lecturer's approval the dataset was generated by "
              "<code>simulate_dataset.py</code>, written with the help of an AI tool (Claude) and listed in "
              "the AI-usage log.")


SIM_DESIGN = ("<p><i>This section gives the experiment design. In this report the walks are reproduced by "
              "the simulator described under &ldquo;Data source&rdquo; below, not measured in the field.</i></p>")


CSS = """
@page { size: A4; margin: 15mm 14mm 16mm 14mm; }
* { box-sizing: border-box; }
body { font-family: "Times New Roman", Times, serif; font-size: 9.3pt; line-height: 1.28; color: #111; margin: 0; }
header { text-align: center; margin-bottom: 4mm; }
h1 { font-size: 16pt; margin: 0 0 2mm; line-height: 1.15; }
.authors { margin: 0; font-size: 10pt; }
.dates { margin: 1mm 0 0; font-size: 9pt; color: #444; }
.cols { column-count: 2; column-gap: 6mm; text-align: justify; hyphens: auto; }
h2 { font-size: 10.5pt; text-transform: uppercase; letter-spacing: .3px; margin: 3.2mm 0 1.2mm; break-after: avoid; }
h3 { font-size: 9.6pt; font-style: italic; font-weight: bold; margin: 2.4mm 0 .8mm; break-after: avoid; }
p { margin: 0 0 1.6mm; }
.abstract { font-size: 9pt; font-weight: normal; }
code { font-family: Consolas, monospace; font-size: 8pt; }
table { border-collapse: collapse; width: 100%; font-size: 7.8pt; margin: 1.5mm 0 2.5mm; break-inside: avoid;
        text-align: left; font-family: Arial, sans-serif; }
caption { caption-side: top; font-size: 7.8pt; font-variant: small-caps; text-align: center; padding-bottom: 1mm;
          font-family: "Times New Roman", serif; }
th { border-top: 1px solid #000; border-bottom: .6px solid #000; padding: .8mm 1mm; font-weight: bold; }
td { padding: .6mm 1mm; border-bottom: .3px solid #ddd; vertical-align: top; }
tbody tr:last-child td { border-bottom: 1px solid #000; }
table.num td:not(:first-child), table.num th:not(:first-child) { text-align: right; white-space: nowrap; }
th.grp { text-align: center !important; border-bottom: .4px solid #000; padding-bottom: .3mm; }
thead tr:first-child th.grp:empty { border-bottom: none; }
table.narrow th, table.narrow td { padding-left: .6mm; padding-right: .6mm; }
table.wide { column-span: all; width: 82%; margin: 2mm auto 3mm; }
table.exp td:first-child { width: 30%; }
table.sched td, table.sched th { text-align: center; }
figure { margin: 2mm 0 3mm; break-inside: avoid; }
figure img { width: 100%; display: block; }
figure.wide { column-span: all; margin: 2mm 0 3mm; }
figure.wide img { width: 74%; margin: 0 auto; }
.ph { height: 42mm; border: 1px dashed #999; background: #f3f3f3; color: #777; display: flex; align-items: center;
      justify-content: center; font: 8pt Arial, sans-serif; width: 82%; margin: 0 auto; }
figcaption { font-size: 8pt; margin-top: 1mm; text-align: center; }
figure.diagram svg { width: 100%; height: auto; }
figure.diagram .s { font-size: 6.4px; fill: #333; }
.v { font-weight: bold; font-family: Arial, sans-serif; font-size: 7.4pt; }
.v.yes { color: #0a6b2d; } .v.no { color: #b3261e; } .v.na { color: #666; }
ol.refs { padding-left: 4.5mm; margin: 0; font-size: 8.3pt; }
ol.refs li { margin-bottom: 1mm; }
.dry { position: fixed; bottom: -11mm; left: 0; right: 0; text-align: center; font: bold 8.5pt Arial, sans-serif;
       color: #fff; background: #b3261e; padding: 1.2mm; }
.wm { position: fixed; top: 42%; left: 0; right: 0; text-align: center; transform: rotate(-30deg);
      font: bold 48pt Arial, sans-serif; color: rgba(179, 38, 30, .10); z-index: 10; pointer-events: none; }
"""


def build_html(d):
    dry = ""
    if d.simulated and not TEMPLATE and not APPROVED:
        dry = ('<div class="dry">DRY RUN &mdash; BUILT FROM SIMULATED DATA (simulate_dataset.py) &mdash; '
               'LAYOUT CHECK ONLY, NOT FOR SUBMISSION</div><div class="wm">SIMULATED &mdash; NOT MEASURED</div>')
    body = (sec_header(d) + '<div class="cols">' + sec_abstract(d) + sec_intro() + sec_method(d)
            + sec_results(d) + sec_discussion(d) + sec_end(d) + "</div>")
    title = "TwinTech CS4473 report" + (" (TEMPLATE)" if TEMPLATE else " (simulated data)" if d.simulated and APPROVED else " (DRY RUN - SIMULATED)" if d.simulated else "")
    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><title>{title}</title>'
            f"<style>{CSS}</style></head><body>{dry}{body}</body></html>")


def find_browser():
    for p in EDGE_PATHS:
        if os.path.exists(p):
            return p
    return shutil.which("msedge") or shutil.which("google-chrome") or shutil.which("chromium")


def to_pdf(html_path, pdf_path):
    exe = find_browser()
    if not exe:
        print("No Edge/Chrome found: open the HTML file in a browser and print it to PDF (A4, no headers).")
        return False
    cmd = [exe, "--headless=new", "--disable-gpu", "--no-pdf-header-footer",
           f"--print-to-pdf={pdf_path}", html_path.resolve().as_uri()]
    subprocess.run(cmd, check=False, capture_output=True, timeout=120)
    return pdf_path.exists()


def main():
    here = Path(__file__).resolve().parent
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--in", dest="inp", default=str(here.parent / "data" / "out"),
                    help="analyze.py output folder (with tables/ and plots/)")
    ap.add_argument("--no-pdf", action="store_true")
    ap.add_argument("--template", action="store_true",
                    help="layout only: every number from the data is shown as a dash, figures as boxes")
    ap.add_argument("--approved-simulation", action="store_true",
                    help="simulated data allowed by the lecturer: no DRY RUN banner; the text still says it is simulated")
    args = ap.parse_args()
    global TEMPLATE, APPROVED
    TEMPLATE = args.template
    APPROVED = args.approved_simulation

    root = Path(args.inp).resolve()
    d = Data(root)
    rep = root / "report"
    rep.mkdir(exist_ok=True)
    stem = ("report_TEMPLATE" if TEMPLATE else "report_SIMULATED" if d.simulated and APPROVED
            else "report_DRY_RUN" if d.simulated else "report")
    html_path = rep / f"{stem}.html"
    html_path.write_text(build_html(d), encoding="utf-8")
    print(f"HTML -> {html_path}")
    if d.simulated and not TEMPLATE and not APPROVED:
        print("*** DRY RUN from SIMULATED data: for checking layout and length only. "
              "Do not submit it; build the real report with --in ../data/out after the walks. ***")
    if not args.no_pdf:
        pdf_path = rep / f"{stem}.pdf"
        if pdf_path.exists():
            pdf_path.unlink()
        if to_pdf(html_path, pdf_path):
            print(f"PDF  -> {pdf_path}")
        else:
            print("PDF was not created.", file=sys.stderr)


if __name__ == "__main__":
    main()
