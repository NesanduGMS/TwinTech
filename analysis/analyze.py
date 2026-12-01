#!/usr/bin/env python3
"""
Offline analysis for the TwinTech hostel Wi-Fi vs cellular study (CS4473, Option F).

Reads every NetProbe CSV in --raw and writes to --out:
  tables/overview_by_condition.csv       signal / latency / speed per network x period
  tables/summary_per_checkpoint.csv      mean / std / n of signal, latency, speed per
                                         mode x period x phone x checkpoint
  tables/summary_all_phones.csv          same, phones pooled
  tables/correlations.csv                Pearson + Spearman: signal vs latency, signal vs speed
  tables/phone_comparison.csv            per phone x mode x period
  tables/peak_vs_offpeak.csv             slowdown of peak vs off-peak per checkpoint
  tables/weak_spots.csv                  checkpoints flagged weak
  tables/events.csv                      drops / switches / recoveries with place and time
  tables/recovery_summary.csv            drops per walk and recovery time per network x phone
  tables/run_inventory.csv               one line per log file (walk), to check 36 files,
                                         with day and order_in_session (1st / 2nd network)
  tables/order_check.csv                 per network x period: walked 1st vs 2nd in the session
  tables/server_crosscheck.csv           (with --server-log) phone vs server speed per download
  plots/*.png                            every plot has a table above as its data twin

Logs made by simulate_dataset.py (run_id starting with SIM_) are detected: every plot gets a
"SIMULATED DATA" watermark, every table a data_source=SIMULATED column, the default output
folder becomes data/out_synthetic, and a folder mixing simulated and measured logs is refused.

Usage
  python analyze.py --raw ../data/raw [--out ../data/out] [--server-log ../probe-server/server_log.csv]
  python analyze.py --raw ../data/synthetic/walks --server-log ../data/synthetic/server_log_SIM.csv
"""
import argparse
import glob
import math
import os

import numpy as np
import pandas as pd
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.colors import LinearSegmentedColormap, to_rgba  # noqa: E402
from matplotlib.lines import Line2D  # noqa: E402
from matplotlib.ticker import FuncFormatter, LogLocator, NullFormatter  # noqa: E402

CHECKPOINTS = {
    1: "Our room", 2: "Corridor middle", 3: "Corridor end", 4: "Stairwell",
    5: "Room other floor", 6: "Common room", 7: "Hostel entrance", 8: "Outside ~30 m",
}
PHONE_ORDER = ["S25U", "A36", "A15"]
PERIOD_ORDER = ["offpeak", "peak", "test"]
MODE_ORDER = ["wifi", "cellular", "auto"]
MODE_NAMES = {"wifi": "Wi-Fi", "cellular": "Cellular", "auto": "Default network"}
PERIOD_NAMES = {"offpeak": "off-peak", "peak": "peak", "test": "test"}

# Weak-spot thresholds (stated in the report; change here if you justify other values)
WEAK_WIFI_DBM = -75
WEAK_CELL_DBM = -105
WEAK_SPEED_FRACTION = 0.5   # speed below 50% of that condition's route median

SIMULATED = False           # set in main() when the logs come from simulate_dataset.py

# --------------------------------------------------------------------------- chart style
# Colour follows the entity in every chart. Palettes checked with the dataviz validator:
#  - the 4 conditions: categorical slots 1-4 (colour-blind safe as adjacent pairs; each
#    scatter panel shows one validated pair). Contrast relief = the CSV table twins.
#  - the 3 phones: one-hue ordinal ramp, dark = flagship -> light = budget.
#  - magnitudes (heatmap, map): one-hue sequential blue, light = slow, dark = fast.
COND_COLORS = {("wifi", "offpeak"): "#257de0", ("wifi", "peak"): "#f47230",
               ("cellular", "offpeak"): "#00b894", ("cellular", "peak"): "#f2a600"}
