# sensors (Rüya)

Sensor drivers for the node: SHT31 (I²C, air temperature and humidity) and
the RS485 / Modbus RTU soil probe (VWC, soil temperature, bulk EC), plus the
P-MOSFET that switches the probe power. Interface: `include/sensors.h`
(as in `docs/integration_plan.md`, section 3).

Used when `CONFIG_SAGRIOT_SOURCE_SENSORS=y`; `main.c` calls it from
`read_sample()`. Otherwise the node replays the recorded log.

## Wiring (Kconfig defaults, "SAgrIoT sensors" menu)

As soldered on 30 Nov 2026 (tested on the board: both sensors read, probe
switched every cycle):

| Signal | ESP32-S3 pin | Setting |
|---|---|---|
| SHT31 SDA | GPIO 4 | `SAGRIOT_I2C_SDA_GPIO` |
| SHT31 SCL | GPIO 5 | `SAGRIOT_I2C_SCL_GPIO` |
| RS485 DI (ESP TX) | GPIO 17 | `SAGRIOT_RS485_TX_GPIO` |
| RS485 RO (ESP RX) | GPIO 18 | `SAGRIOT_RS485_RX_GPIO` |
| RS485 RSE (DE+RE) | GPIO 8 | `SAGRIOT_RS485_DE_GPIO` |
| Probe power switch | GPIO 7, high = on | `SAGRIOT_PROBE_PWR_GPIO`, `SAGRIOT_PROBE_PWR_ACTIVE_LOW=n` |

SHT31 and the Waveshare 3485 module run from 3V3. Power chain:
18650 → TP4056 (protected) → MT3608 set to 5.0 V → 5 V rail (ESP 5V pin and
the probe). Probe switch: GPIO 7 → 2N7000 gate (100 kΩ to GND, so off at
reset) → IRF4905 gate (10 kΩ to 5 V) → probe +. Probe: red +5 V, black GND,
yellow A, white B, green SET left open and insulated. Everything shares GND.
Do not plug in USB while the node runs from the battery.

## Probe registers

Function 0x03, address `SAGRIOT_PROBE_SLAVE_ID` (1), 9600 8N1, three
registers from 0x0000, as measured on 20 Nov 2026:

| Register | Value | How we know |
|---|---|---|
| 0x0000 | VWC ×10, % | jumps at once when the probe is held (13.6 → 82.9 → 18.1) |
| 0x0001 | soil temperature ×10, °C, signed | rises slowly in the hand (27.7 → 34.2), close to the SHT31 |
| 0x0002 | bulk EC, µS/cm | stays 0, also when held |

The plan had 0x0000 and 0x0001 the other way round and ×100. All
temperatures are °C; nothing is in Fahrenheit. Every answer is checked
(address, function, byte count, CRC) and values outside 0–100 % or
−40–80 °C are rejected (`err` bit 1).
The reading payload carries EC in dS/m (`main.c` divides by 1000).
**Still to check** against the datasheet and the old Pi log.

## Errors

A value that cannot be read (3 tries) is `NAN` and goes out as `null`;
`err` bit 0 = SHT31, bit 1 = probe.

## Deep sleep

`sensors_prepare_sleep()` turns the probe off and holds the MOSFET gate and
DE pins at their idle level during deep sleep; `sensors_init()` releases
them after waking.
