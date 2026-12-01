# TinyML model on the school greenhouse pot (Derya)

Does the linear model trained on the AGC rockwool greenhouses work on our
tomato pot? The pot was never used in training: soil, not rockwool; 8 manual
waterings in 20 days with 2-4 days of slow drying in between (the AGC
greenhouses are watered every morning).

Same windows as `experiments/twin_school_check` (24 h in, 3 h out, one origin
per hour, horizons with an irrigation skipped). The model is the one the cloud
and the node use (`cloud/derya_model.py`, float).

    python experiments/tinyml_pot_test/run.py ~/bitirme/data/okul_serasi/lab_log.csv

## Result (1 Dec 2026, lab_log.csv 6-26 Oct, 433 windows)

| Model | MAE 0-3 h (%VWC) | Error at 3 h | p15 level (17.6): caught / warnings real | 70 % FC (16.6): caught / warnings real |
|---|---|---|---|---|
| persistence | 0.144 | 0.267 | 0 of 9 / – | 0 of 3 / – |
| baseline (driven drying) | **0.095** | **0.171** | 8 of 9 / 8 of 20 | 3 of 3 / 3 of 9 |
| derya | 0.276 | 0.490 | 5 of 9 / **5 of 6** | 2 of 3 / **2 of 2** |
| derya + bias correction | 0.271 | 0.474 | 9 of 9 / 9 of 22 | 3 of 3 / 3 of 13 |

- On the pot the AGC-trained model is **worse than the baseline and than
  persistence** in forecast error: it does not transfer from rockwool watered
  every morning to soil that dries for days.
- Its warnings are mostly right (5 of 6) but it misses some events; the
  baseline catches more but gives more false alarms.
- A bias learned from the last 24 h of its own forecasts (past data only)
  barely changes the error here.
- Few events (9 windows at p15, about three dry-downs), so the decision
  numbers move a lot with one window.
- Next: train on soil data.

Full study (AGC cross-greenhouse test, MLP comparison): `deryaauysl/sagriot`,
`docs/data_notes.md`.