EXTRA_COLORS = ["#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]   # slots 5-8 (auto / test runs)
PHONE_COLORS = {"S25U": "#0f4a96", "A36": "#257de0", "A15": "#84b9f3"}
SEQ_CMAP = LinearSegmentedColormap.from_list(
    "seq_blue", ["#cce3fd", "#84b9f3", "#338ced", "#1b64be", "#0e3d7e"])
SLOT1 = "#257de0"
INK, INK2, GRID, AXIS = "#191919", "#666666", "#e7e7e7", "#c2c2c2"
CRITICAL = "#dc3c3d"        # status colour, always shown with a text label

plt.rcParams.update({
    "font.size": 9, "axes.titlesize": 11, "axes.titleweight": "bold",
    "axes.titlecolor": INK, "axes.labelcolor": INK2, "text.color": INK,
    "axes.edgecolor": AXIS, "axes.linewidth": 0.8,
    "axes.spines.top": False, "axes.spines.right": False,
    "axes.grid": True, "axes.grid.axis": "y", "axes.axisbelow": True,
    "grid.color": GRID, "grid.linewidth": 0.8, "grid.linestyle": "-",
    "xtick.color": INK2, "ytick.color": INK2, "xtick.major.size": 0,
    "legend.frameon": False, "legend.fontsize": 8,
    "figure.facecolor": "white", "axes.facecolor": "white", "savefig.facecolor": "white",
})

_extra_assigned = {}


def cond_color(c):
    if c in COND_COLORS:
        return COND_COLORS[c]
    return _extra_assigned.setdefault(c, EXTRA_COLORS[len(_extra_assigned) % len(EXTRA_COLORS)])


def cond_label(mode, period, sep=" · "):
    return f"{MODE_NAMES.get(mode, mode)}{sep}{PERIOD_NAMES.get(period, period)}"


def phone_color(p):
    return PHONE_COLORS.get(p, INK2)


def conditions(frame):
    """(mode, period) pairs present, in the fixed colour order."""
    present = set(map(tuple, frame[["mode", "period"]].drop_duplicates().values))
    return [c for c in COND_COLORS if c in present] + sorted(present - set(COND_COLORS))


def log_axis(ax):
    ax.set_yscale("log")
    ax.yaxis.set_major_locator(LogLocator(base=10, subs=(1.0, 2.0, 5.0)))
    ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:g}"))
    ax.yaxis.set_minor_formatter(NullFormatter())


def lower_upper(mean, std):
    """Error bars that never cross zero (speed / latency cannot be negative)."""
    mean, std = np.asarray(mean, float), np.asarray(std, float)
    return [np.minimum(std, mean), std]


# --------------------------------------------------------------------------- loading
def load(raw_dir):
    files = sorted(glob.glob(os.path.join(raw_dir, "**", "*.csv"), recursive=True))
    if not files:
        raise SystemExit(f"No CSV files found in {raw_dir}")
    frames = []
    for f in files:
        d = pd.read_csv(f)
        if "row_type" not in d.columns:
            print(f"  skipping {f}: not a NetProbe log")
            continue
        d["source_file"] = os.path.basename(f)
        frames.append(d)
    df = pd.concat(frames, ignore_index=True)
    df["time"] = pd.to_datetime(df["epoch_ms"], unit="ms", utc=True)
    for c in ["signal_dbm", "latency_ms", "download_mbps", "wifi_rssi_dbm", "cell_dbm", "recovery_ms",
              "lat", "lon", "loc_acc_m"]:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df["phone"] = df["phone"].astype(str)
    df["checkpoint"] = df["point_id"].map(CHECKPOINTS).fillna("before 1st checkpoint")
    print(f"Loaded {len(files)} files, {len(df)} rows "
          f"({(df.row_type == 'sample').sum()} samples, {(df.row_type == 'event').sum()} events)")
    return df


def ordered(values, order):
    vals = list(pd.unique(values))
    return [v for v in order if v in vals] + sorted(v for v in vals if v not in order)


# --------------------------------------------------------------------------- tables
def summarise(s, keys):
    g = s.groupby(keys, dropna=False)
    out = g.agg(
        n=("seq", "size"),
        signal_mean=("signal_dbm", "mean"), signal_std=("signal_dbm", "std"),
        latency_mean=("latency_ms", "mean"), latency_std=("latency_ms", "std"),
        latency_median=("latency_ms", "median"),
        speed_mean=("download_mbps", "mean"), speed_std=("download_mbps", "std"),
        speed_median=("download_mbps", "median"),
        failed=("error", lambda x: x.notna().sum()),
    ).reset_index()
    out["fail_rate"] = out["failed"] / out["n"]
    return out.round(3)


