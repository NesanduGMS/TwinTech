#!/usr/bin/env python3
"""
TwinTech probe server for the NetProbe Android app (CS4473, Option F).

Endpoints
  HEAD/GET /ping            empty 200 response, used for latency (3 x HEAD per sample)
  GET      /file?bytes=N    N bytes of random data (default 1 MiB, max 20 MiB), used for speed
  GET      /health          small JSON, for a quick browser check

Every request is appended to a CSV log (ground truth for cross-checking the phone's speed):
  server_time, epoch_ms, client_ip, method, path, status, bytes_sent, duration_ms,
  server_mbps, phone, run_id, seq

Usage
  python probe_server.py                 # port 8080, log to server_log.csv
  python probe_server.py --port 9000 --log logs/server_log.csv

Standard library only (Python 3.8+).
"""
import argparse
import csv
import json
import os
import socket
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

DEFAULT_BYTES = 1024 * 1024
MAX_BYTES = 20 * 1024 * 1024
CHUNK = 64 * 1024

# Random (incompressible) payload, generated once and reused.
PAYLOAD = os.urandom(MAX_BYTES)

LOG_FIELDS = [
    "server_time", "epoch_ms", "client_ip", "method", "path", "status", "bytes_sent",
    "duration_ms", "server_mbps", "phone", "run_id", "seq",
]


class CsvLog:
    def __init__(self, path):
        self.path = path
        self.lock = threading.Lock()
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        new = not os.path.exists(path) or os.path.getsize(path) == 0
        self.f = open(path, "a", newline="", encoding="utf-8")
        self.w = csv.writer(self.f)
        if new:
            self.w.writerow(LOG_FIELDS)
            self.f.flush()

    def write(self, row):
        with self.lock:
            self.w.writerow([row.get(k, "") for k in LOG_FIELDS])
            self.f.flush()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"  # keep-alive, so 3 HEADs can reuse one connection
    server_version = "TwinTechProbe/1.0"
    log = None  # set in main()
    verbose = False

    # ---- helpers
    def _common_headers(self, length, ctype="application/octet-stream"):
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
        self.send_header("Pragma", "no-cache")

    def _record(self, status, sent, t0):
        dur_ms = (time.perf_counter() - t0) * 1000
        mbps = (sent * 8 / (dur_ms / 1000) / 1e6) if sent > 0 and dur_ms > 0 else ""
        now = time.time()
        row = {
            "server_time": datetime.fromtimestamp(now).isoformat(timespec="milliseconds"),
            "epoch_ms": int(now * 1000),
            "client_ip": self.client_address[0],
            "method": self.command,
            "path": urlparse(self.path).path,
            "status": status,
            "bytes_sent": sent,
            "duration_ms": f"{dur_ms:.1f}",
            "server_mbps": f"{mbps:.3f}" if mbps != "" else "",
            "phone": self.headers.get("X-Phone", ""),
            "run_id": self.headers.get("X-Run", ""),
            "seq": self.headers.get("X-Seq", ""),
        }
        self.log.write(row)
        if self.verbose or row["path"] == "/file":
            print(f"{row['server_time']}  {row['phone'] or row['client_ip']:<12} {self.command:<4} "
                  f"{row['path']:<6} {sent:>9} B  {row['duration_ms']:>8} ms  "
                  f"{row['server_mbps'] or '':>8} Mbps", flush=True)

    # ---- routes
    def do_HEAD(self):
        t0 = time.perf_counter()
        path = urlparse(self.path).path
        status = 200 if path in ("/ping", "/health", "/file", "/") else 404
        self.send_response(status)
        self._common_headers(0)
        self.end_headers()
        self._record(status, 0, t0)

    def do_GET(self):
        t0 = time.perf_counter()
        url = urlparse(self.path)
        if url.path == "/ping":
            self.send_response(200)
            self._common_headers(0)
            self.end_headers()
            self._record(200, 0, t0)
        elif url.path == "/file":
            qs = parse_qs(url.query)
            try:
                n = int(qs.get("bytes", [DEFAULT_BYTES])[0])
            except ValueError:
                n = DEFAULT_BYTES
            n = max(0, min(n, MAX_BYTES))
            self.send_response(200)
            self._common_headers(n)
            self.end_headers()
            sent = 0
            try:
                view = memoryview(PAYLOAD)
                while sent < n:
                    k = min(CHUNK, n - sent)
                    self.wfile.write(view[sent:sent + k])
                    sent += k
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, socket.timeout):
                self.close_connection = True
            self._record(200 if sent == n else 499, sent, t0)
        elif url.path in ("/health", "/"):
            body = json.dumps({"ok": True, "server": "TwinTechProbe", "time": time.time()}).encode()
            self.send_response(200)
            self._common_headers(len(body), "application/json")
            self.end_headers()
            self.wfile.write(body)
            self._record(200, len(body), t0)
        else:
            self.send_response(404)
            self._common_headers(0)
            self.end_headers()
            self._record(404, 0, t0)

    def log_message(self, fmt, *args):  # silence default stderr access log
        pass


def local_ips():
    ips = set()
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))  # no packets sent; picks the outgoing interface
        ips.add(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.add(info[4][0])
    except OSError:
        pass
    return sorted(ip for ip in ips if not ip.startswith("127."))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--log", default="server_log.csv")
    ap.add_argument("--verbose", action="store_true", help="also print /ping requests")
    args = ap.parse_args()

    Handler.log = CsvLog(args.log)
    Handler.verbose = args.verbose
    httpd = ThreadingHTTPServer((args.host, args.port), Handler)
    httpd.daemon_threads = True

    print(f"TwinTech probe server on port {args.port}; logging to {os.path.abspath(args.log)}")
    for ip in local_ips():
        print(f"  LAN URL for the app:  http://{ip}:{args.port}")
    print("  For cellular runs expose this port publicly (see README) and use that URL on both networks.")
    print("Ctrl+C to stop.\n")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
