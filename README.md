# ESP32 CSI Sense — Wi-Fi Channel State Information Human Sensing

[![Python](https://img.shields.io/badge/Python-3.9%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Hardware](https://img.shields.io/badge/Hardware-ESP32%20Wi--Fi%20CSI-E7352C?logo=espressif&logoColor=white)](https://www.espressif.com/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

A Python toolkit for **Wi-Fi Channel State Information (CSI)** indoor presence detection, motion sensing, multi-node aggregation, and CSI feature collection using ESP32 microcontrollers.

> **Important Technical Scope:**
> - The repository now includes both the **ESP-IDF firmware** ([firmware/main/main.c](firmware/main/main.c)) and the **host-side Python applications**. The firmware was audited for ESP-IDF API compatibility and parser alignment, **not** compiled or hardware-tested in this environment because no ESP-IDF toolchain or physical ESP32 was attached.
> - Detection uses **calibrated statistical baselines** (median + MAD noise floor + sliding-window temporal standard deviation), **not** a trained AI/ML model.
> - Single-node serial scripts (`esp32_csi_dashboard.py`, `csi_visualizer.py`) detect **room state only** (no X/Y localization). In `collect_data.py`, demo mode displays simulated targets, and live mode uses a coarse signal-weighted anchor heuristic rather than calibrated ToF/AoA localization.

---

## Feature Status Matrix

| Component / Capability | Status | Notes |
| --- | --- | --- |
| ESP32-IDF station CSI firmware (`firmware/main/main.c`) | **Implemented but not hardware-tested** | Classic ESP32 (`WIFI_PS_NONE`, FreeRTOS queue, 8-column `CSI_DATA` output) with `sdkconfig.defaults`; needs `idf.py build flash` on hardware |
| `CSI,` & `CSI_DATA,` serial parser + `first_word_invalid` & null-subcarrier filtering | **Implemented and tested (unit tests)** | Parses `firmware/` 8-column `CSI_DATA`, 24-column `esp-csi`, and legacy `CSI,` frames in `tests/test_csi_sense.py` |
| Calibrated 4-state detector (`CALIBRATING`, `AREA EMPTY`, `STATIONARY PRESENCE`, `PERSON MOVING`) | **Implemented and tested (unit tests)** | Median + MAD noise floor + sliding-window std; requires hardware threshold validation |
| 3D Tkinter desktop dashboard (`esp32_csi_dashboard.py`) | **Implemented but not hardware-tested** | Live metrics, COM port selector, and safe thread reconnect fixed; symbolic link-zone indicator only |
| 2D Matplotlib serial visualizer (`csi_visualizer.py`) | **Implemented but not hardware-tested** | Throttled 10 Hz redraws + CLI flags; no hardware test performed in this environment |
| Multi-node HTTP server & 2D room UI (`collect_data.py`) | **Implemented and tested (unit tests)** | Thread-safe snapshots, XSS-safe DOM, localhost default, `/api/csi` validation, demo/live toggle |
| Reproducible CSV logger & HTTP bridge (`record_csi_dataset.py`) | **Implemented but not hardware-tested** | Logs timestamps, `session_id`, RF metadata, non-zero subcarrier stats, and forwards to `/api/csi` |
| Linear phase sanitization (`phase_std` in `csi_processing.py`) | **Experimental** | Linear CFO/SFO slope removal across subcarriers; unverified on real ESP32 packets |
| Multi-node 2D proximity centroid (`estimate_position` in `collect_data.py`) | **Experimental** | Coarse anchor-weighted centroid when 2+ nodes report activity; not calibrated indoor localization |
| Multi-session ML classifier training pipeline | **Planned** | Next stage after collecting multi-session labeled hardware data with `record_csi_dataset.py` |

---

## Repository Structure

```text
ESP32_CSI/
├── .github/
│   └── ISSUE_TEMPLATE/
│       ├── bug_report.md
│       └── feature_request.md
├── docs/
│   ├── API.md                     # HTTP REST API & Serial CSI/CSI_DATA protocol
│   ├── ARCHITECTURE.md            # Signal processing, calibration & multi-node design
│   └── DATASET.md                 # csi_dataset.csv audit findings & ML requirements
├── firmware/
│   ├── main/
│   │   ├── CMakeLists.txt
│   │   └── main.c                 # ESP-IDF Wi-Fi CSI station firmware (NODE_ID 1..3)
│   ├── CMakeLists.txt
│   ├── README.md                  # ESP-IDF build & flash instructions
│   └── sdkconfig.defaults         # Enables CONFIG_ESP_WIFI_CSI_ENABLED=y & 115200 baud
├── tests/
│   └── test_csi_sense.py          # Non-hardware unit & HTTP API integration tests
├── .gitattributes                 # Line-ending normalization rules
├── .gitignore                     # Python, venv, IDE, and OS ignore rules
├── CONTRIBUTING.md                # Contributor workflow & testing guide
├── CSI_Sense_Launcher.bat         # Portable Windows launcher (%~dp0)
├── LICENSE                        # MIT License
├── README.md                      # Project documentation
├── collect_data.py                # Multi-node HTTP server, REST API & 2D Web Dashboard
├── csi_dataset.csv                # Legacy 1,500-row CSV (see docs/DATASET.md audit)
├── csi_processing.py              # Shared CSI parser, noise estimation & 4-state detector
├── csi_visualizer.py              # 2D Matplotlib serial CSI amplitude & state plotter
├── esp32_csi_dashboard.py         # Tkinter 3D serial sensing dashboard
├── record_csi_dataset.py          # Reproducible serial-to-CSV logger & HTTP bridge
└── requirements.txt               # Python package dependencies
```

---

## System Architecture

```mermaid
flowchart LR
    subgraph Serial_Mode["Serial Sensing Mode (Single ESP32 via USB)"]
        ESP["ESP32 Receiver\n(115200 baud, CSI,... or CSI_DATA,...)"]
        ESP --> PARSE["csi_processing.py\nParser + Null Subcarrier Filter + MAD Calibrator"]
        PARSE --> VIZ["csi_visualizer.py\n2D Plotter"]
        PARSE --> D3D["esp32_csi_dashboard.py\n3D Tkinter GUI"]
        PARSE --> REC["record_csi_dataset.py\nCSV Logger + HTTP Bridge"]
    end

    subgraph Network_Mode["Multi-Node Aggregation Mode (Up to 3 ESP32 Anchors)"]
        REC -->|POST /api/csi| SRV["collect_data.py\n127.0.0.1:5000 (or --host 0.0.0.0)"]
        N2["ESP32-2 / Bridge"] -->|POST /api/csi| SRV
        N3["ESP32-3 / Bridge"] -->|POST /api/csi| SRV
        DEMO["Demo Simulator\n(explicitly badged)"] -.-> SRV
        SRV -->|GET / & GET /api/status| WEB["Browser 2D Room Map\n(http://127.0.0.1:5000)"]
    end
```

---

## Hardware Requirements & Firmware Expectations

### Hardware
- **1× to 3× ESP32 boards** (e.g., ESP32-WROOM-32, ESP32-S3, or ESP32-C3 with USB-to-UART bridge)
- **1× 2.4 GHz Wi-Fi Access Point / Router** (or ESP32 transmitter) generating steady beacon/ping/UDP traffic
- **USB data cables** connected to host PC (default `115200` baud; check Windows Device Manager for `COMx`)

### Wiring & Setup
- No external GPIO wiring is required for standard CSI reception over Wi-Fi — only USB power/serial to the host PC.
- Place the router/transmitter and ESP32 receiver **2 m to 6 m apart** with a clear line-of-sight across the monitored zone.
- Keep nodes mounted rigidly (vibration or moving antennas alters CSI baselines).

### Firmware Build & Upload (ESP-IDF)

1. Open [firmware/main/main.c](firmware/main/main.c) and configure `WIFI_SSID`, `WIFI_PASSWORD`, and `NODE_ID` (`1`, `2`, or `3`).
2. Build and flash using ESP-IDF (`firmware/sdkconfig.defaults` enables `CONFIG_ESP_WIFI_CSI_ENABLED=y` at `115200` baud):

   ```bash
   cd firmware
   idf.py set-target esp32
   idf.py build
   idf.py -p COM3 flash monitor
   ```

3. Press `Ctrl+]` to exit the monitor before running the Python scripts on the same serial port. See [firmware/README.md](firmware/README.md) and [docs/API.md](docs/API.md) for the exact serial schema.

---

## Installation

1. **Clone the repository:**

   ```bash
   git clone https://github.com/princekumar699/ESP32-CSI-Sense.git
   cd ESP32-CSI-Sense
   ```

2. **Create and activate a virtual environment:**

   - **Windows (PowerShell):**
     ```powershell
     python -m venv .venv
     .\.venv\Scripts\Activate.ps1
     ```
   - **Linux / macOS:**
     ```bash
     python3 -m venv .venv
     source .venv/bin/activate
     ```

3. **Install Python dependencies:**

   ```bash
   pip install -r requirements.txt
   ```

   > **Linux note:** `esp32_csi_dashboard.py` requires `tkinter` (`sudo apt-get install python3-tk` on Debian/Ubuntu).

---

## Usage

### 1. Calibration Procedure (Required Before Detection)
1. Ensure **nobody is inside the sensing area** (and pets/fans near the direct path are minimized).
2. Start `esp32_csi_dashboard.py` or `csi_visualizer.py`.
3. Calibration begins automatically **once the first valid CSI packet arrives** and runs for the configured duration (`10s` in 3D dashboard, `15s` in 2D visualizer) and at least `15` packets.
4. Wait until status leaves `CALIBRATING` before entering the room.

### 2. 3D Serial Sensing Dashboard (`esp32_csi_dashboard.py`)

```bash
python esp32_csi_dashboard.py --port COM3
```

- Select or switch COM ports directly in the top bar dropdown, or pass `--port`, `--baud`, `--calibration`, `--presence-threshold`, `--movement-threshold`.
- Displays live median amplitude, calibrated MAD noise floor, temporal motion std, confidence, and packet/outlier counts.

### 3. 2D Serial Amplitude Visualizer (`csi_visualizer.py`)

```bash
python csi_visualizer.py --port COM3 --calibration 15
```

- Plots the last 400 non-zero CSI packet amplitudes at ~10 Hz while draining serial input at full speed.
- Pass `--fixed-thresholds` if you want to disable MAD noise-floor adaptation.

### 4. Multi-Node Web Server & 2D Room UI (`collect_data.py`)

```bash
# Localhost only (safe default, demo simulation ON)
python collect_data.py

# Live hardware mode accessible to LAN ESP32 nodes
python collect_data.py --host 0.0.0.0 --no-demo
```

Open **http://127.0.0.1:5000** in your browser. Use the header button (or `POST /api/demo`) to toggle between **Simulated Demo Data** and **Live Hardware Mode**.

### 5. Recording Structured Datasets & Bridging Serial Nodes (`record_csi_dataset.py`)

```bash
python record_csi_dataset.py --port COM3 --node-id ESP32-1 --label empty --duration 60 --out session1.csv --server http://127.0.0.1:5000
```

### 6. Windows Launcher (`CSI_Sense_Launcher.bat`)

Double-click `CSI_Sense_Launcher.bat` from any directory. It resolves its own directory (`%~dp0`), uses `.venv\Scripts\python.exe` if present, starts `collect_data.py`, opens `http://127.0.0.1:5000`, and launches `esp32_csi_dashboard.py`.

---

## Running Unit Tests

Run the software test suite (no ESP32 hardware required):

```bash
python -m unittest discover -s tests -v
```

---

## Known Limitations

1. **No physical hardware validation yet in this repo:** Serial parsers and signal thresholds have been unit-tested against synthetic packets, not measured across a physical ESP32 link in this audit.
2. **No true indoor 2D localization:** A single link only detects room-level presence/motion. `collect_data.py` falls back to a coarse signal-weighted anchor centroid when 2+ nodes lack explicit coordinates; multipath and body shadowing prevent meter-accurate tracking without calibrated ranging/fingerprinting.
3. **Environmental drift on stationary presence:** Slow changes (opening doors, moving furniture, Wi-Fi router AGC shifts) alter CSI amplitude baseline and can trigger false `STATIONARY PRESENCE` until recalibrated.
4. **Legacy `csi_dataset.csv` limitations:** Contains single-packet aggregate features without timestamps/session IDs and includes `0.0` null subcarriers (`min = 0.0` in all 1,500 rows). See [docs/DATASET.md](docs/DATASET.md).

---

## Roadmap

1. **Stage 1 (Next):** Flash [firmware/main/main.c](firmware/main/main.c) on physical ESP32 hardware and validate empty/stationary/moving threshold margins at `115200` baud.
2. **Stage 2:** Collect multi-session, multi-day datasets using `record_csi_dataset.py` across distinct rooms and evaluate models with **session-grouped cross-validation**.
3. **Stage 3:** Deploy 3 synchronized ESP32 nodes (`NODE_ID 1..3`) streaming via `record_csi_dataset.py` (or direct HTTP/UDP) and benchmark calibrated RSSI/CSI fingerprinting vs proximity heuristics.

---

## Author

**Prince Kumar** — [@princekumar699](https://github.com/princekumar699)

---

## License

This project is licensed under the MIT License — see [LICENSE](LICENSE) for details.
