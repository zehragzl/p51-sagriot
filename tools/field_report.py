"""Field test report from the gateway database, in one command.

Reads data/gateway.db (gateway/logger.py) for one node and writes, into an
output folder, the numbers and figures the report needs:

  summary.md        delivery, sensor errors, edge-cloud agreement,
                    3 h forecast error per model, watering events
  readings.csv      the node's readings (time, vwc, soil_t, air_t, rh, vpd, batt_mv, err)
  forecasts.csv     every forecast with the VWC actually measured 3 h later
  fig_timeline.png  soil moisture, air temperature/humidity, waterings
  fig_forecast.png  forecast vs measured VWC 3 h ahead, per model
  fig_error.png     3 h forecast error distribution per model

Time is the gateway's arrival time (received_ms), which is there even when
the node's ts is null. Where the gateway clock went back (the Pi booted
without a real-time clock, 10 Dec 2026), the later rows are shifted to
continue one cycle after the earlier ones; the summary lists the shifts. seq restarts when the node loses power; delivery is
counted per run of increasing seq.

Forecast error: each decision's vwc_pred_3h is compared with the reading
that arrived 3 h later (+-5 min). "persistence" is the reference: the VWC
now, used as the forecast for 3 h later.

Usage
  python tools/field_report.py                          # data/gateway.db, node sera01
  python tools/field_report.py --db backup.db --node sera01 --out reports/field_0105
  python tools/field_report.py --since 2026-12-24T12:00 # skip the probe-less days
"""
import argparse
import os
import sqlite3
from datetime import datetime, timezone

import numpy as np
import pandas as pd

HORIZON_MS = 3 * 3600 * 1000
TOL_MS = 5 * 60 * 1000


def clock_epochs(ms, back_ms=60000, gap_ms=2 * 3600000):
    """Index of the clock epoch of each row, in arrival order. A new epoch
    starts where the gateway clock jumped: back (the Pi booted without a
    real-time clock and restarted from an old saved time) or far forward
    (the clock was set right again, or the gateway was off for a while)."""
    out, e = [], 0
    for i in range(len(ms)):
        if i and (ms[i] < ms[i - 1] - back_ms or ms[i] > ms[i - 1] + gap_ms):
            e += 1
        out.append(e)
    return np.array(out)


def epoch_shifts(ms, ep, period_ms):
    """An epoch that starts before the previous one ended (after correction)
    is moved to start one cycle after it; the real gap is unknown, so the
    result is a lower bound. An epoch that already starts later keeps its
    times (its clock was right)."""
    shift = [0]
    for k in range(1, ep.max() + 1):
        prev_end = ms[ep == k - 1].max() + shift[k - 1]
        start = ms[ep == k].min()
        shift.append(max(0, int(prev_end + period_ms - start)))
    return shift


def fix_clock(r, d, period_ms):
    """Puts every reading and decision on one continuous time line.
    Readings and decisions see the same jumps, so their epochs are matched
    in order; each decision epoch takes its readings epoch's shift."""
    fixes = []
    if r.empty:
        return r.assign(epoch=0), d, fixes
    r = r.assign(received_ms=r["received_ms"].astype("int64"))
    ms = r["received_ms"].to_numpy()
    ep = clock_epochs(ms)
    shift = epoch_shifts(ms, ep, period_ms)
    fixes = [(k, sh) for k, sh in enumerate(shift) if sh]
    r["received_ms"] = ms + np.array(shift)[ep]
    r["epoch"] = ep
    if not d.empty and fixes:
        d = d.assign(received_ms=d["received_ms"].astype("int64"))
        dms = d["received_ms"].to_numpy()
        dep = clock_epochs(dms)
        if dep.max() != ep.max():
            print(f"warning: {dep.max()} clock jumps in decisions, {ep.max()} in readings; "
                  "decisions placed by seq instead")
            # fall back: each decision takes the shift of the reading with the same seq
            # whose raw arrival is closest
            idx = np.searchsorted(np.sort(ms), dms)
            d["received_ms"] = dms + np.array(shift)[ep[np.clip(idx, 0, len(ms) - 1)]]
        else:
            d["received_ms"] = dms + np.array(shift)[dep]
    return r, d, fixes


