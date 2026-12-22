r"""Edge-cloud experiment without the node: round trip to a cloud broker.

Plays readings in the message-contract format to a cloud stack
(cloud/docker-compose.yml) and waits for its answers, one reading at a
time (stop-and-wait), so each round trip is clean:

    reading --> broker --> service.py --> cloud_decision (one per model)
                                     \--> twin (last, marks "all answered")

For every reading and model it records the round trip seen by the sender
(ms, includes the network both ways and all models' inference), the
model's own inference time on the server (infer_us) and the decision.

Data: a synthetic pot (default) that dries with VPD on a daily cycle and
is watered when it gets dry, so after 288 readings (24 h of 5-min steps)
the models have a full buffer and start forecasting. Or a recorded log
with --csv (internship columns: soil_vwc, air_temp, air_humidity,
soil_temp optional), played row by row.

Run the same data against two servers (e.g. the Mac's local Docker and the
cloud VM) with different --node names, then compare:

  python tools/cloud_rtt.py run --host localhost --port 1884 --node rtt-local --out data/rtt_local.csv
  python tools/cloud_rtt.py run --host <VM-IP> --node rtt-vm --out data/rtt_vm.csv
  python tools/cloud_rtt.py compare data/rtt_local.csv data/rtt_vm.csv

The password is read from MQTT_PASSWORD (or --password).
"""
import argparse
import csv
import json
import math
import os
import random
import statistics
import sys
import threading
import time
from datetime import datetime, timedelta, timezone

import paho.mqtt.client as mqtt


def vpd(t, rh):
    es = 0.6108 * math.exp(17.27 * t / (t + 237.3))
    return round(es * (1 - rh / 100.0), 3)


def synthetic(n, seed=1, fc=62.0, dry=42.0):
    """Daily-cycle climate; the pot dries with VPD and is watered below `dry`."""
    rnd = random.Random(seed)
    vwc = fc
    for i in range(n):
        hour = (i * 5 / 60.0) % 24
        day = math.sin((hour - 9) / 24 * 2 * math.pi)          # warmest ~15:00
        t = 24 + 6 * day + rnd.gauss(0, 0.2)
        rh = 62 - 17 * day + rnd.gauss(0, 0.8)
        v = vpd(t, rh)
        vwc -= 0.03 * v + 0.01
        if vwc < dry:
            vwc = fc
        yield {"vwc": round(vwc + rnd.gauss(0, 0.02), 2), "soil_t": round(t - 2, 2),
               "air_t": round(t, 2), "rh": round(rh, 2), "vpd": v}


def from_csv(path, n):
    with open(path, newline="") as f:
        for i, row in enumerate(csv.DictReader(f)):
            if i >= n:
                return
            try:
                t, rh = float(row["air_temp"]), float(row["air_humidity"])
                yield {"vwc": float(row["soil_vwc"]),
                       "soil_t": float(row["soil_temp"]) if row.get("soil_temp") else None,
                       "air_t": t, "rh": rh, "vpd": vpd(t, rh)}
            except (KeyError, ValueError):
                continue


def run(args):
    password = args.password or os.environ.get("MQTT_PASSWORD")
    if args.user and not password:
        sys.exit("set MQTT_PASSWORD (or --password)")

    lock = threading.Lock()
    pending = {}                    # seq -> {"t0": perf, "rows": [], "done": Event}
    connected = threading.Event()

    def on_connect(client, userdata, flags, reason_code, properties=None):
        if reason_code != 0:
            print(f"connect failed: {reason_code}")
            return
        client.subscribe([(f"sagriot/{args.node}/cloud_decision", 1),
                          (f"sagriot/{args.node}/twin", 1)])
        connected.set()

    def on_message(client, userdata, msg):
        t1 = time.perf_counter()
        try:
            m = json.loads(msg.payload)
        except ValueError:
            return
        seq = m.get("seq")
        with lock:
            p = pending.get(seq)
            if p is None:
                return                  # retained twin from an earlier run, or late
            if msg.topic.endswith("/twin"):
                p["done"].set()
                return
            p["rows"].append({
                "seq": seq, "model": m.get("model"),
                "rtt_ms": round((t1 - p["t0"]) * 1000, 2),
                "infer_us": m.get("infer_us"), "now": m.get("now"), "warn": m.get("warn"),
                "t_cross_min": m.get("t_cross_min"), "vwc_pred_3h": m.get("vwc_pred_3h"),
            })

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"{args.node}-{os.getpid()}")
    if args.user:
        client.username_pw_set(args.user, password)
    client.on_connect = on_connect
    client.on_message = on_message
    client.connect(args.host, args.port, keepalive=30)
    client.loop_start()
    if not connected.wait(10):
        sys.exit(f"no connection to {args.host}:{args.port}")

    data = from_csv(args.csv, args.count) if args.csv else synthetic(args.count)
    start = datetime.now(timezone.utc) - timedelta(minutes=5 * args.count)
    rows, timeouts = [], 0
    t_run = time.perf_counter()
    for seq, s in enumerate(data):
        reading = {"v": 1, "node": args.node, "seq": seq,
                   "ts": (start + timedelta(minutes=5 * seq)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                   "vwc": s["vwc"], "soil_t": s["soil_t"], "ec": None,
                   "air_t": s["air_t"], "rh": s["rh"], "vpd": s["vpd"],
                   "batt_mv": None, "err": 0, "t_send_ms": int(time.time() * 1000)}
        p = {"t0": time.perf_counter(), "rows": [], "done": threading.Event()}
        with lock:
            pending[seq] = p
        client.publish(f"sagriot/{args.node}/reading", json.dumps(reading), qos=1)
        if not p["done"].wait(args.timeout):
            timeouts += 1
        with lock:
            rows.extend(p["rows"])
            del pending[seq]
        if seq % 50 == 0:
            print(f"seq {seq}: {len(p['rows'])} decisions"
                  + (f", {p['rows'][0]['rtt_ms']} ms" if p["rows"] else ", no answer"))
        if args.period:
            time.sleep(args.period)
    elapsed = time.perf_counter() - t_run
    client.loop_stop()
    client.disconnect()

    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    fields = ["seq", "model", "rtt_ms", "infer_us", "now", "warn", "t_cross_min", "vwc_pred_3h"]
    with open(args.out, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)
    print(f"\n{args.host}:{args.port}  node {args.node}  {seq + 1} readings in {elapsed:.0f} s, "
          f"{timeouts} without an answer in {args.timeout} s  ->  {args.out}")
    summarize(rows)


def pct(xs, q):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(q * (len(xs) - 1))))]