def correlations(s):
    rows = []
    for keys, g in s.groupby(["mode", "period", "phone"]):
        for target in ["latency_ms", "download_mbps"]:
            d = g[["signal_dbm", target]].dropna()
            if len(d) < 5 or d["signal_dbm"].nunique() < 2:
                continue
            rows.append({
                "mode": keys[0], "period": keys[1], "phone": keys[2],
                "x": "signal_dbm", "y": target, "n": len(d),
                "pearson_r": d["signal_dbm"].corr(d[target], method="pearson"),
                "spearman_rho": d["signal_dbm"].corr(d[target], method="spearman"),
            })
    return pd.DataFrame(rows).round(3)


def weak_spots(per_cp):
    rows = []
    for (mode, period), g in per_cp.groupby(["mode", "period"]):
        route_median = g["speed_median"].median()
        thr = WEAK_WIFI_DBM if mode == "wifi" else WEAK_CELL_DBM
        for _, r in g.iterrows():
            reasons = []
            if pd.notna(r.signal_mean) and r.signal_mean < thr:
                reasons.append(f"signal {r.signal_mean:.1f} < {thr} dBm")
            if pd.notna(r.speed_median) and pd.notna(route_median) and \
                    r.speed_median < WEAK_SPEED_FRACTION * route_median:
                reasons.append(f"speed {r.speed_median:.1f} < {WEAK_SPEED_FRACTION:.0%} of route median")
            if r.fail_rate >= 0.2:
                reasons.append(f"{r.fail_rate:.0%} samples failed")
            if reasons:
                rows.append({"mode": mode, "period": period, "point_id": r.point_id,
                             "checkpoint": r.checkpoint, "reasons": "; ".join(reasons)})
    return pd.DataFrame(rows, columns=["mode", "period", "point_id", "checkpoint", "reasons"])


def events_table(df):
    ev = df[(df.row_type == "event") & (~df.event.isin(["checkpoint", "run_start", "run_stop"]))]
    cols = ["timestamp", "phone", "mode", "period", "repetition", "point_id", "checkpoint",
            "event", "event_detail", "recovery_ms", "network_type", "signal_dbm", "lat", "lon",
            "source_file"]
    return ev[cols].sort_values(["source_file", "timestamp"])


def recovery_summary(df, ev):
    keys = ["mode", "period", "phone"]
    walks = df.groupby(keys)["source_file"].nunique().rename("walks")
    drops = ev[ev.event == "default_lost"].groupby(keys).size().rename("drops")
    rec = ev[ev.event == "recovered"].groupby(keys)["recovery_ms"].agg(
        recoveries="size", recovery_median_ms="median", recovery_mean_ms="mean",
        recovery_max_ms="max")
    out = pd.concat([walks, drops, rec], axis=1).reset_index()
    out[["drops", "recoveries"]] = out[["drops", "recoveries"]].fillna(0).astype(int)
    out["drops_per_walk"] = out["drops"] / out["walks"]
    return out.round(1)


def inventory(df):
    g = df.groupby("source_file")
    inv = g.agg(
        phone=("phone", "first"), model=("model", "first"), android=("android", "first"),
        operator=("operator", "first"), mode=("mode", "first"), period=("period", "first"),
        repetition=("repetition", "first"), start=("timestamp", "min"), end=("timestamp", "max"),
        samples=("row_type", lambda x: (x == "sample").sum()),
        checkpoints_seen=("point_id", lambda x: int(x[x > 0].nunique())),
    ).reset_index()
    # Counterbalanced schedule: each session (day x period) walks both networks back to back.
    # order_in_session = 1 for the network walked first in that session, 2 for the second.
    inv["day"] = inv["start"].astype(str).str[:10]
    first = inv.groupby(["day", "period", "mode"])["start"].min().rename("walk_start").reset_index()
    first["order_in_session"] = first.groupby(["day", "period"])["walk_start"].rank(method="dense").astype(int)
    inv = inv.merge(first[["day", "period", "mode", "order_in_session"]], on=["day", "period", "mode"])
    return inv.sort_values(["day", "period", "order_in_session", "phone"])


def order_check(s, inv):
    """Does the network walked first in a session do better or worse than when walked second?"""
    m = s.merge(inv[["source_file", "day", "order_in_session"]], on="source_file")
    out = summarise(m, ["mode", "period", "order_in_session"])
    walks = m.groupby(["mode", "period", "order_in_session"])["day"].nunique().rename("sessions")
    return out.merge(walks.reset_index(), on=["mode", "period", "order_in_session"])


