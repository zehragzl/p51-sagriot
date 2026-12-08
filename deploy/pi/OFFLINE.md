# Running in the greenhouse without internet

The Pi makes its own Wi-Fi network; the node joins it. Gateway, logger,
panel and the cloud stack (Docker, Chronos weights baked in) all run on the
Pi, so nothing needs the internet. Telegram stays off (it is a compose
profile and does not start by default).

Do steps 1 and 2 while the Pi still has internet.

## 1. Clock server for the node (chrony)

The node takes its `ts` from NTP. Offline, the Pi serves its own clock.

    sudo apt install -y chrony
    printf 'allow 10.42.0.0/24\nlocal stratum 10\n' | sudo tee /etc/chrony/conf.d/sagriot.conf
    sudo systemctl restart chrony

The Pi's own clock is only right while it stays powered: the Pi 5 RTC needs
its backup battery to survive a power cut. After a cut, check `date` and
treat `received_ms` with care.

## 2. Pi hotspot

    sudo nmcli con add type wifi ifname wlan0 con-name sagriot-ap autoconnect yes \
        ssid sagriot-ap 802-11-wireless.mode ap 802-11-wireless.band bg \
        802-11-wireless.channel 6 ipv4.method shared \
        wifi-sec.key-mgmt wpa-psk wifi-sec.proto rsn \
        wifi-sec.pairwise ccmp wifi-sec.group ccmp wifi-sec.psk 'HOTSPOT-PASSWORD'
    sudo nmcli con modify sagriot-ap connection.autoconnect-priority 100

`ipv4.method shared` gives the Pi 10.42.0.1 and hands out addresses to the
node. Switch to it when ready (the SSH session over the old Wi-Fi drops):

    sudo nmcli con up sagriot-ap

From the Mac: join `sagriot-ap`, then `ssh sagriot@10.42.0.1` and the
panel at http://10.42.0.1:8080. To go back to a normal network:
`sudo nmcli con down sagriot-ap`.

## 3. Node (firmware/sdkconfig.local)

    CONFIG_SAGRIOT_WIFI_SSID="sagriot-ap"
    CONFIG_SAGRIOT_WIFI_PASSWORD="HOTSPOT-PASSWORD"
    CONFIG_SAGRIOT_MQTT_URI="mqtt://sagriot:GATEWAY-PASSWORD@10.42.0.1:1883"
    CONFIG_SAGRIOT_NTP_SERVER="10.42.0.1"
    CONFIG_SAGRIOT_PERIOD_MS=300000

Then `rm -f sdkconfig && idf.py build flash`.

## 4. Before leaving

    systemctl is-active mosquitto sagriot-logger sagriot-panel chrony
    cd ~/p51-sagriot/cloud && docker compose ps
    sqlite3 ~/p51-sagriot/data/gateway.db "SELECT COUNT(*) FROM readings;"
    df -h /

Pull the Pi's power once and check that everything comes back by itself
and the readings count keeps rising.

## 5. When you come back

    bash deploy/pi/export_csv.sh > readings_$(date +%Y%m%d).csv
    cp data/gateway.db gateway_$(date +%Y%m%d).db
