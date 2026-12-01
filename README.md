# TwinTech NetProbe — Hostel Wi-Fi vs Cellular (CS4473, Option F)

Measurement prototype and analysis for the TwinTech project proposal.

```
android-app/      Kotlin Android app (Android Studio project)
probe-server/     probe_server.py: HEAD /ping + GET /file endpoint, logs every request
analysis/         analyze.py: tables, plots, correlations, weak spots, events
data/raw/         put the 36 CSV logs here (one folder per walk is fine)
data/out/         analysis output (generated)
```

## 1. Build the app

1. Install **Android Studio** (any 2024.2+ version).
2. *File → Open* → select the `android-app` folder. Let Gradle sync (it downloads Gradle 8.9,
   AGP 8.7.3, Kotlin 2.0.21). If asked to create the Gradle wrapper, accept.
3. On each phone: *Settings → About phone → Software information* → tap *Build number* 7 times,
   then enable *USB debugging* in *Developer options*.
4. Plug in the phone and press **Run**. Repeat for the S25 Ultra, A36 and A15.
   To share an APK instead: *Build → Build App Bundle(s)/APK(s) → Build APK(s)*.

Min Android version is 12 (API 31).

### What the app does

| Block (proposal diagram) | Code |
|---|---|
| Run controller: foreground service, sample every 5 s, mode, drop/switch events | `MeasurementService.kt`, `NetworkWatcher.kt` |
| Signal logger: Wi-Fi RSSI / link speed, cellular dBm / level / 4G-5G | `SignalReader.kt` |
| Location tagger: fused location + checkpoint button | `LocationTagger.kt`, checkpoint grid in `MainActivity.kt` |
| Network probe: 3 x HEAD (median ms), 1 MB GET (Mbps) | `NetworkProbe.kt` |
| CSV logger | `CsvLogger.kt`, row format in `Model.kt` |
| Live view | `MainActivity.kt`, `activity_main.xml` |

- **Wi-Fi only / Mobile only** binds every probe socket to that network
  (`ConnectivityManager.requestNetwork` + `Network.openConnection`). If that network is not
  there, the sample is logged with `error = no_wifi_network` instead of silently using the other
  radio. Still turn the other radio off, as the proposal says.
- **5G** is detected via `TelephonyDisplayInfo`, so 5G NSA is logged as `5G NSA`, not `4G`.
- **Recovery time:** after a `default_lost`, `default_switch` or `target_lost` event the service
  sends a HEAD every 250 ms until one succeeds and logs a `recovered` event with `recovery_ms`.
- **Checkpoint tap** writes an `event` row immediately (signal + location at that moment) and
  every following sample carries that `point_id` until the next tap.
- SSIDs are stored only as a 10-char SHA-256 hash.
- Logs are in `Android/data/com.twintech.netprobe/files/logs/`. Use **Share / back up CSV logs**
  (to Drive, email, Quick Share) after every walk.

## 2. Run the probe server (laptop)

```
cd probe-server
python probe_server.py --port 8080 --log server_log.csv
```

It prints the LAN URL (e.g. `http://192.168.1.23:8080`). Allow Python through Windows Firewall
on *private* networks when asked. On the phone, enter that URL and press **Test server connection**.

### Reaching the laptop over 4G/5G

A phone on cellular cannot reach a LAN address. Expose the port with a tunnel, e.g.
[cloudflared](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/do-more-with-tunnels/trycloudflare/):

```
cloudflared tunnel --url http://localhost:8080
```

and use the printed `https://….trycloudflare.com` URL in the app.

**Important for a fair comparison:** the proposal holds "same probe server" constant. Use the
**same public tunnel URL for both the Wi-Fi and the cellular walks**, so both networks take an
internet path to the same server. A LAN URL on Wi-Fi vs a tunnel on cellular would make Wi-Fi
look much better than it is. State the choice in the report. Keep the laptop on a wired or
stable connection that is not the hostel Wi-Fi under test, if possible.

## 3. Field procedure (one walk)

1. Phones: battery > 50 %, background apps closed, brightness fixed, same SIM operator.
2. In each app: phone label (`S25U` / `A36` / `A15`, auto-filled), mode, period
   (`Peak 20–23` / `Off-peak 10–12`), repetition number (1–3). Interval 5 s, download 1024 KB,
   every 1.
3. Turn the other radio off (Wi-Fi walk: mobile data off; cellular walk: Wi-Fi off).
4. Press **Start run** on all three phones, then tap checkpoint **1** on all three.
5. Walk the route at a steady pace; at each marked point tap its checkpoint on all three phones
   and wait about 30 s (≈ 6 samples) before moving on.
6. Press **Stop run**, then **Share / back up CSV logs**.

Data use: a 1 MB download every 5 s is about **12 MB per minute per phone**. A 20-minute
cellular walk is about 240 MB per phone (about 0.7 GB for three phones). If that is too much,
set *Download every N* to 2 and state it in the report.