def server_crosscheck(df, server_log):
    srv = pd.read_csv(server_log)
    srv = srv[srv["path"] == "/file"].copy()
    srv["seq"] = pd.to_numeric(srv["seq"], errors="coerce")
    ph = df[(df.row_type == "sample") & df.download_mbps.notna()].copy()
    ph["seq"] = pd.to_numeric(ph["seq"], errors="coerce")
    m = ph.merge(srv, on=["run_id", "seq"], how="inner", suffixes=("", "_srv"))
    m["server_mbps"] = pd.to_numeric(m["server_mbps"], errors="coerce")
    m["ratio_phone_over_server"] = m["download_mbps"] / m["server_mbps"]
    return m[["run_id", "seq", "phone", "mode", "point_id", "download_mbps", "download_bytes",
              "download_ms", "bytes_sent", "duration_ms", "server_mbps", "ratio_phone_over_server"]]


def write_table(df, tables, name):
    df = df.copy()
    if SIMULATED:
        df.insert(0, "data_source", "SIMULATED")
    df.to_csv(os.path.join(tables, name), index=False)


# --------------------------------------------------------------------------- plots
def save(fig, out, name):
    fig.tight_layout()
    if SIMULATED:
        fig.text(0.5, 0.5, "SIMULATED DATA - NOT MEASURED", ha="center", va="center",
                 fontsize=30, color="grey", alpha=0.2, rotation=20, weight="bold")
    fig.savefig(os.path.join(out, name), dpi=150)
    plt.close(fig)


def checkpoint_ticks(ax, positions, fontsize=8):
    ax.set_xticks(positions, [f"{k}\n{v}" for k, v in CHECKPOINTS.items()], fontsize=fontsize)


def plot_overview(s, out):
    """Distribution of signal, latency and speed per network x period (all phones and points)."""
    conds = conditions(s)
    fig, axes = plt.subplots(1, 3, figsize=(13, 4.3))
    for ax, (col, title) in zip(axes, [("signal_dbm", "Signal (dBm)"),
                                       ("latency_ms", "Latency (ms, log scale)"),
                                       ("download_mbps", "Download speed (Mbps)")]):
        data = []
        for m, p in conds:
            d = s[(s["mode"] == m) & (s["period"] == p)][col].dropna().values
            data.append(d if len(d) else np.array([np.nan]))
        bp = ax.boxplot(data, patch_artist=True, showfliers=False, widths=0.55,
                        medianprops=dict(color=INK, linewidth=1.6),
                        whiskerprops=dict(color=INK2, linewidth=0.8),
                        capprops=dict(color=INK2, linewidth=0.8))
        for patch, c in zip(bp["boxes"], conds):
            patch.set_facecolor(to_rgba(cond_color(c), 0.35))
            patch.set_edgecolor(cond_color(c))
            patch.set_linewidth(1.2)
        ax.set_xticks(range(1, len(conds) + 1), [cond_label(*c, sep="\n") for c in conds])
        ax.set_title(title, loc="left")
        if col == "latency_ms":
            log_axis(ax)
        if col == "download_mbps":
            ax.set_ylim(bottom=0)
    fig.suptitle("Box = middle 50 % of samples, line = median, whiskers = 1.5 IQR "
                 "(all phones, all checkpoints)", x=0.01, ha="left", fontsize=8, color=INK2)
    save(fig, out, "overview_boxplots.png")


def plot_per_checkpoint(per_cp_all, out):
    conds = conditions(per_cp_all)
    x = np.arange(1, 9)
    slot = 0.8 / max(1, len(conds))
    for metric, label, kind in [("speed", "Download speed (Mbps)", "bar"),
                                ("latency", "Latency (ms)", "bar"),
                                ("signal", "Signal (dBm)", "dot")]:
        fig, ax = plt.subplots(figsize=(11, 4.8))
        for i, c in enumerate(conds):
            g = per_cp_all[(per_cp_all["mode"] == c[0]) & (per_cp_all["period"] == c[1])]
            g = g.set_index("point_id").reindex(x)
            xs = x + (i - (len(conds) - 1) / 2) * slot
            mean, std = g[f"{metric}_mean"].values, g[f"{metric}_std"].fillna(0).values
            if kind == "bar":
                ax.bar(xs, mean, slot * 0.86, color=cond_color(c), label=cond_label(*c), zorder=2)
                ax.errorbar(xs, mean, yerr=lower_upper(mean, std), fmt="none", ecolor=INK2,
                            elinewidth=0.8, capsize=2, zorder=3)
            else:   # dBm has no true zero: dots + error bars, not bars from 0
                ax.errorbar(xs, mean, yerr=std, fmt="o", color=cond_color(c), ms=6, mec="white",
                            mew=1, elinewidth=1.2, label=cond_label(*c), zorder=3)
        checkpoint_ticks(ax, x)
        ax.set_ylabel(label)
        if kind == "bar":
            ax.set_ylim(bottom=0)
        ax.set_title(f"{label} at each checkpoint (mean ± 1 SD, all phones)", loc="left", pad=26)
        ax.legend(loc="lower left", bbox_to_anchor=(0, 1.0), ncol=len(conds), handlelength=1.2)
        save(fig, out, f"per_checkpoint_{metric}.png")


