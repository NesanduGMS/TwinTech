#!/usr/bin/env python3
"""
SIMULATED NetProbe dataset for the TwinTech hostel study (CS4473, Option F).

Produces the same files the real study produces:
  - 36 walk logs = 2 networks x 2 periods x 3 repetitions x 3 phones, in the exact CSV
    format the Android app writes (same 46 columns, events, checkpoints, errors)
  - server_log_SIM.csv in the probe server's format (for the speed cross-check)
  - walks follow the counterbalanced 3-day schedule in SCHEDULE below (both networks in
    each session, order swapped between sessions and days; repetition = day)

Use it to test analyze.py and to lay out the report's tables and figures before the
real walks are done.

THIS IS SIMULATED DATA, NOT MEASUREMENTS.
  - every file name and run_id starts with "SIM_" and operator is "SIMULATED"
  - analyze.py detects this: it watermarks every plot, adds data_source=SIMULATED to every
    table, writes to data/out_synthetic and refuses to mix simulated and measured logs
  - the model below is built from the proposal's own expectations (Wi-Fi fast near APs but
    congested at night, cellular steadier, budget phone weaker), so results computed from it
    cannot confirm or reject those expectations. Only the real walks can.

Usage
  python simulate_dataset.py                       # -> ../data/synthetic   (seed 4473)
  python simulate_dataset.py --seed 7 --out DIR
"""
import argparse
import csv
import math
import os
from datetime import datetime, timedelta, timezone

import numpy as np

TZ = timezone(timedelta(hours=5, minutes=30))          # Sri Lanka time
ORIGIN = (6.79560, 79.90080)                           # placeholder hostel position (lat, lon)
INTERVAL_S = 5.0
FILE_BYTES = 1024 * 1024
DEADLINE_S = 20.0

# Column order written by the app (Model.kt, SampleRow.HEADER)
HEADER = [
    "timestamp", "epoch_ms", "row_type", "event", "event_detail", "seq",
    "run_id", "phone", "model", "android", "operator", "mode", "period", "repetition",
    "point_id", "point_name",
    "network_type", "cell_gen", "signal_dbm",
    "wifi_rssi_dbm", "wifi_link_mbps", "wifi_freq_mhz", "wifi_std", "ssid_hash",
    "cell_dbm", "cell_level", "lte_rsrp", "lte_rsrq", "lte_sinr", "nr_ss_rsrp", "nr_ss_sinr",
    "latency_ms", "latency_1_ms", "latency_2_ms", "latency_3_ms",
    "download_mbps", "download_bytes", "download_ms", "ttfb_ms",
    "lat", "lon", "loc_acc_m", "loc_age_s",
    "recovery_ms", "sample_ms", "error",
]
SERVER_FIELDS = [
    "server_time", "epoch_ms", "client_ip", "method", "path", "status", "bytes_sent",
    "duration_ms", "server_mbps", "phone", "run_id", "seq",
]

# ----------------------------------------------------------------------------- route model
# id: name, east (m), north (m), Wi-Fi RSSI on 5 GHz seen by the S25U (dBm),
#     LTE RSRP seen by the S25U (dBm), how crowded the nearest AP is at peak, 5 GHz / 2.4 GHz channel
CHECKPOINTS = {
    1: ("Our room",          0.0,  0.0, -55, -99,  1.0, 5180, 2437),
    2: ("Corridor middle",  12.0,  0.0, -47, -101, 1.0, 5180, 2437),
    3: ("Corridor end",     30.0,  0.0, -71, -95,  1.0, 5180, 2437),
    4: ("Stairwell",        34.0,  5.0, -82, -105, 1.0, 5745, 2462),
    5: ("Room other floor", 20.0,  3.0, -63, -92,  1.0, 5745, 2462),
    6: ("Common room",      10.0, 16.0, -56, -107, 1.4, 5220, 2412),
    7: ("Hostel entrance",   0.0, 22.0, -73, -94,  1.0, 5220, 2412),
    8: ("Outside ~30 m",     0.0, 52.0, -88, -86,  1.0, 5220, 2412),
}
WALK_S = {1: 15, 2: 20, 3: 10, 4: 35, 5: 45, 6: 20, 7: 35}   # walking time to the next checkpoint
DWELL_S = 45                                                  # time spent at each checkpoint
VIA_STAIRS = {(4, 5), (5, 6)}                                 # walks that pass through the stairwell