def load(db_path, node, since, period_ms=300000):
    db = sqlite3.connect(db_path)
    # rowid = arrival order; received_ms can go back when the Pi boots without a clock
    r = pd.read_sql_query("SELECT rowid AS rid, * FROM readings WHERE node = ? ORDER BY rowid",
                          db, params=(node,))
    d = pd.read_sql_query("SELECT rowid AS rid, * FROM decisions WHERE node = ? ORDER BY rowid",
                          db, params=(node,))
    db.close()
    r, d, fixes = fix_clock(r, d, period_ms)
    for df in (r, d):
        df["time"] = pd.to_datetime(df["received_ms"], unit="ms", utc=True)
    r = r.sort_values("received_ms").reset_index(drop=True)
    d = d.sort_values("received_ms").reset_index(drop=True)
    if since:
        t0 = pd.Timestamp(since, tz="UTC") if pd.Timestamp(since).tzinfo is None else pd.Timestamp(since)
        r, d = r[r["time"] >= t0], d[d["time"] >= t0]
    return r.reset_index(drop=True), d.reset_index(drop=True), fixes


def delivery(r):
    """Runs of increasing seq; arrived vs expected inside each run."""
    seq = r["seq"].to_numpy()
    runs, start = [], 0
    for i in range(1, len(seq) + 1):
        if i == len(seq) or seq[i] <= seq[i - 1]:
            s = seq[start:i]
            runs.append((int(s[0]), int(s[-1]), len(set(s.tolist()))))
            start = i
    arrived = sum(n for _, _, n in runs)
    expected = sum(b - a + 1 for a, b, _ in runs)
    return arrived, expected, runs


def waterings(r, jump=2.0):
    """A VWC rise of more than `jump` points from one reading to the next."""
    v = r["vwc"].to_numpy(dtype=float)
    idx = [i for i in range(1, len(v)) if np.isfinite(v[i]) and np.isfinite(v[i - 1])
           and v[i] - v[i - 1] > jump]
    return r.iloc[idx][["time", "vwc"]].assign(rise=[v[i] - v[i - 1] for i in idx])


def forecasts(r, d):
    """Every forecast next to the VWC measured 3 h after it."""
    rr = r[["received_ms", "vwc"]].dropna().sort_values("received_ms")
    f = d.dropna(subset=["vwc_pred_3h"]).copy()
    f["target_ms"] = f["received_ms"] + HORIZON_MS
    f = pd.merge_asof(f.sort_values("target_ms"), rr.rename(columns={"received_ms": "actual_ms",
                                                                     "vwc": "vwc_3h"}),
                      left_on="target_ms", right_on="actual_ms", direction="nearest",
                      tolerance=TOL_MS)
    f = f.dropna(subset=["vwc_3h"])
    # persistence: VWC at decision time as the 3 h forecast
    p = pd.merge_asof(rr.assign(target_ms=rr["received_ms"] + HORIZON_MS).sort_values("target_ms"),
                      rr.rename(columns={"received_ms": "actual_ms", "vwc": "vwc_3h"}),
                      left_on="target_ms", right_on="actual_ms", direction="nearest",
                      tolerance=TOL_MS).dropna(subset=["vwc_3h"])
    p = p.assign(source="ref", model="persistence", vwc_pred_3h=p["vwc"], seq=np.nan,
                 time=pd.to_datetime(p["received_ms"], unit="ms", utc=True))
    cols = ["time", "source", "model", "seq", "vwc_pred_3h", "vwc_3h"]
    out = pd.concat([f[cols], p[cols]], ignore_index=True)
    out["err"] = out["vwc_pred_3h"] - out["vwc_3h"]
    return out.sort_values("time").reset_index(drop=True)


