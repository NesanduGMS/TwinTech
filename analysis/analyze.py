#!/usr/bin/env python3
"""
Offline analysis for the TwinTech hostel Wi-Fi vs cellular study (CS4473, Option F).

Reads every NetProbe CSV in --raw and writes to --out:
  tables/summary_per_checkpoint.csv      mean / std / n of signal, latency, speed per
                                         mode x period x phone x checkpoint
  tables/summary_all_phones.csv          same, phones pooled
  tables/correlations.csv                Pearson + Spearman: signal vs latency, signal vs speed
  tables/phone_comparison.csv            per phone x mode x period
  tables/peak_vs_offpeak.csv             slowdown of peak vs off-peak per checkpoint
  tables/weak_spots.csv                  checkpoints flagged weak
  tables/events.csv                      drops / switches / recoveries with place and time
  tables/run_inventory.csv               one line per log file (walk), to check 36 files
  tables/server_crosscheck.csv           (with --server-log) phone vs server speed per download
  plots/*.png

Usage
  python analyze.py --raw ../data/raw --out ../data/out [--server-log ../probe-server/server_log.csv]
"""
import argparse
import glob
import os

import numpy as np
import pandas as pd
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

CHECKPOINTS = {
    1: "Our room", 2: "Corridor middle", 3: "Corridor end", 4: "Stairwell",
    5: "Room other floor", 6: "Common room", 7: "Hostel entrance", 8: "Outside ~30 m",
}
PHONE_ORDER = ["S25U", "A36", "A15"]
PERIOD_ORDER = ["offpeak", "peak", "test"]
MODE_ORDER = ["wifi", "cellular", "auto"]

# Weak-spot thresholds (stated in the report; change here if you justify other values)
WEAK_WIFI_DBM = -75
WEAK_CELL_DBM = -105
WEAK_SPEED_FRACTION = 0.5   # speed below 50% of that condition's route median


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
    for c in ["signal_dbm", "latency_ms", "download_mbps", "wifi_rssi_dbm", "cell_dbm", "recovery_ms"]:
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
                reasons.append(f"signal {r.signal_mean:.0f} < {thr} dBm")
            if pd.notna(r.speed_median) and pd.notna(route_median) and \
                    r.speed_median < WEAK_SPEED_FRACTION * route_median:
                reasons.append(f"speed {r.speed_median:.1f} < {WEAK_SPEED_FRACTION:.0%} of route median")
            if r.fail_rate >= 0.2:
                reasons.append(f"{r.fail_rate:.0%} samples failed")
            if reasons:
                rows.append({"mode": mode, "period": period, "point_id": r.point_id,
                             "checkpoint": r.checkpoint, "reasons": "; ".join(reasons)})
    return pd.DataFrame(rows)


def events_table(df):
    ev = df[(df.row_type == "event") & (~df.event.isin(["checkpoint", "run_start", "run_stop"]))]
    cols = ["timestamp", "phone", "mode", "period", "repetition", "point_id", "checkpoint",
            "event", "event_detail", "recovery_ms", "network_type", "signal_dbm", "lat", "lon",
            "source_file"]
    return ev[cols].sort_values(["source_file", "timestamp"])


def inventory(df):
    g = df.groupby("source_file")
    inv = g.agg(
        phone=("phone", "first"), model=("model", "first"), android=("android", "first"),
        operator=("operator", "first"), mode=("mode", "first"), period=("period", "first"),
        repetition=("repetition", "first"), start=("timestamp", "min"), end=("timestamp", "max"),
        samples=("row_type", lambda x: (x == "sample").sum()),
        checkpoints_seen=("point_id", lambda x: int(x[x > 0].nunique())),
    ).reset_index()
    return inv.sort_values(["mode", "period", "repetition", "phone"])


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


# --------------------------------------------------------------------------- plots
def save(fig, out, name):
    fig.tight_layout()
    fig.savefig(os.path.join(out, name), dpi=150)
    plt.close(fig)


def plot_per_checkpoint(per_cp_all, out):
    for metric, label in [("speed_mean", "Download speed (Mbps)"),
                          ("latency_mean", "Latency (ms)"),
                          ("signal_mean", "Signal (dBm)")]:
        fig, ax = plt.subplots(figsize=(10, 4.5))
        conds = per_cp_all.groupby(["mode", "period"])
        width = 0.8 / max(1, conds.ngroups)
        x = np.arange(1, 9)
        for i, ((mode, period), g) in enumerate(conds):
            g = g.set_index("point_id").reindex(x)
            std = g[metric.replace("_mean", "_std")]
            ax.bar(x + (i - (conds.ngroups - 1) / 2) * width, g[metric], width,
                   yerr=std, capsize=2, label=f"{mode} / {period}")
        ax.set_xticks(x, [f"{k}\n{v}" for k, v in CHECKPOINTS.items()], fontsize=8)
        ax.set_ylabel(label)
        ax.set_title(f"{label} per checkpoint (mean ± std, all phones)")
        ax.legend(fontsize=8)
        ax.grid(axis="y", alpha=0.3)
        save(fig, out, f"per_checkpoint_{metric.split('_')[0]}.png")