# Wi-Fi PHY rates (Mbps) by MCS, as Android reports link speed
HE_2SS_80 = [72, 144, 216, 288, 432, 576, 648, 720, 864, 960, 1080, 1201]
HE_2SS_20 = [17, 34, 51, 68, 103, 137, 154, 172, 206, 229, 258, 286]
VHT_1SS_80 = [29, 58, 87, 117, 175, 234, 263, 292, 351, 390]
HT_1SS_20 = [7, 13, 19, 26, 39, 52, 58, 65]

PHONES = {
    # wifi_db / cell_db: receive offset vs the flagship; *_factor: modem throughput vs flagship
    "S25U": dict(model="SM-S938B", android="16", wifi_db=0.0, cell_db=0.0,
                 std5="11ax", std24="11ax", rates5=HE_2SS_80, rates24=HE_2SS_20,
                 nr_prob=0.85, lte_factor=1.0, nr_factor=1.0,
                 drop_mult=1.0, recover_mult=1.0, overhead_ms=12),
    "A36": dict(model="SM-A366B", android="16", wifi_db=-2.5, cell_db=-2.5,
                std5="11ax", std24="11ax", rates5=HE_2SS_80, rates24=HE_2SS_20,
                nr_prob=0.70, lte_factor=0.9, nr_factor=0.85,
                drop_mult=1.5, recover_mult=1.3, overhead_ms=20),
    "A15": dict(model="SM-A156E", android="15", wifi_db=-5.5, cell_db=-5.0,
                std5="11ac", std24="11n", rates5=VHT_1SS_80, rates24=HT_1SS_20,
                nr_prob=0.45, lte_factor=0.75, nr_factor=0.6,
                drop_mult=2.2, recover_mult=1.8, overhead_ms=35),
}
SSID_HASH = "5f1c0a9e3b"   # hash of a made-up SSID


def sigmoid(x):
    return 1.0 / (1.0 + math.exp(-x))


def lerp(a, b, f):
    return a + (b - a) * f


def ar1(rng, n, sd, rho):
    """Time-correlated noise (1 value per second)."""
    x = np.empty(n)
    x[0] = rng.normal(0, sd)
    e = rng.normal(0, sd * math.sqrt(1 - rho * rho), n)
    for i in range(1, n):
        x[i] = rho * x[i - 1] + e[i]
    return x


def slow_start_s(nbytes, cap_mbps, rtt_s):
    """Time to deliver nbytes over TCP starting from a 10-segment window."""
    rate = max(cap_mbps, 0.05) * 1e6 / 8
    bdp = rate * rtt_s
    cwnd, sent, t = 14600.0, 0.0, 0.0
    while sent < nbytes:
        if cwnd >= bdp:
            return t + (nbytes - sent) / rate
        burst = min(cwnd, nbytes - sent)
        sent += burst
        t += rtt_s if sent < nbytes else max(rtt_s / 2, burst / rate)
        cwnd *= 2
    return t