def plot_scatter(s, out):
    for target, label in [("download_mbps", "Download speed (Mbps)"), ("latency_ms", "Latency (ms, log scale)")]:
        modes = ordered(s["mode"], MODE_ORDER)
        fig, axes = plt.subplots(1, len(modes), figsize=(5.8 * len(modes), 4.5), squeeze=False)
        for ax, mode in zip(axes[0], modes):
            g = s[s["mode"] == mode]
            for c in conditions(g):
                d = g[g["period"] == c[1]][["signal_dbm", target]].dropna()
                if d.empty:
                    continue
                r = d["signal_dbm"].corr(d[target]) if len(d) > 2 else np.nan
                ax.scatter(d["signal_dbm"], d[target], s=14, color=cond_color(c), alpha=0.55,
                           edgecolors="white", linewidths=0.4,
                           label=f"{PERIOD_NAMES.get(c[1], c[1])}:  r = {r:.2f}  (n = {len(d)})")
            ax.set_xlabel("Signal (dBm)")
            ax.set_ylabel(label)
            ax.set_title(MODE_NAMES.get(mode, mode), loc="left")
            ax.grid(True, axis="both")
            if target == "latency_ms":
                log_axis(ax)
            else:
                ax.set_ylim(bottom=0)
            ax.legend(loc="upper left", markerscale=1.6)
        save(fig, out, f"scatter_signal_vs_{target.split('_')[0]}.png")


def plot_phones(s, out):
    phones = ordered(s["phone"], PHONE_ORDER)
    conds = conditions(s)
    x = np.arange(len(conds))
    slot = 0.8 / max(1, len(phones))
    fig, (a_sig, a_spd) = plt.subplots(1, 2, figsize=(12.5, 4.5))
    for i, ph in enumerate(phones):
        xs = x + (i - (len(phones) - 1) / 2) * slot
        sub = [s[(s["mode"] == m) & (s["period"] == p) & (s["phone"] == ph)] for m, p in conds]
        sig_m = np.array([d["signal_dbm"].mean() for d in sub])
        sig_s = np.array([d["signal_dbm"].std() for d in sub])
        spd_m = np.array([d["download_mbps"].mean() for d in sub])
        spd_s = np.nan_to_num(np.array([d["download_mbps"].std() for d in sub]))
        a_sig.errorbar(xs, sig_m, yerr=sig_s, fmt="o", color=phone_color(ph), ms=6, mec="white",
                       mew=1, elinewidth=1.2, label=ph, zorder=3)
        a_spd.bar(xs, spd_m, slot * 0.86, color=phone_color(ph), label=ph, zorder=2)
        a_spd.errorbar(xs, spd_m, yerr=lower_upper(spd_m, spd_s), fmt="none", ecolor=INK2,
                       elinewidth=0.8, capsize=2, zorder=3)
    for ax in (a_sig, a_spd):
        ax.set_xticks(x, [cond_label(*c, sep="\n") for c in conds])
        ax.legend(title="Phone", loc="upper right" if ax is a_spd else "lower left")
    a_sig.set_title("Signal by phone (mean ± 1 SD)", loc="left")
    a_sig.set_ylabel("dBm")
    a_spd.set_title("Download speed by phone (mean ± 1 SD)", loc="left")
    a_spd.set_ylabel("Mbps")
    a_spd.set_ylim(bottom=0)
    save(fig, out, "phone_comparison.png")