def plot_scatter(s, corr, out):
    for target, label in [("download_mbps", "Download speed (Mbps)"), ("latency_ms", "Latency (ms)")]:
        modes = ordered(s["mode"], MODE_ORDER)
        fig, axes = plt.subplots(1, len(modes), figsize=(5.5 * len(modes), 4.5), squeeze=False)
        for ax, mode in zip(axes[0], modes):
            g = s[s["mode"] == mode]
            for period in ordered(g["period"], PERIOD_ORDER):
                d = g[g["period"] == period][["signal_dbm", target]].dropna()
                if d.empty:
                    continue
                r = d["signal_dbm"].corr(d[target]) if len(d) > 2 else np.nan
                ax.scatter(d["signal_dbm"], d[target], s=10, alpha=0.5,
                           label=f"{period} (r={r:.2f}, n={len(d)})")
            ax.set_xlabel("Signal (dBm)")
            ax.set_ylabel(label)
            ax.set_title(mode)
            ax.grid(alpha=0.3)
            ax.legend(fontsize=8)
        save(fig, out, f"scatter_signal_vs_{target.split('_')[0]}.png")


def plot_phones(s, out):
    phones = ordered(s["phone"], PHONE_ORDER)
    conds = list(s.groupby(["mode", "period"]).groups.keys())
    fig, axes = plt.subplots(1, 2, figsize=(12, 4.5))
    for ax, (metric, label) in zip(axes, [("signal_dbm", "Signal (dBm)"), ("download_mbps", "Speed (Mbps)")]):
        width = 0.8 / max(1, len(phones))
        x = np.arange(len(conds))
        for i, ph in enumerate(phones):
            vals = [s[(s["mode"] == m) & (s["period"] == p) & (s["phone"] == ph)][metric].mean()
                    for m, p in conds]
            ax.bar(x + (i - (len(phones) - 1) / 2) * width, vals, width, label=ph)
        ax.set_xticks(x, [f"{m}\n{p}" for m, p in conds])
        ax.set_ylabel(label)
        ax.grid(axis="y", alpha=0.3)
        ax.legend()
    axes[0].set_title("Mean signal by phone")
    axes[1].set_title("Mean download speed by phone")
    save(fig, out, "phone_comparison.png")


def plot_heatmap(per_cp_all, out):
    """Weak-spot map by checkpoint (GPS is unreliable indoors, so this is the primary map)."""
    pv = per_cp_all.pivot_table(index=["mode", "period"], columns="point_id", values="speed_median")
    pv = pv.reindex(columns=range(1, 9))
    fig, ax = plt.subplots(figsize=(12, 0.6 * len(pv) + 2.0))
    im = ax.imshow(pv.values, aspect="auto", cmap="RdYlGn")
    ax.set_xticks(range(8), [f"{k}\n" + v.replace(" ", "\n", 1) for k, v in CHECKPOINTS.items()], fontsize=8)
    ax.set_yticks(range(len(pv)), [f"{m} / {p}" for m, p in pv.index])
    for i in range(pv.shape[0]):
        for j in range(pv.shape[1]):
            v = pv.values[i, j]
            if not np.isnan(v):
                ax.text(j, i, f"{v:.1f}", ha="center", va="center", fontsize=8)
    fig.colorbar(im, ax=ax, label="Median speed (Mbps)")
    ax.set_title("Weak-spot map along the route (median download speed)")
    save(fig, out, "weak_spot_heatmap.png")


def plot_gps_map(s, events, out):
    d = s.dropna(subset=["lat", "lon", "download_mbps"])
    d = d[pd.to_numeric(d["loc_acc_m"], errors="coerce") < 50]
    if d.empty:
        return
    conds = list(d.groupby(["mode", "period"]).groups.keys())
    cols = min(2, len(conds))
    rows = int(np.ceil(len(conds) / cols))
    fig, axes = plt.subplots(rows, cols, figsize=(6 * cols, 5 * rows), squeeze=False)
    for ax, (m, p) in zip(axes.flat, conds):
        g = d[(d["mode"] == m) & (d["period"] == p)]
        sc = ax.scatter(g["lon"], g["lat"], c=g["download_mbps"], cmap="RdYlGn", s=18)
        e = events[(events["mode"] == m) & (events["period"] == p) &
                   events["event"].isin(["default_lost", "target_lost", "default_switch"])]
        ax.scatter(e["lon"], e["lat"], marker="x", c="k", s=40, label="drop / switch")
        ax.set_title(f"{m} / {p}")
        ax.ticklabel_format(useOffset=False)
        ax.tick_params(labelsize=7)
        fig.colorbar(sc, ax=ax, label="Mbps")
        ax.legend(fontsize=8)
    for ax in list(axes.flat)[len(conds):]:
        ax.axis("off")
    save(fig, out, "gps_map.png")