# ----------------------------------------------------------------------------- one walk
class Walk:
    """Route timing and the radio environment shared by the three phones on one walk."""

    def __init__(self, rng, mode, period, rep, start_dt):
        self.rng, self.mode, self.period, self.rep = rng, mode, period, rep
        self.peak = period == "peak"
        self.start_dt = start_dt

        # schedule relative to arrival at checkpoint 1 (t = 0)
        t, self.sched = 0.0, []
        for cp in range(1, 9):
            dwell = DWELL_S + rng.uniform(-5, 8)
            self.sched.append((cp, t, t + dwell))
            t += dwell
            if cp < 8:
                t += WALK_S[cp] * rng.uniform(0.85, 1.25)
        self.route_end = t

        # day-to-day conditions
        self.wifi_day_db = rng.normal(0, 1.0) - (1.0 if self.peak else 0.0)
        if self.peak:
            self.share_med = rng.uniform(4.0, 14.0)      # Mbps per user on the shared uplink
            self.share_sigma = 0.45                      # (varies a lot from night to night)
            self.bloat_med = rng.uniform(0.04, 0.16)     # s of queueing delay (bufferbloat)
            self.lte_share = rng.uniform(0.35, 0.55)
            self.nr_share = rng.uniform(0.32, 0.55)
            self.cell_extra = rng.uniform(0.004, 0.015)
            self.sinr_penalty = 1.5
        else:
            self.share_med = rng.uniform(55, 95)
            self.share_sigma = 0.25
            self.bloat_med = 0.0
            self.lte_share = rng.uniform(0.45, 0.65)
            self.nr_share = rng.uniform(0.40, 0.65)
            self.cell_extra = 0.0
            self.sinr_penalty = 0.0

        # shared fading: the phones are carried together, so they see the same environment
        self.t0 = -40.0
        self.n = int(self.route_end - self.t0) + 120
        self.env_wifi = ar1(rng, self.n, 2.5, 0.85)
        self.env_cell = ar1(rng, self.n, 2.0, 0.90)

    def k(self, t):
        return min(self.n - 1, max(0, int(t - self.t0)))

    def where(self, t):
        """(from_cp, to_cp, fraction walked); fraction 0 means standing at from_cp."""
        if t <= 0:
            return 1, 1, 0.0
        for i, (cp, ta, tl) in enumerate(self.sched):
            if t < ta:
                prev_cp, _, prev_tl = self.sched[i - 1]
                return prev_cp, cp, (t - prev_tl) / (ta - prev_tl)
            if t <= tl:
                return cp, cp, 0.0
        return 8, 8, 0.0

    def base(self, t):
        a, b, f = self.where(t)
        ca, cb = CHECKPOINTS[a], CHECKPOINTS[b]
        wifi = lerp(ca[3], cb[3], f)
        cell = lerp(ca[4], cb[4], f)
        if (a, b) in VIA_STAIRS:
            wifi -= 6 * math.sin(math.pi * f)
            cell -= 3 * math.sin(math.pi * f)
        east, north = lerp(ca[1], cb[1], f), lerp(ca[2], cb[2], f)
        near = a if f < 0.5 else b
        indoor = not (a == 8 or (a == 7 and b == 8 and f > 0.3))
        dwell_cp = a if f == 0.0 else None
        return dict(wifi=wifi, cell=cell, east=east, north=north, near=near,
                    indoor=indoor, dwell_cp=dwell_cp)