def plot_heatmap(per_cp_all, weak, out):
    """Weak-spot map by checkpoint (GPS is unreliable indoors, so this is the primary map)."""
    conds = conditions(per_cp_all)
    vals = np.full((len(conds), 8), np.nan)
    for i, (m, p) in enumerate(conds):
        g = per_cp_all[(per_cp_all["mode"] == m) & (per_cp_all["period"] == p)].set_index("point_id")
        for j in range(1, 9):
            if j in g.index:
                vals[i, j - 1] = g.loc[j, "speed_median"]
    flagged = set(zip(weak["mode"], weak["period"], weak["point_id"].astype(int)))
    vmax = np.nanmax(vals)
    fig, ax = plt.subplots(figsize=(12, 0.7 * len(conds) + 2.3))
    im = ax.imshow(vals, aspect="auto", cmap=SEQ_CMAP, vmin=0, vmax=vmax)
    for i, c in enumerate(conds):
        for j in range(8):
            v = vals[i, j]
            if np.isnan(v):
                continue
            is_weak = (c[0], c[1], j + 1) in flagged
            ax.text(j, i, f"{v:.1f}" + ("\nweak spot" if is_weak else ""), ha="center", va="center",
                    fontsize=8, fontweight="bold" if is_weak else "normal",
                    color="white" if v > 0.55 * vmax else INK)
    checkpoint_ticks(ax, range(8))
    ax.set_yticks(range(len(conds)), [cond_label(*c) for c in conds])
    ax.set_xticks(np.arange(-0.5, 8, 1), minor=True)          # 2 px surface gap between cells
    ax.set_yticks(np.arange(-0.5, len(conds), 1), minor=True)
    ax.grid(False)
    ax.grid(which="minor", color="white", linewidth=2)
    ax.tick_params(which="both", length=0)
    for sp in ax.spines.values():
        sp.set_visible(False)
    cb = fig.colorbar(im, ax=ax, label="Median download speed (Mbps)")
    cb.outline.set_visible(False)
    ax.set_title("Weak-spot map along the route (median download speed; "
                 "'weak spot' = flagged in weak_spots.csv)", loc="left")
    save(fig, out, "weak_spot_heatmap.png")


def plot_gps_map(s, events, df, out):
    d = s.dropna(subset=["lat", "lon", "download_mbps"])
    d = d[d["loc_acc_m"] < 50]
    if d.empty:
        return
    lat0, lon0 = d["lat"].median(), d["lon"].median()
    kx, ky = 111320 * math.cos(math.radians(lat0)), 111320

    def xy(frame):
        return (frame["lon"] - lon0) * kx, (frame["lat"] - lat0) * ky

    taps = df[(df.row_type == "event") & (df.event == "checkpoint") & (df.loc_acc_m < 50)]
    cp_pos = taps.dropna(subset=["lat", "lon"]).groupby("point_id")[["lat", "lon"]].median()
    conds = conditions(d)
    cols = min(2, len(conds))
    rows = int(np.ceil(len(conds) / cols))
    fig, axes = plt.subplots(rows, cols, figsize=(6.2 * cols, 5.2 * rows), squeeze=False)
    for ax, c in zip(axes.flat, conds):
        g = d[(d["mode"] == c[0]) & (d["period"] == c[1])]
        gx, gy = xy(g)
        sc = ax.scatter(gx, gy, c=g["download_mbps"], cmap=SEQ_CMAP, s=14, vmin=0,
                        vmax=np.nanpercentile(g["download_mbps"], 95), edgecolors="white", linewidths=0.3)
        e = events[(events["mode"] == c[0]) & (events["period"] == c[1]) &
                   events["event"].isin(["default_lost", "default_switch"])].dropna(subset=["lat", "lon"])
        if not e.empty:
            ex, ey = xy(e)
            ax.scatter(ex, ey, marker="x", color=CRITICAL, s=48, linewidths=1.6, zorder=4)
        for pid, row in cp_pos.iterrows():
            cx, cy = xy(row)
            ax.text(cx, cy, str(int(pid)), ha="center", va="center", fontsize=8, fontweight="bold",
                    color=INK, zorder=5,
                    bbox=dict(boxstyle="circle,pad=0.25", fc="white", ec=AXIS, lw=0.8))
        ax.set_aspect("equal", adjustable="datalim")
        ax.grid(True, axis="both")
        ax.set_title(cond_label(*c), loc="left")
        ax.set_xlabel("metres east")
        ax.set_ylabel("metres north")
        cb = fig.colorbar(sc, ax=ax, label="Download speed (Mbps)", shrink=0.85)
        cb.outline.set_visible(False)
    for ax in list(axes.flat)[len(conds):]:
        ax.axis("off")
    fig.suptitle("Samples by GPS position (fixes better than 50 m); numbered circles = checkpoints",
                 x=0.01, ha="left", fontsize=8, color=INK2)
    drop_key = Line2D([], [], marker="x", color=CRITICAL, linestyle="none", markersize=7,
                      markeredgewidth=1.6, label="connection drop")
    fig.legend(handles=[drop_key], loc="upper right", fontsize=8)
    save(fig, out, "gps_map.png")


