#!/usr/bin/env bash
# Readings from the gateway database as CSV (for Derya, the report, backups).
# Usage: bash deploy/pi/export_csv.sh [data/gateway.db] > readings.csv
DB=${1:-data/gateway.db}
sqlite3 -header -csv "$DB" "SELECT node, seq, ts, vwc, soil_t, ec, air_t, rh, vpd, batt_mv, err, received_ms FROM readings ORDER BY received_ms;"