# ----------------------------------------------------------------------------- one phone
class PhoneRun:
    def __init__(self, walk, label, spec, rng):
        self.w, self.label, self.p, self.rng = walk, label, spec, rng
        self.start = -rng.uniform(12, 28)
        self.stop = walk.route_end + rng.uniform(1, 6)
        self.taps = {cp: ta + rng.uniform(0.5, 3.0) for cp, ta, _ in walk.sched}
        self.fade_wifi = ar1(rng, walk.n, 2.0, 0.7)
        self.fade_cell = ar1(rng, walk.n, 1.5, 0.8)
        self.visit_wifi = {cp: rng.normal(0, 1.5) for cp in CHECKPOINTS}
        self.visit_cell = {cp: rng.normal(0, 1.0) for cp in CHECKPOINTS}
        self.gps_e = ar1(rng, walk.n, 1.0, 0.95)
        self.gps_n = ar1(rng, walk.n, 1.0, 0.95)
        self.first_fix = self.start + rng.uniform(3, 10)
        self.clock_offset = rng.uniform(-0.3, 0.3)   # laptop clock vs phone clock (s)
        self.gen_by_visit = {}
        stamp_dt = walk.start_dt + timedelta(seconds=self.start)
        self.stamp = stamp_dt.strftime("%Y%m%d_%H%M%S")
        self.run_id = f"SIM_{label}_{self.stamp}"
        self._simulate_link()

    # --- radio values at time t
    def rssi5(self, t):
        b = self.w.base(t)
        v = b["wifi"] + self.p["wifi_db"] + self.w.wifi_day_db
        v += self.w.env_wifi[self.w.k(t)] + self.fade_wifi[self.w.k(t)]
        if b["dwell_cp"]:
            v += self.visit_wifi[b["dwell_cp"]]
        return v

    def rsrp(self, t):
        b = self.w.base(t)
        v = b["cell"] + self.p["cell_db"]
        v += self.w.env_cell[self.w.k(t)] + self.fade_cell[self.w.k(t)]
        if b["dwell_cp"]:
            v += self.visit_cell[b["dwell_cp"]]
        return v

    def band(self, t):
        return self.bands[self.w.k(t)]

    def wifi_rssi(self, t):
        r = self.rssi5(t)
        return r if self.band(t) == 5 else r + 6

    def gen(self, t, rsrp):
        """4G / 4G+ / 5G NSA, decided once per stretch of the route (no flicker every sample)."""
        a, b, f = self.w.where(t)
        key = (a, b)
        if key not in self.gen_by_visit:
            r = self.rng.random()
            if rsrp > -103 and r < self.p["nr_prob"]:
                self.gen_by_visit[key] = "5G NSA"
            else:
                self.gen_by_visit[key] = "4G+" if self.rng.random() < 0.3 else "4G"
        return self.gen_by_visit[key]

    # --- connectivity: drops, reconnects, recovery (1 s steps)
    def _simulate_link(self):
        w, rng, p = self.w, self.rng, self.p
        self.bands = np.full(w.n, 5)
        band = 5
        for k in range(w.n):
            r = self.rssi5(w.t0 + k)
            if band == 5 and r < -75:
                band = 24
            elif band == 24 and r > -69:
                band = 5
            self.bands[k] = band

        wifi = w.mode == "wifi"
        self.outages = []      # (t_drop, t_reconnect or None)
        self.recoveries = []   # (t_first_drop, t_recovered)
        up, t_drop, chain_start, pending = True, None, None, None   # pending = (t_rc, t_ok)
        t = self.start + 1.0
        while t < self.stop:
            q = self.wifi_rssi(t) if wifi else self.rsrp(t)
            if pending and t >= pending[1]:
                self.recoveries.append((chain_start, pending[1]))
                chain_start, pending = None, None
            if up:
                if wifi:
                    pd_ = 0.03 * p["drop_mult"] * sigmoid((-q - 86) / 1.5)
                else:
                    pd_ = 0.006 * p["drop_mult"] * sigmoid((-q - 113) / 2)
                if rng.random() < pd_:
                    up, t_drop = False, t + rng.uniform(0, 1)
                    if chain_start is None:
                        chain_start = t_drop
                    pending = None
            else:
                ok = (q > -83) if wifi else (q > -114)
                min_down = 2.5 if wifi else 1.0
                p_back = (0.45 if wifi else 0.6) / p["recover_mult"]
                if t - t_drop >= min_down and ok and rng.random() < p_back:
                    t_rc = t + rng.uniform(0, 1)
                    self.outages.append((t_drop, t_rc))
                    warm = (rng.uniform(0.3, 1.5) if wifi else rng.uniform(0.2, 0.8)) * p["recover_mult"]
                    pending = (t_rc, t_rc + warm + rng.uniform(0, 0.25) + 0.05)
                    up = True
            t += 1.0
        if not up:
            self.outages.append((t_drop, None))
        if pending and pending[1] < self.stop:
            self.recoveries.append((chain_start, pending[1]))

    def link_state(self, t):
        """'up', 'down' (no network) or 'warming' (network back, data not flowing yet)."""
        for td, tr in self.outages:
            if t >= td and (tr is None or t < tr):
                return "down"
        for (td, tr) in self.outages:
            if tr is not None and tr <= t:
                for c0, ok in self.recoveries:
                    if c0 <= td and tr <= ok and t < ok:
                        return "warming"
        return "up"

    def point_at(self, t):
        pid = 0
        for cp, tt in self.taps.items():
            if t >= tt:
                pid = cp
        return pid


# ----------------------------------------------------------------------------- rows
def fmt(v, d):
    return "" if v is None else f"{v:.{d}f}"


def iso(walk, t):
    dt = walk.start_dt + timedelta(seconds=t)
    return dt.isoformat(timespec="milliseconds"), int(dt.timestamp() * 1000)