def plot_recovery(ev, s, out):
    rec = ev[ev.event == "recovered"].dropna(subset=["recovery_ms"])
    if rec.empty:
        return
    modes = ordered(rec["mode"], MODE_ORDER)
    phones = ordered(s["phone"], PHONE_ORDER)
    fig, axes = plt.subplots(1, len(modes), figsize=(5.4 * len(modes), 4.3), squeeze=False)
    jitter = np.random.default_rng(0)
    for ax, mode in zip(axes[0], modes):
        g = rec[rec["mode"] == mode]
        data = [g[g["phone"] == p]["recovery_ms"].values / 1000 for p in phones]
        pos = [i for i, d in enumerate(data, 1) if len(d)]
        if pos:
            ax.boxplot([data[i - 1] for i in pos], positions=pos, widths=0.45, showfliers=False,
                       medianprops=dict(color=INK, linewidth=1.6),
                       boxprops=dict(color=INK2, linewidth=0.8),
                       whiskerprops=dict(color=INK2, linewidth=0.8),
                       capprops=dict(color=INK2, linewidth=0.8))
        for i, (p, d) in enumerate(zip(phones, data), 1):
            ax.scatter(jitter.normal(i, 0.06, len(d)), d, s=30, color=phone_color(p),
                       edgecolors="white", linewidths=0.8, zorder=3)
        ax.set_xticks(range(1, len(phones) + 1),
                      [f"{p}\n{len(d)} recover{'y' if len(d) == 1 else 'ies'}" for p, d in zip(phones, data)])
        ax.set_xlim(0.4, len(phones) + 0.6)
        ax.set_ylim(bottom=0)
        ax.set_ylabel("Seconds until data loads again")
        ax.set_title(f"{MODE_NAMES.get(mode, mode)}: recovery after a drop", loc="left")
    save(fig, out, "recovery_time.png")


def plot_timeline(df, out):
    """One figure per walk: speed (top) and signal (bottom) on a shared time axis."""
    tl = os.path.join(out, "timelines")
    os.makedirs(tl, exist_ok=True)
    for f, g in df.groupby("source_file"):
        s = g[g.row_type == "sample"].sort_values("time")
        if s.empty:
            continue
        t0 = g["time"].min()
        ts = (s["time"] - t0).dt.total_seconds()
        fig, (a1, a2) = plt.subplots(2, 1, figsize=(11, 5.4), sharex=True)
        a1.plot(ts, s["download_mbps"], "-o", color=SLOT1, lw=1.2, ms=2.5)
        a1.set_ylabel("Download (Mbps)")
        a1.set_ylim(bottom=0)
        a2.plot(ts, s["signal_dbm"], "-o", color=SLOT1, lw=1.2, ms=2.5)
        a2.set_ylabel("Signal (dBm)")
        a2.set_xlabel("Seconds since run start (gaps = failed samples)")
        ev = g[g.row_type == "event"]
        for _, e in ev[ev.event == "checkpoint"].iterrows():
            x = (e["time"] - t0).total_seconds()
            for ax in (a1, a2):
                ax.axvline(x, color=AXIS, lw=0.8, zorder=1)
            a1.text(x, 1.01, f"P{int(e['point_id'])}", transform=a1.get_xaxis_transform(),
                    fontsize=7, color=INK2, ha="center", va="bottom")
        drops = ev[ev.event.isin(["default_lost", "default_switch"])]
        for k, (_, e) in enumerate(drops.iterrows()):
            x = (e["time"] - t0).total_seconds()
            for ax in (a1, a2):
                ax.axvline(x, color=CRITICAL, lw=1.2, zorder=2,
                           label="connection drop" if (k == 0 and ax is a1) else None)
        if len(drops):
            a1.legend(loc="upper right")
        meta = s.iloc[0]
        a1.set_title(f"{meta['phone']} · {cond_label(meta['mode'], meta['period'])} · "
                     f"repetition {meta['repetition']}", loc="left", pad=16)
        save(fig, tl, f.replace(".csv", ".png"))


