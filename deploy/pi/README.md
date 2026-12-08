# Pi: gateway + local cloud stack

The Pi is the **gateway**: the node talks only to its broker, every message
is stored in SQLite, and a Mosquitto bridge forwards it to the **cloud**.
Until a cloud server is rented, the cloud stack (`cloud/docker-compose.yml`)
runs in Docker on the same Pi on port 1884. Moving it to a server later
changes one line on the Pi (`address` in `/etc/mosquitto/conf.d/bridge.conf`).

```
ESP32 --> Pi gateway broker :1883 --bridge--> cloud broker :1884 (Docker on the Pi, later a server)
           logger.py -> data/gateway.db         service.py (twin, model choice)
           twin_panel.py :8080                  telegram_bot.py (optional profile)
```

## Setup (once)

```bash
# on the Pi, repo in /home/sagriot/p51-sagriot
bash deploy/pi/setup.sh          # asks for the gateway and cloud broker passwords
sudo reboot                      # docker group + check that everything starts by itself
```

After the reboot:

```bash
systemctl status mosquitto sagriot-logger sagriot-panel --no-pager
(cd cloud && sudo docker compose ps)
mosquitto_sub -h localhost -u sagriot -P '<gateway password>' -t 'sagriot/#' -v
```

Panel: `http://sagriot.local:8080` (or the Pi's IP).

## Node (ESP32)

In `firmware/sdkconfig.local`: MQTT URI `mqtt://<Pi IP>:1883`, user `sagriot`,
the gateway password, period 300000 ms. The Pi's IP must not change
(static IP or DHCP reservation on the network the node joins).

## Field capacity

`cloud/nodes.json` (copied from `nodes.greenhouse.json`) starts at 25 % VWC;
the twin learns the real value from the drainage plateau after the first
waterings (`auto_fc`). Change the start value if the pot is known.

## Data

- `data/gateway.db`: every message, readings in table `readings`
- CSV: `bash deploy/pi/export_csv.sh > readings_$(date +%F).csv`
- Copy to the Mac: `scp sagriot@sagriot.local:p51-sagriot/data/gateway.db .`

## Telegram (needs internet)

Put the token in `cloud/.env` (`TELEGRAM_TOKEN=...`), then
`cd cloud && sudo docker compose --profile telegram up -d`.

## Moving the cloud to a server

1. On the server: copy `cloud/`, create `mosquitto/passwd` and `.env`
   (without `MQTT_PORT`), `docker compose up -d --build`.
2. On the Pi: `address <SERVER_IP>:1883` in `/etc/mosquitto/conf.d/bridge.conf`,
   `sudo systemctl restart mosquitto`, `(cd cloud && sudo docker compose down)`.