def agreement(r, d):
    """Edge vs cloud baseline decision of the same cycle (seq + arrival within 60 s)."""
    e = d[(d["source"] == "edge") & (d["model"].fillna("baseline") == "baseline")]
    c = d[(d["source"] == "cloud") & (d["model"] == "baseline")]
    m = pd.merge_asof(e.sort_values("received_ms"), c.sort_values("received_ms"),
                      on="received_ms", by=["node", "seq"], direction="nearest",
                      tolerance=60000, suffixes=("_e", "_c")).dropna(subset=["warn_c"])
    rows = {"pairs": len(m), "edge decisions": len(e), "cloud decisions": len(c)}
    if len(m):
        rows["same warn"] = int((m["warn_e"] == m["warn_c"]).sum())
        both = m.dropna(subset=["t_cross_min_e", "t_cross_min_c"])
        rows["same t_cross_min"] = int((both["t_cross_min_e"] == both["t_cross_min_c"]).sum())
        pe, pc = m["vwc_pred_3h_e"], m["vwc_pred_3h_c"]
        ok = pe.notna() & pc.notna()
        rows["max |pred edge - cloud|"] = float((pe[ok] - pc[ok]).abs().max()) if ok.any() else None
    return rows


def figures(r, f, w, out):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(3, 1, figsize=(11, 7.5), sharex=True)
    ax[0].plot(r["time"], r["vwc"], lw=1, color="#2f6f5b")
    for t in w["time"]:
        ax[0].axvline(t, color="#1c7ed6", lw=0.8, alpha=0.6)
    ax[0].set_ylabel("VWC (%)")
    ax[0].set_title("Soil moisture (blue lines: detected waterings)", loc="left", fontsize=10)
    ax[1].plot(r["time"], r["air_t"], lw=1, color="#d9480f")
    ax[1].set_ylabel("air T (°C)")
    ax2 = ax[1].twinx()
    ax2.plot(r["time"], r["rh"], lw=1, color="#8a9490")
    ax2.set_ylabel("RH (%)")
    ax[2].plot(r["time"], r["vpd"], lw=1, color="#7048e8")
    ax[2].set_ylabel("VPD (kPa)")
    fig.autofmt_xdate()
    fig.tight_layout()
    fig.savefig(os.path.join(out, "fig_timeline.png"), dpi=150)
    plt.close(fig)

    keys = [k for k, _ in f.groupby(["source", "model"])]
    if keys:
        fig, ax = plt.subplots(figsize=(11, 4.5))
        first = f[(f["source"] == "ref")]
        ax.plot(first["time"] + pd.Timedelta(hours=3), first["vwc_3h"], color="black", lw=1.2,
                label="measured")
        for (src, model), g in f[f["source"] != "ref"].groupby(["source", "model"]):
            ax.plot(g["time"] + pd.Timedelta(hours=3), g["vwc_pred_3h"], lw=0.9,
                    label=f"{model} ({src})")
        ax.set_ylabel("VWC 3 h ahead (%)")
        ax.legend(fontsize=8, ncol=3)
        fig.tight_layout()
        fig.savefig(os.path.join(out, "fig_forecast.png"), dpi=150)
        plt.close(fig)

        fig, ax = plt.subplots(figsize=(8, 4))
        groups = [(f"{m}\n({s})", g["err"].to_numpy()) for (s, m), g in f.groupby(["source", "model"])]
        ax.boxplot([g for _, g in groups], showfliers=False)
        ax.set_xticks(range(1, len(groups) + 1), [n for n, _ in groups], fontsize=8)
        ax.axhline(0, color="black", lw=0.8)
        ax.set_ylabel("forecast - measured, VWC points")
        fig.tight_layout()
        fig.savefig(os.path.join(out, "fig_error.png"), dpi=150)
        plt.close(fig)