def plot_timeline(df, out):
    """One panel per walk: speed and signal over time, with checkpoints and events marked."""
    tl = os.path.join(out, "timelines")
    os.makedirs(tl, exist_ok=True)
    for f, g in df.groupby("source_file"):
        s = g[g.row_type == "sample"]
        if s.empty:
            continue
        t0 = g["time"].min()
        fig, ax1 = plt.subplots(figsize=(11, 3.8))
        ts = (s["time"] - t0).dt.total_seconds()
        ax1.plot(ts, s["download_mbps"], ".-", color="tab:green", label="Mbps")
        ax1.set_ylabel("Mbps", color="tab:green")
        ax2 = ax1.twinx()
        ax2.plot(ts, s["signal_dbm"], ".-", color="tab:blue", alpha=0.6, label="dBm")
        ax2.set_ylabel("dBm", color="tab:blue")
        for _, e in g[g.row_type == "event"].iterrows():
            x = (e["time"] - t0).total_seconds()
            if e["event"] == "checkpoint":
                ax1.axvline(x, color="grey", ls=":", lw=1)
                ax1.text(x, ax1.get_ylim()[1], f"P{int(e['point_id'])}", fontsize=7, va="top")
            elif e["event"] in ("default_lost", "target_lost", "default_switch"):
                ax1.axvline(x, color="red", lw=1)
        ax1.set_xlabel("Seconds since start")
        ax1.set_title(f, fontsize=9)
        save(fig, tl, f.replace(".csv", ".png"))


# --------------------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--raw", default=os.path.join(os.path.dirname(__file__), "..", "data", "raw"))
    ap.add_argument("--out", default=os.path.join(os.path.dirname(__file__), "..", "data", "out"))
    ap.add_argument("--server-log", default=None)
    ap.add_argument("--include-test", action="store_true", help="keep runs labelled period=test")
    args = ap.parse_args()

    tables = os.path.join(args.out, "tables")
    plots = os.path.join(args.out, "plots")
    os.makedirs(tables, exist_ok=True)
    os.makedirs(plots, exist_ok=True)

    df = load(args.raw)
    if not args.include_test:
        df = df[df["period"] != "test"]
        if df.empty:
            raise SystemExit("Only test runs found; use --include-test to analyse them.")

    inventory(df).to_csv(os.path.join(tables, "run_inventory.csv"), index=False)

    s = df[(df.row_type == "sample") & (df.point_id > 0)]
    keys = ["mode", "period", "phone", "point_id", "checkpoint"]
    per_cp = summarise(s, keys)
    per_cp.to_csv(os.path.join(tables, "summary_per_checkpoint.csv"), index=False)
    per_cp_all = summarise(s, ["mode", "period", "point_id", "checkpoint"])
    per_cp_all.to_csv(os.path.join(tables, "summary_all_phones.csv"), index=False)
    summarise(s, ["mode", "period", "phone"]).to_csv(os.path.join(tables, "phone_comparison.csv"), index=False)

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
        res.round(2).reset_index().to_csv(os.path.join(tables, "peak_vs_offpeak.csv"), index=False)

    corr = correlations(s)
    corr.to_csv(os.path.join(tables, "correlations.csv"), index=False)
    weak_spots(per_cp_all).to_csv(os.path.join(tables, "weak_spots.csv"), index=False)
    ev = events_table(df)
    ev.to_csv(os.path.join(tables, "events.csv"), index=False)

    if args.server_log:
        server_crosscheck(df, args.server_log).to_csv(
            os.path.join(tables, "server_crosscheck.csv"), index=False)

    plot_per_checkpoint(per_cp_all, plots)
    plot_scatter(s, corr, plots)
    plot_phones(s, plots)
    plot_heatmap(per_cp_all, plots)
    plot_gps_map(s, ev, plots)
    plot_timeline(df, plots)

    rec = ev[ev.event == "recovered"]["recovery_ms"]
    print(f"\nCheckpoint summary rows: {len(per_cp)}; correlations: {len(corr)}; events: {len(ev)}")
    if not rec.empty:
        print(f"Recovery time: n={len(rec)}, median {rec.median():.0f} ms, max {rec.max():.0f} ms")
    print(f"Tables -> {os.path.abspath(tables)}\nPlots  -> {os.path.abspath(plots)}")


if __name__ == "__main__":
    main()