### Walk schedule (counterbalanced)

Each day has one off-peak and one peak session. In each session walk the route on **both**
networks back to back, and swap the order between sessions and days, so neither network is
always walked first. Repetition = day.

| Day | 10:00–12:00 | 20:00–23:00 | Repetition |
|---|---|---|---|
| 1 | Wi-Fi → cellular | cellular → Wi-Fi | 1 |
| 2 | cellular → Wi-Fi | Wi-Fi → cellular | 2 |
| 3 | Wi-Fi → cellular | cellular → Wi-Fi | 3 |

`analyze.py` adds `day` and `order_in_session` to `run_inventory.csv` and writes
`order_check.csv` (each network walked 1st vs 2nd) to show whether the order mattered.

## 4. CSV format

One row per sample (`row_type=sample`) or event (`row_type=event`). Main columns:

| column | meaning |
|---|---|
| `timestamp`, `epoch_ms` | phone time |
| `event`, `event_detail` | `checkpoint`, `default_lost`, `default_switch`, `target_lost`, `target_up`, `recovered`, `recovery_timeout`, `manual_mark`, `run_start`, `run_stop` |
| `seq` | sample number (matches the server log `seq`) |
| `run_id`, `phone`, `model`, `android`, `operator`, `mode`, `period`, `repetition` | run metadata |
| `point_id`, `point_name` | current checkpoint (0 = before first tap) |
| `network_type` | network the probe went through: `WIFI`, `CELLULAR`, `NONE` |
| `cell_gen` | `4G`, `4G+`, `5G NSA`, `5G SA`, … |
| `signal_dbm` | RSSI if `network_type=WIFI`, otherwise the cellular dBm |
| `wifi_rssi_dbm`, `wifi_link_mbps`, `wifi_freq_mhz`, `wifi_std`, `ssid_hash` | Wi-Fi |
| `cell_dbm`, `cell_level`, `lte_rsrp`, `lte_rsrq`, `lte_sinr`, `nr_ss_rsrp`, `nr_ss_sinr` | cellular |
| `latency_ms`, `latency_1..3_ms` | median and the three HEAD times |
| `download_mbps`, `download_bytes`, `download_ms`, `ttfb_ms` | speed probe |
| `lat`, `lon`, `loc_acc_m`, `loc_age_s` | location |
| `recovery_ms` | on `recovered` rows |
| `sample_ms`, `error` | how long the sample took; failure reason |

## 5. Analysis

```
cd analysis
pip install -r requirements.txt
python analyze.py --raw ../data/raw --out ../data/out --server-log ../probe-server/server_log.csv
```

Runs labelled `test` are skipped unless `--include-test` is given. Outputs (section 5 of the
proposal): per-checkpoint mean/std tables for each network × period × phone, peak vs off-peak
change, signal vs latency/speed correlations and scatter plots, phone comparison, weak-spot
heatmap + GPS map, drop/switch event list with recovery time, a timeline per walk, a run
inventory to confirm all 36 files are present, and a phone-vs-server speed cross-check.
Every chart has a CSV table with the same numbers (the table view for the report).

### Report

```
python make_report.py --in ../data/out
```

builds `data/out/report/report.pdf` (two-column A4, ~4 pages) from the analysis tables and
plots; every number and the expectation check (E1–E6) is computed from the data. Run on
`../data/out_synthetic` it builds `report_DRY_RUN.pdf`, bannered and watermarked as simulated,
for checking layout only. With `--approved-simulation` (simulated data the lecturer
allowed) it builds `report_SIMULATED.pdf`: no banner, and the text states the data is simulated.

### Simulated dataset (for testing only)

`data/synthetic/` holds a **simulated** 36-file dataset in the app's exact format, so the
pipeline, tables and figure layout can be tried before the real walks:

```
python simulate_dataset.py
python analyze.py --raw ../data/synthetic/walks --server-log ../data/synthetic/server_log_SIM.csv
```

Its outputs go to `data/out_synthetic/`, every chart is labelled "Simulated data", and `analyze.py` refuses to mix simulated and real logs. The simulation is built
from the proposal's own expectations, so it cannot test them: report only the real walks.
See `data/synthetic/README.md`.

## 6. Measurement notes for the report

- Latency is HTTP HEAD round-trip time on a kept-alive connection; the first of the three may
  include TCP/TLS set-up, which is why the median is used.
- Speed is `bytes × 8 / total request time` (includes the time to first byte). `ttfb_ms` is
  logged separately if you want body-only throughput.
- The server's `server_mbps` is the time to hand the bytes to the OS socket buffer, so it is
  only a loose cross-check; byte counts and `seq` matching are the solid part.
- Indoor GPS is often 10–50 m off; checkpoint IDs are the ground truth for location, and the
  GPS map only uses fixes with accuracy < 50 m.
- Samples overrun the 5 s interval when the 1 MB download is slow; the next sample then starts
  immediately (no catch-up burst). `sample_ms` shows this.