def main():
    ap = argparse.ArgumentParser(description="SAgrIoT field test report")
    ap.add_argument("--db", default="data/gateway.db")
    ap.add_argument("--node", default="sera01")
    ap.add_argument("--since", help="ISO time (UTC); earlier readings are left out")
    ap.add_argument("--out", default="reports/field")
    ap.add_argument("--period-min", type=float, default=5.0, help="node cycle, minutes")
    args = ap.parse_args()
    os.makedirs(args.out, exist_ok=True)

    r, d, fixes = load(args.db, args.node, args.since, int(args.period_min * 60000))
    if r.empty:
        raise SystemExit(f"no readings for node {args.node} in {args.db}")
    arrived, expected, runs = delivery(r)
    w = waterings(r)
    f = forecasts(r, d)
    agr = agreement(r, d)
    err = r["err"].fillna(0).astype(int)

    r[["time", "seq", "vwc", "soil_t", "ec", "air_t", "rh", "vpd", "batt_mv", "err"]].to_csv(
        os.path.join(args.out, "readings.csv"), index=False)
    f.to_csv(os.path.join(args.out, "forecasts.csv"), index=False)
    figures(r, f, w, args.out)

    days = (r["time"].iloc[-1] - r["time"].iloc[0]).total_seconds() / 86400
    lines = [
        f"# Field test report: {args.node}",
        "",
        f"Generated {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC from `{args.db}`.",
        f"Period: {r['time'].iloc[0]:%Y-%m-%d %H:%M} to {r['time'].iloc[-1]:%Y-%m-%d %H:%M} UTC "
        f"({days:.1f} days).",
        "",
        "## Gateway clock",
        ("- No clock jumps found." if not fixes else
         "- The gateway clock went back (Pi booted without a real-time clock). Epochs that "
         "started before the previous one ended were moved to start one cycle after it, so "
         "the gaps between epochs (gateway off) are lower bounds: "
         + "; ".join(f"epoch {k} +{ms / 3600000:.1f} h" for k, ms in fixes) + "."),
        *[f"  - epoch {k}: {g['time'].min():%Y-%m-%d %H:%M} to {g['time'].max():%Y-%m-%d %H:%M} UTC, "
          f"{len(g)} readings" for k, g in r.groupby("epoch")],
        "",
        "## Delivery",
        f"- Readings at the gateway: **{arrived} of {expected}** cycles "
        f"({100 * arrived / expected:.1f} %), {len(runs)} run(s) of seq "
        f"({len(runs) - 1} node restart(s)).",
        f"- Readings with all sensors: {(err == 0).sum()}; SHT31 failed: {(err & 1 > 0).sum()}; "
        f"probe failed: {(err & 2 > 0).sum()}.",
        f"- Readings with a node timestamp (ts): {r['ts'].notna().sum()} of {len(r)}.",
        "",
        "## Edge vs cloud (baseline, same cycle)",
    ]
    lines += [f"- {k}: {v if not isinstance(v, float) else f'{v:.4f}'}" for k, v in agr.items()]
    lines += ["", "## 3 h forecast error (VWC points)", "",
              "| model | where | forecasts | MAE | bias | p95 abs |", "|---|---|---|---|---|---|"]
    for (src, model), g in f.groupby(["source", "model"]):
        a = g["err"].abs()
        lines.append(f"| {model} | {src} | {len(g)} | {a.mean():.3f} | {g['err'].mean():+.3f} | "
                     f"{a.quantile(0.95):.3f} |")
    lines += ["", f"## Waterings detected (VWC rise > 2 points in one cycle): {len(w)}", ""]
    lines += [f"- {t:%Y-%m-%d %H:%M} UTC, +{rise:.1f} to {v:.1f} %" for t, v, rise in
              zip(w["time"], w["vwc"], w["rise"])]
    b = r["batt_mv"].dropna()
    if len(b):
        lines += ["", "## Battery", f"- batt_mv from {b.iloc[0]:.0f} to {b.iloc[-1]:.0f} mV "
                  f"over {len(b)} readings."]
    lines += ["", "Figures: fig_timeline.png, fig_forecast.png, fig_error.png"]
    with open(os.path.join(args.out, "summary.md"), "w") as fh:
        fh.write("\n".join(lines) + "\n")
    print("\n".join(lines))
    print(f"\n-> {args.out}/")


if __name__ == "__main__":
    main()