def snapshot(pr, t, row_type):
    """Metadata + signal + location, like MeasurementService.snapshot()."""
    w, p, rng = pr.w, pr.p, pr.rng
    ts, ms = iso(w, t)
    pid = pr.point_at(t)
    row = dict.fromkeys(HEADER, "")
    row.update(timestamp=ts, epoch_ms=ms, row_type=row_type, run_id=pr.run_id, phone=pr.label,
               model=p["model"], android=p["android"], operator="SIMULATED", mode=w.mode,
               period=w.period, repetition=w.rep, point_id=pid,
               point_name=CHECKPOINTS[pid][0] if pid else "none")

    state = pr.link_state(t)
    b = w.base(t)

    # Wi-Fi radio is off on cellular walks; on Wi-Fi walks it is reported while associated
    if w.mode == "wifi" and state != "down":
        rssi = int(round(pr.wifi_rssi(t)))
        band = pr.band(t)
        rates = p["rates5"] if band == 5 else p["rates24"]
        snr = rssi + 95
        mcs = int(np.clip((snr - 5) / 3 + rng.integers(-1, 2), 0, len(rates) - 1))
        row.update(wifi_rssi_dbm=rssi, wifi_link_mbps=rates[mcs],
                   wifi_freq_mhz=CHECKPOINTS[b["near"]][6 if band == 5 else 7],
                   wifi_std=p["std5"] if band == 5 else p["std24"], ssid_hash=SSID_HASH)

    # cellular is always camped (mobile data off on Wi-Fi walks only stops data, not the radio)
    lte = pr.rsrp(t)
    gen = pr.gen(t, lte)
    lte_i = int(round(lte))
    sinr = float(np.clip(0.6 * (lte + 112) + rng.normal(0, 2.5) - w.sinr_penalty, -6, 28))
    rsrq = int(np.clip(round(-10 - 0.15 * (-lte - 95) - w.sinr_penalty + rng.normal(0, 1.2)), -19, -4))
    level = 4 if lte >= -85 else 3 if lte >= -95 else 2 if lte >= -105 else 1 if lte >= -115 else 0
    row.update(lte_rsrp=lte_i, lte_rsrq=rsrq, lte_sinr=int(round(sinr)), cell_level=level, cell_gen=gen)
    if gen == "5G NSA":
        nr = int(round(lte - 4 + rng.normal(0, 2)))
        nr_sinr = int(round(np.clip(0.6 * (nr + 112) + rng.normal(0, 3) - w.sinr_penalty, -5, 30)))
        row.update(nr_ss_rsrp=nr, nr_ss_sinr=nr_sinr, cell_dbm=nr)
    else:
        row.update(cell_dbm=lte_i)

    # location (fused provider; indoor fixes are poor)
    if t >= pr.first_fix:
        k = w.k(t)
        sd = 10.0 if b["indoor"] else 3.0
        e = b["east"] + pr.gps_e[k] * sd
        n = b["north"] + pr.gps_n[k] * sd
        lat = ORIGIN[0] + n / 111320.0
        lon = ORIGIN[1] + e / (111320.0 * math.cos(math.radians(ORIGIN[0])))
        acc = rng.uniform(14, 35) if b["indoor"] else rng.uniform(4, 9)
        row.update(lat=fmt(lat, 7), lon=fmt(lon, 7), loc_acc_m=fmt(acc, 1),
                   loc_age_s=fmt(rng.uniform(0.1, 2.0), 1))
    return row, state


