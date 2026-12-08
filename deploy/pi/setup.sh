#!/usr/bin/env bash
# One-time setup of the Pi as SAgrIoT gateway + local cloud stack.
# Run from the repo root on the Pi:  bash deploy/pi/setup.sh
# Asks for two passwords: the gateway broker (node, logger, panel) and the
# cloud broker (bridge, cloud service). Safe to run again.
set -euo pipefail
cd "$(dirname "$0")/../.."
REPO=$(pwd)

echo "== packages"
sudo apt-get update
sudo apt-get install -y mosquitto mosquitto-clients python3-venv sqlite3
if ! command -v docker >/dev/null; then
  curl -fsSL https://get.docker.com | sudo sh
  sudo usermod -aG docker "$USER"
fi

echo "== python environment"
[ -d .venv ] || python3 -m venv .venv
.venv/bin/pip install --quiet numpy pandas 'paho-mqtt>=2.0'

read -rsp "Gateway broker password (user sagriot): " GW_PW; echo
read -rsp "Cloud broker password (user sagriot):   " CL_PW; echo

echo "== gateway broker"
sudo mosquitto_passwd -c -b /etc/mosquitto/passwd sagriot "$GW_PW"
sudo chown root:mosquitto /etc/mosquitto/passwd && sudo chmod 640 /etc/mosquitto/passwd
sudo cp deploy/pi/mosquitto-gateway.conf /etc/mosquitto/conf.d/sagriot.conf
sed "s/CLOUD_PASSWORD/$CL_PW/" deploy/pi/bridge.conf.example | sudo tee /etc/mosquitto/conf.d/bridge.conf >/dev/null
sudo chmod 640 /etc/mosquitto/conf.d/bridge.conf && sudo chown root:mosquitto /etc/mosquitto/conf.d/bridge.conf
sudo systemctl enable mosquitto && sudo systemctl restart mosquitto

printf 'MQTT_USER=sagriot\nMQTT_PASSWORD=%s\n' "$GW_PW" > deploy/pi/gateway.env
chmod 600 deploy/pi/gateway.env

echo "== cloud stack (Docker, port 1884)"
cp -n deploy/pi/nodes.greenhouse.json cloud/nodes.json || true
printf 'MQTT_USER=sagriot\nMQTT_PASSWORD=%s\nNODES_FILE=/app/nodes.json\nMQTT_PORT=1884\nMODELS=--model tinyml=derya_model:predict --model chronos\nTELEGRAM_TOKEN=\n' "$CL_PW" > cloud/.env
chmod 600 cloud/.env
sudo docker run --rm -v "$REPO/cloud/mosquitto:/m" eclipse-mosquitto:2 \
  mosquitto_passwd -c -b /m/passwd sagriot "$CL_PW"
sudo chown 1883:1883 cloud/mosquitto/passwd
(cd cloud && sudo docker compose up -d --build)

echo "== gateway services"
mkdir -p data
sudo cp deploy/pi/sagriot-logger.service deploy/pi/sagriot-panel.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now sagriot-logger sagriot-panel

echo
echo "Done. Check:"
echo "  systemctl status mosquitto sagriot-logger sagriot-panel --no-pager"
echo "  (cd cloud && sudo docker compose ps)"
echo "  mosquitto_sub -h localhost -u sagriot -P '<gateway password>' -t 'sagriot/#' -v"
echo "  panel: http://$(hostname).local:8080"