def summarize(rows):
    """Per model. rtt/infer over all readings and over those with a forecast
    (the extra models only forecast once 288 readings fill the 24 h buffer)."""
    print(f"\n{'model':10s} {'n':>5s} {'rtt med':>8s} {'p95':>7s} {'max':>8s} | "
          f"{'forecasts':>9s} {'rtt med':>8s} {'p95':>7s} {'infer med':>9s} {'infer p95':>9s}")
    for model in sorted({r["model"] for r in rows}):
        rs = [r for r in rows if r["model"] == model]
        rtt = [float(r["rtt_ms"]) for r in rs]
        fr = [r for r in rs if r["vwc_pred_3h"] not in (None, "", "None")]
        frtt = [float(r["rtt_ms"]) for r in fr]
        inf = [float(r["infer_us"]) / 1000 for r in fr if r["infer_us"] not in (None, "")]
        line = (f"{model:10s} {len(rs):5d} {statistics.median(rtt):6.1f}ms {pct(rtt, .95):5.0f}ms "
                f"{max(rtt):6.0f}ms | {len(fr):9d} ")
        if frtt:
            line += f"{statistics.median(frtt):6.1f}ms {pct(frtt, .95):5.0f}ms "
        else:
            line += f"{'-':>8s} {'-':>7s} "
        line += (f"{statistics.median(inf):7.2f}ms {pct(inf, .95):7.2f}ms" if inf else f"{'-':>9s}")
        print(line)
    slow = sorted(rows, key=lambda r: -float(r["rtt_ms"]))[:3]
    print("slowest: " + ", ".join(f"seq {r['seq']} {float(r['rtt_ms']):.0f} ms" for r in slow))


def load(path):
    with open(path, newline="") as f:
        return {(int(r["seq"]), r["model"]): r for r in csv.DictReader(f)}


def compare(args):
    a, b = load(args.a), load(args.b)
    print(f"A = {args.a}\nB = {args.b}\n")
    summarize(list(a.values()))
    print()
    summarize(list(b.values()))
    print(f"\n{'model':10s} {'common':>6s} {'same now/warn':>14s} {'same t_cross':>13s} "
          f"{'max |dpred|':>11s}")
    for model in sorted({k[1] for k in a} & {k[1] for k in b}):
        keys = [k for k in a if k[1] == model and k in b]
        same_nw = sum(a[k]["now"] == b[k]["now"] and a[k]["warn"] == b[k]["warn"] for k in keys)
        same_t = sum(a[k]["t_cross_min"] == b[k]["t_cross_min"] for k in keys)
        d = [abs(float(a[k]["vwc_pred_3h"]) - float(b[k]["vwc_pred_3h"])) for k in keys
             if a[k]["vwc_pred_3h"] not in ("", "None") and b[k]["vwc_pred_3h"] not in ("", "None")]
        print(f"{model:10s} {len(keys):6d} {same_nw:8d} ({100 * same_nw / max(1, len(keys)):3.0f}%)"
              f" {same_t:7d} ({100 * same_t / max(1, len(keys)):3.0f}%) "
              + (f"{max(d):11.4f}" if d else f"{'-':>11s}"))


def main():
    ap = argparse.ArgumentParser(description="SAgrIoT edge-cloud round-trip experiment")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="play readings to a broker and time the answers")
    r.add_argument("--host", default="localhost")
    r.add_argument("--port", type=int, default=1883)
    r.add_argument("--user", default="sagriot")
    r.add_argument("--password")
    r.add_argument("--node", default="rtt", help="use a new name per server/run: the cloud keeps state per node")
    r.add_argument("--count", type=int, default=600, help="readings (>288 so the models forecast)")
    r.add_argument("--csv", help="recorded log instead of the synthetic pot")
    r.add_argument("--period", type=float, default=0.0, help="extra pause between readings, s")
    r.add_argument("--timeout", type=float, default=15.0)
    r.add_argument("--out", default="data/rtt.csv")
    c = sub.add_parser("compare", help="same data on two servers: latency and decision agreement")
    c.add_argument("a")
    c.add_argument("b")
    args = ap.parse_args()
    run(args) if args.cmd == "run" else compare(args)


if __name__ == "__main__":
    main()