def probe(pr, t, row, state, seq, server_rows):
    """3 x HEAD + 1 MiB GET, like NetProbe; returns sample duration in seconds."""
    w, p, rng = pr.w, pr.p, pr.rng
    wifi = w.mode == "wifi"
    if state == "down":
        row["network_type"] = "NONE"
        row["error"] = f"no_{w.mode}_network"
        return rng.uniform(0.004, 0.02)
    row["network_type"] = "WIFI" if wifi else "CELLULAR"
    row["signal_dbm"] = row["wifi_rssi_dbm"] if wifi else row["cell_dbm"]

    if state == "warming":   # interface is back but traffic does not flow yet
        row["error"] = "ConnectException: Network is unreachable; dl:ConnectException: Network is unreachable"
        return rng.uniform(0.3, 0.9)

    b = w.base(t)
    crowd = CHECKPOINTS[b["near"]][5] if w.peak else 1.0
    if wifi:
        q = float(row["wifi_rssi_dbm"])
        link = float(row["wifi_link_mbps"])
        phy_cap = link * 0.5 * (0.6 if w.peak else 1.0)
        share = w.share_med * rng.lognormal(0, w.share_sigma) / crowd
        cap = min(phy_cap, share)

        def rtt_access():
            r = 0.010 * rng.lognormal(0, 0.3)
            r += max(0.0, -70 - q) * 0.002 * rng.lognormal(0, 0.5)
            if w.peak:
                r += w.bloat_med * crowd * rng.lognormal(0, 0.55)
            return r
        p_timeout = 0.3 * sigmoid((-q - 82) / 2) + (0.01 if w.peak else 0.0)
        stall_lam = 1.5 * sigmoid((-q - 80) / 2.5) + (0.3 if w.peak else 0.0)
    else:
        q = float(row["lte_rsrp"])
        gen = row["cell_gen"]
        lte_sinr = float(row["lte_sinr"])
        lte_cap = 20 * 0.75 * math.log2(1 + 10 ** (lte_sinr / 10)) * w.lte_share * p["lte_factor"]
        if gen == "4G+":
            lte_cap *= 1.6
        cap = lte_cap
        if gen == "5G NSA":
            nr_sinr = float(row["nr_ss_sinr"])
            cap = 0.3 * lte_cap + 100 * 0.6 * math.log2(1 + 10 ** (nr_sinr / 10)) * w.nr_share * p["nr_factor"]
        cap *= rng.lognormal(0, 0.2)
        base_rtt = {"5G NSA": 0.020, "4G+": 0.028}.get(gen, 0.030)

        def rtt_access():
            r = base_rtt * rng.lognormal(0, 0.3)
            r += max(0.0, -105 - q) * 0.0025 * rng.lognormal(0, 0.5)
            if w.peak:
                r += w.cell_extra * rng.lognormal(0, 0.5)
            return r
        p_timeout = 0.25 * sigmoid((-q - 113) / 2)
        stall_lam = 1.0 * sigmoid((-q - 110) / 2.5)

    def tunnel():
        return 0.018 * rng.lognormal(0, 0.15)

    # 3 x HEAD; the first opens a new TCP + TLS connection through the tunnel
    elapsed = 0.0
    heads = []
    for i in range(3):
        if rng.random() < p_timeout:
            heads.append(None)
            elapsed += 3.0
            continue
        ra = rtt_access()
        v = ra + tunnel() + 0.001 + (2 * ra if i == 0 else 0.0)
        heads.append(v * 1000)
        elapsed += v
        server_rows.append(dict(t=t + elapsed - ra / 2, method="HEAD", path="/ping", status=200,
                                bytes_sent=0, duration_ms=rng.uniform(0.1, 0.4), mbps=None, seq=seq))
    ok = sorted(h for h in heads if h is not None)
    row.update(latency_1_ms=fmt(heads[0], 1), latency_2_ms=fmt(heads[1], 1), latency_3_ms=fmt(heads[2], 1))
    errors = []
    if ok:
        med = ok[len(ok) // 2] if len(ok) % 2 else (ok[0] + ok[1]) / 2
        row["latency_ms"] = fmt(med, 1)
    else:
        errors.append("SocketTimeoutException: timeout")

    # 1 MiB download on the kept-alive connection
    if not ok and rng.random() < 0.7:
        dl_t = rng.uniform(5.0, 8.0)
        row.update(download_bytes=0, download_ms=int(dl_t * 1000))
        errors.append("dl:SocketTimeoutException: Read timed out")
        elapsed += dl_t
    else:
        ra = rtt_access()
        ttfb = ra + tunnel() + 0.002
        transfer = slow_start_s(FILE_BYTES, cap, ra)
        transfer += sum(rng.uniform(0.2, 1.0) for _ in range(rng.poisson(stall_lam)))
        total = ttfb + transfer
        got, status = FILE_BYTES, 200
        if total > DEADLINE_S:
            got = int(FILE_BYTES * (DEADLINE_S - ttfb) / transfer)
            total = DEADLINE_S + rng.uniform(0.0, 0.3)
            errors.append("dl:deadline_partial")
            status = 499
        row.update(download_bytes=got, download_ms=int(total * 1000), ttfb_ms=int(ttfb * 1000),
                   download_mbps=fmt(got * 8 / total / 1e6, 3))
        elapsed += total
        sent = FILE_BYTES if status == 200 else min(FILE_BYTES, got + int(rng.uniform(2e5, 4e5)))
        dur = transfer * rng.uniform(0.35, 0.85)
        server_rows.append(dict(t=t + elapsed - ra / 2, method="GET", path="/file", status=status,
                                bytes_sent=sent, duration_ms=dur * 1000,
                                mbps=sent * 8 / dur / 1e6, seq=seq))
    if errors:
        row["error"] = "; ".join(errors)
    return elapsed + p["overhead_ms"] / 1000 * rng.uniform(0.7, 1.5)


def event_row(pr, t, event, detail, network_type, recovery_ms=None):
    row, _ = snapshot(pr, t, "event")
    row.update(event=event, event_detail=detail, network_type=network_type)
    if network_type == "WIFI":
        row["signal_dbm"] = row["wifi_rssi_dbm"]
    elif network_type == "CELLULAR":
        row["signal_dbm"] = row["cell_dbm"]
    if recovery_ms is not None:
        row["recovery_ms"] = int(recovery_ms)
    return row


def simulate_phone(pr, server_rows):
    """Returns rows in the order the app writes them (write time), like the real log."""
    w, rng = pr.w, pr.rng
    transport = "WIFI" if w.mode == "wifi" else "CELLULAR"
    out = []   # (write_time, row)

    out.append((pr.start, event_row(pr, pr.start, "run_start",
                                    "server=SIMULATED interval=5s dl=1024KB every 1", transport)))
    for cp, tt in pr.taps.items():
        out.append((tt, event_row(pr, tt, "checkpoint", f"{cp} {CHECKPOINTS[cp][0]}", transport)))
    for td, tr in pr.outages:
        out.append((td, event_row(pr, td, "default_lost", transport, "NONE")))
        t2 = td + rng.uniform(0.005, 0.05)
        out.append((t2, event_row(pr, t2, "target_lost", w.mode, "NONE")))
        if tr is not None:
            out.append((tr, event_row(pr, tr, "target_up", w.mode, transport)))
            t3 = tr + rng.uniform(0.005, 0.05)
            out.append((t3, event_row(pr, t3, "default_up", transport, transport)))
    for c0, ok in pr.recoveries:
        out.append((ok, event_row(pr, ok, "recovered", f"default_lost {transport}", transport,
                                  (ok - c0) * 1000)))
        server_rows.append(dict(t=ok, method="HEAD", path="/ping", status=200, bytes_sent=0,
                                duration_ms=rng.uniform(0.1, 0.4), mbps=None, seq=-1))
    # occasional manual marks (made on the flagship only)
    if pr.label == "S25U":
        if w.peak and rng.random() < 0.6:
            cp, ta, tl = w.sched[5]
            tm = rng.uniform(ta + 5, tl - 5)
            out.append((tm, event_row(pr, tm, "manual_mark", "crowd in common room", transport)))
        if rng.random() < 0.3:
            cp, ta, tl = w.sched[3]
            tm = rng.uniform(ta + 5, tl - 5)
            out.append((tm, event_row(pr, tm, "manual_mark", "stairwell door closed", transport)))

    # sample loop: one sample every 5 s; a slow sample delays the next one (no catch-up burst)
    t, nxt, seq = pr.start + 0.05, pr.start + 0.05, 0
    while t < pr.stop:
        seq += 1
        row, state = snapshot(pr, t, "sample")
        row["seq"] = seq
        dur = probe(pr, t, row, state, seq, server_rows)
        row["sample_ms"] = int(dur * 1000)
        if t + dur < pr.stop:
            out.append((t + dur, row))
        nxt += INTERVAL_S
        t_end = t + dur
        if nxt > t_end:
            t = nxt
        else:
            t = nxt = t_end

    out.sort(key=lambda x: x[0])
    rows = [r for write_t, r in out if write_t <= pr.stop]
    rows.append(event_row(pr, pr.stop, "run_stop", f"rows={len(rows) + 1}", transport))
    return rows


# ----------------------------------------------------------------------------- main
# Counterbalanced field schedule: every day has one off-peak and one peak session, each
# session walks the route on BOTH networks back to back, and the order is swapped between
# sessions and between days, so neither network is always measured first (or later, when
# the hostel is getting busier). Repetition = day.
#
#   Day | 10:00-12:00 (off-peak) | 20:00-23:00 (peak) | Repetition
#    1  | Wi-Fi -> cellular      | cellular -> Wi-Fi  | 1
#    2  | cellular -> Wi-Fi      | Wi-Fi -> cellular  | 2
#    3  | Wi-Fi -> cellular      | cellular -> Wi-Fi  | 3
SCHEDULE = [
    # (repetition, day of Nov 2026, off-peak order, peak order)
    (1, 23, ("wifi", "cellular"), ("cellular", "wifi")),
    (2, 24, ("cellular", "wifi"), ("wifi", "cellular")),
    (3, 25, ("wifi", "cellular"), ("cellular", "wifi")),
]
SESSIONS = {
    # period: (window start h, first walk starts within this many minutes, window end h)
    "offpeak": (10, (5, 30), 12),
    "peak": (20, (5, 40), 23),
}
SWITCH_GAP_MIN = (8, 18)   # minutes between walks: switch radios, re-test server, walk back to room 1


def walk_plan():
    """12 walks over 3 days: [(mode, period, rep, order, session_start_dt, first_start_min)]."""
    plan = []
    for rep, day, off_order, peak_order in SCHEDULE:
        d = datetime(2026, 11, day, tzinfo=TZ)
        for period, order in (("offpeak", off_order), ("peak", peak_order)):
            h0, first_window, _ = SESSIONS[period]
            for i, mode in enumerate(order):
                plan.append(dict(mode=mode, period=period, rep=rep, order=i + 1,
                                 session=d.replace(hour=h0), first_window=first_window))
    return plan


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default=os.path.join(here, "..", "data", "synthetic"))
    ap.add_argument("--seed", type=int, default=4473)
    args = ap.parse_args()
    rng = np.random.default_rng(args.seed)

    walks_dir = os.path.join(args.out, "walks")
    os.makedirs(walks_dir, exist_ok=True)
    for f in os.listdir(walks_dir):          # regenerate cleanly
        if f.startswith("SIM_") and f.endswith(".csv"):
            os.remove(os.path.join(walks_dir, f))

    server = []
    n_rows = n_files = 0
    prev_end = None
    for wp in walk_plan():
        mode, period, rep = wp["mode"], wp["period"], wp["rep"]
        if wp["order"] == 1:
            lo, hi = wp["first_window"]
            start = wp["session"] + timedelta(minutes=float(rng.uniform(lo, hi)))
        else:   # second walk of the session starts after the first one ends
            start = prev_end + timedelta(minutes=float(rng.uniform(*SWITCH_GAP_MIN)))
        walk = Walk(rng, mode, period, rep, start)
        prev_end = start + timedelta(seconds=walk.route_end + 30)
        _, _, h_end = SESSIONS[period]
        if prev_end > wp["session"].replace(hour=h_end):
            raise SystemExit(f"walk {mode} {period} r{rep} would end after {h_end}:00")
        for label, spec in PHONES.items():
            pr = PhoneRun(walk, label, spec, rng)
            srv = []
            rows = simulate_phone(pr, srv)
            for s in srv:
                s.update(phone=label, run_id=pr.run_id, offset=pr.clock_offset, walk=walk)
            server += srv
            name = f"SIM_{label}_{mode}_{period}_r{rep}_{pr.stamp}.csv"
            with open(os.path.join(walks_dir, name), "w", newline="", encoding="utf-8") as f:
                wr = csv.DictWriter(f, fieldnames=HEADER, lineterminator="\n")
                wr.writeheader()
                wr.writerows(rows)
            n_rows += len(rows)
            n_files += 1

    # probe-server log (cloudflared forwards from localhost, hence 127.0.0.1)
    srv_rows = []
    for s in server:
        dt = s["walk"].start_dt + timedelta(seconds=s["t"] + s["offset"])
        srv_rows.append(dict(
            server_time=dt.replace(tzinfo=None).isoformat(timespec="milliseconds"),
            epoch_ms=int(dt.timestamp() * 1000), client_ip="127.0.0.1", method=s["method"],
            path=s["path"], status=s["status"], bytes_sent=s["bytes_sent"],
            duration_ms=f"{s['duration_ms']:.1f}",
            server_mbps="" if s["mbps"] is None else f"{s['mbps']:.3f}",
            phone=s["phone"], run_id=s["run_id"], seq=s["seq"]))
    srv_rows.sort(key=lambda r: r["epoch_ms"])
    with open(os.path.join(args.out, "server_log_SIM.csv"), "w", newline="", encoding="utf-8") as f:
        wr = csv.DictWriter(f, fieldnames=SERVER_FIELDS, lineterminator="\n")
        wr.writeheader()
        wr.writerows(srv_rows)

    print(f"SIMULATED dataset: {n_files} walk files, {n_rows} rows, {len(srv_rows)} server log rows")
    print(f"  -> {os.path.abspath(args.out)}")


if __name__ == "__main__":
    main()