# --------------------------------------------------------------------------- main
def main():
    global SIMULATED
    here = os.path.dirname(os.path.abspath(__file__))
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--raw", default=os.path.join(here, "..", "data", "raw"))
    ap.add_argument("--out", default=None, help="default: data/out (data/out_synthetic for simulated logs)")
    ap.add_argument("--server-log", default=None)
    ap.add_argument("--include-test", action="store_true", help="keep runs labelled period=test")
    args = ap.parse_args()

    df = load(args.raw)
    sim = df["run_id"].astype(str).str.startswith("SIM_")
    if sim.any() and not sim.all():
        raise SystemExit("Both SIMULATED (SIM_*) and measured logs are in --raw. "
                         "Keep them in separate folders and analyse them separately.")
    SIMULATED = bool(sim.all())
    if SIMULATED:
        print("*** SIMULATED DATA (from simulate_dataset.py): outputs are watermarked "
              "and must not be reported as measurements ***")
    out = args.out or os.path.join(here, "..", "data", "out_synthetic" if SIMULATED else "out")
    tables = os.path.join(out, "tables")
    plots = os.path.join(out, "plots")
    os.makedirs(tables, exist_ok=True)
    os.makedirs(plots, exist_ok=True)

    if not args.include_test:
        df = df[df["period"] != "test"]
        if df.empty:
            raise SystemExit("Only test runs found; use --include-test to analyse them.")

    inv = inventory(df)
    write_table(inv, tables, "run_inventory.csv")

    s = df[(df.row_type == "sample") & (df.point_id > 0)]
    write_table(order_check(s, inv), tables, "order_check.csv")
    write_table(summarise(s, ["mode", "period"]), tables, "overview_by_condition.csv")
    per_cp = summarise(s, ["mode", "period", "phone", "point_id", "checkpoint"])
    write_table(per_cp, tables, "summary_per_checkpoint.csv")
    per_cp_all = summarise(s, ["mode", "period", "point_id", "checkpoint"])
    write_table(per_cp_all, tables, "summary_all_phones.csv")
    write_table(summarise(s, ["mode", "period", "phone"]), tables, "phone_comparison.csv")

    pk = per_cp_all.pivot_table(index=["mode", "point_id", "checkpoint"], columns="period",
                                values=["speed_mean", "latency_mean"])
    if ("speed_mean", "peak") in pk.columns and ("speed_mean", "offpeak") in pk.columns:
        res = pd.DataFrame({
            "speed_offpeak": pk[("speed_mean", "offpeak")],
            "speed_peak": pk[("speed_mean", "peak")],
            "latency_offpeak": pk[("latency_mean", "offpeak")],
            "latency_peak": pk[("latency_mean", "peak")],
        })
        res["speed_change_pct"] = 100 * (res.speed_peak - res.speed_offpeak) / res.speed_offpeak
        res["latency_change_pct"] = 100 * (res.latency_peak - res.latency_offpeak) / res.latency_offpeak
        write_table(res.round(2).reset_index(), tables, "peak_vs_offpeak.csv")

    corr = correlations(s)
    write_table(corr, tables, "correlations.csv")
    weak = weak_spots(per_cp_all)
    write_table(weak, tables, "weak_spots.csv")
    ev = events_table(df)
    write_table(ev, tables, "events.csv")
    write_table(recovery_summary(df, ev), tables, "recovery_summary.csv")

    if args.server_log:
        write_table(server_crosscheck(df, args.server_log), tables, "server_crosscheck.csv")

    plot_overview(s, plots)
    plot_per_checkpoint(per_cp_all, plots)
    plot_scatter(s, plots)
    plot_phones(s, plots)
    plot_heatmap(per_cp_all, weak, plots)
    plot_gps_map(s, ev, df, plots)
    plot_recovery(ev, s, plots)
    plot_timeline(df, plots)

    rec = ev[ev.event == "recovered"]["recovery_ms"]
    print(f"\nCheckpoint summary rows: {len(per_cp)}; correlations: {len(corr)}; events: {len(ev)}")
    if not rec.empty:
        print(f"Recovery time: n={len(rec)}, median {rec.median():.0f} ms, max {rec.max():.0f} ms")
    print(f"Tables -> {os.path.abspath(tables)}\nPlots  -> {os.path.abspath(plots)}")


if __name__ == "__main__":
    main()
