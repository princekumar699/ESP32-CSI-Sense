# ESP32 CSI Sense — ESP-IDF Firmware

ESP-IDF station firmware for classic **ESP32 (ESP32-WROOM-32)** nodes. Connects to a 2.4 GHz Wi-Fi access point with power-saving disabled (`WIFI_PS_NONE`), captures `wifi_csi_info_t` frames inside `wifi_csi_rx_cb`, and prints structured `CSI_DATA` CSV lines over USB serial at `115200` baud.

## Serial Output Format

At startup:
```text
CSI_DATA_HEADER,node_id,timestamp,rssi,noise_floor,channel,len,first_word_invalid,data
```

Per packet:
```text
CSI_DATA,<node_id>,<timestamp>,<rssi>,<noise_floor>,<channel>,<len>,<first_word_invalid>,"[<b0>,<b1>,...]"
```

This 8-column header + packet layout is natively parsed by `csi_processing.py` (`parse_csi_line`).

## Before Building

Edit [main/main.c](main/main.c) and set:
- `WIFI_SSID`
- `WIFI_PASSWORD`
- `NODE_ID` (`1`, `2`, or `3` for multi-node deployments)

> **Note:** [sdkconfig.defaults](sdkconfig.defaults) sets `CONFIG_ESP_WIFI_CSI_ENABLED=y` and `CONFIG_ESP_CONSOLE_UART_BAUDRATE=115200`. Without `CONFIG_ESP_WIFI_CSI_ENABLED=y`, `esp_wifi_set_csi_config()` fails at runtime.

## Build and Flash (ESP-IDF)

```bash
cd firmware
idf.py set-target esp32
idf.py build
idf.py -p COM3 flash monitor
```

Press `Ctrl+]` to exit `idf.py monitor` before launching `esp32_csi_dashboard.py`, `csi_visualizer.py`, or `record_csi_dataset.py` on the same COM port.

## Hardware Notes

- Designed for classic **ESP32 (`esp32`)** using `lltf_en` / `htltf_en` / `stbc_htltf2_en` in `wifi_csi_config_t`. (Newer chips such as ESP32-C6/S3 may expose additional or different `wifi_csi_config_t` fields depending on ESP-IDF version.)
- Not compiled or hardware-flashed during the software audit because no ESP-IDF toolchain or physical ESP32 board was connected in this environment.
