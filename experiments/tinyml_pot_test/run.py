"""Derya's linear model on the school greenhouse tomato pot (never seen in training).

Same windows as experiments/twin_school_check: 24 h history, 3 h ahead, one
origin per hour, horizons that contain an irrigation skipped. The model is the
one the cloud and the node use (cloud/derya_model.py). Because it was trained
on % of field capacity, the pot's field capacity is needed: taken as the 95th
percentile of VWC (23.7 %), which matches the plateau 1-2 h after watering
(~23.4 %).

Models
  persistence     VWC stays where it is
  baseline        driven drying, as in twin_school_check (VPD persistence)
  derya           cloud/derya_model.predict, raw
  derya+bias      same, minus its mean error per step over the forecasts of the
                  last 24 h whose 3 h are already over (past data only)

Decisions: a window "has an event" if VWC starts above the level and goes
below it within 3 h; levels: p15 of VWC (as on the AGC greenhouses) and 70 % FC.

Usage
  python experiments/tinyml_pot_test/run.py ~/bitirme/data/okul_serasi/lab_log.csv
"""
import argparse
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "cloud")); sys.path.insert(0, str(ROOT / "experiments/twin_school_check"))
import derya_model                                               # noqa: E402
from compare_models import load, baseline_forecast, CONTEXT, HORIZON, STEP, IRRIGATION_JUMP   # noqa: E402

BIAS_LOOKBACK = 24          # origins (hours) of past forecasts used for the bias


def crossing(values, level):
    below = np.nonzero(values < level)[0]
    return int(below[0]) if below.size else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("log")
    args = ap.parse_args()

    r = load(args.log)
    v, vpd = r.soil_vwc.values, r.vpd.values
    v = np.where(v <= 1, np.nan, v)                        # probe out of the soil
    fc = float(np.nanquantile(v, 0.95))
    irr = np.r_[False, np.diff(v) > IRRIGATION_JUMP]

    origins = []
    for t in range(CONTEXT, len(v) - HORIZON, STEP):
        if np.isnan(v[t - CONTEXT:t + HORIZON + 1]).any() or np.isnan(vpd[t - CONTEXT:t + 1]).any():
            continue
        if irr[t + 1:t + HORIZON + 1].any():
            continue
        origins.append(t)
    truth = np.array([v[t + 1:t + HORIZON + 1] for t in origins])

    preds = {"persistence": np.array([np.full(HORIZON, v[t]) for t in origins]),
             "baseline": np.array([baseline_forecast(v[t - CONTEXT:t + 1], vpd[t - CONTEXT:t + 1]) for t in origins])}
    raw = np.array([derya_model.predict(v[t - CONTEXT + 1:t + 1], vpd[t - CONTEXT + 1:t + 1], fc=fc) for t in origins])
    preds["derya"] = raw

    corrected = raw.copy()
    for i, t in enumerate(origins):                       # only forecasts already over at time t
        done = [j for j in range(i) if origins[j] + HORIZON <= t and t - origins[j] <= BIAS_LOOKBACK * STEP]
        if done:
            corrected[i] = raw[i] - np.mean(raw[done] - truth[done], axis=0)
    preds["derya+bias"] = corrected

    print(f"{len(origins)} windows, {r.index[origins[0]]:%d %b} - {r.index[origins[-1]]:%d %b}, field capacity (p95) {fc:.1f} % VWC")
    levels = {"p15": float(np.nanquantile(v, 0.15)), "70% FC": 0.7 * fc}
    base = np.abs(preds["persistence"] - truth).mean()
    print(f"\n{'model':12s} {'MAE 0-3h':>9s} {'err @3h':>8s} {'skill':>6s}" +
          "".join(f" | {k} ({lv:.1f}): caught  real" for k, lv in levels.items()))
    for name, p in preds.items():
        mae = np.abs(p - truth).mean(); e3 = np.abs(p[:, -1] - truth[:, -1]).mean()
        line = f"{name:12s} {mae:9.3f} {e3:8.3f} {1 - mae / base:6.1%}"
        for lv in levels.values():
            start = np.array([v[t] for t in origins]) >= lv
            crossed = np.array([crossing(x, lv) is not None for x in truth]) & start
            warned = np.array([crossing(x, lv) is not None for x in p]) & start
            hits = int((crossed & warned).sum())
            line += f" | {hits:>2d} of {int(crossed.sum()):<2d}  {hits}/{int(warned.sum())} warnings"
        print(line)
    print("\nMAE in %VWC points; skill = 1 - MAE/MAE(persistence).")


if __name__ == "__main__":
    main()
