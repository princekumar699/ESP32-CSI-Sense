# ESP32 CSI Sense — Wi-Fi Channel State Information Human Sensing

[![Python](https://img.shields.io/badge/Python-3.9%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Hardware](https://img.shields.io/badge/Hardware-ESP32%20Wi--Fi%20CSI-E7352C?logo=espressif&logoColor=white)](https://www.espressif.com/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

A Python toolkit for **Wi-Fi Channel State Information (CSI)** human presence detection, motion visualization, multi-node spatial tracking, and CSI amplitude feature dataset analysis using ESP32 microcontrollers.

---

## Table of Contents

- [Overview](#overview)
- [Repository Structure](#repository-structure)
- [System Architecture](#system-architecture)
- [Prerequisites & Hardware Setup](#prerequisites--hardware-setup)
- [Installation](#installation)
- [Usage](#usage)
  - [1. 3D Serial Sensing Dashboard (`esp32_csi_dashboard.py`)](#1-3d-serial-sensing-dashboard-esp32_csi_dashboardpy)
  - [2. 2D Serial Amplitude Visualizer (`csi_visualizer.py`)](#2-2d-serial-amplitude-visualizer-csi_visualizerpy)
  - [3. Multi-Person Web Tracker & HTTP Server (`collect_data.py`)](#3-multi-person-web-tracker--http-server-collect_datapy)
  - [4. Windows Launcher (`CSI_Sense_Launcher.bat`)](#4-windows-launcher-csi_sense_launcherbat)
- [Configuration Reference](#configuration-reference)
- [HTTP API Summary](#http-api-summary)
- [Dataset (`csi_dataset.csv`)](#dataset-csi_datasetcsv)
- [Documentation](#documentation)
- [Contributing](#contributing)
- [License](#license)

---

## Overview

Wi-Fi signals distort subtly when people enter or move through a room. By reading I/Q Channel State Information (CSI) subcarriers from ESP32 nodes, this project provides three complementary tools and a labeled CSV feature dataset:

1. **Live 3D Sensing Dashboard (`esp32_csi_dashboard.py`)** — A Tkinter + Matplotlib 3D desktop GUI that streams real-time serial CSI packets from an ESP32, calibrates an empty-room baseline, and classifies the environment as `CALIBRATING`, `AREA EMPTY`, `PERSON PRESENT`, or `PERSON MOVING`.
2. **2D CSI Amplitude Visualizer (`csi_visualizer.py`)** — A lightweight Matplotlib live waveform plot and terminal readout for tuning presence thresholds and inspecting raw CSI amplitude stability.
3. **Multi-Person Web Tracker (`collect_data.py`)** — A zero-dependency Python HTTP server (`http://localhost:5000`) with a live 2D room map UI, 3-node ESP32 coordinate clustering, a `/api/csi` ingestion endpoint, and a built-in 3-person demo simulation mode.
4. **CSI Feature Dataset (`csi_dataset.csv`)** — 1,500 labeled CSI amplitude summary records (`mean`, `std`, `median`, `max`, `min`, `label`) across 3 numeric classes (`0`, `1`, `2`) ready for machine learning experiments.

---

## Repository Structure

```text
ESP32_CSI/
├── .github/
│   └── ISSUE_TEMPLATE/
│       ├── bug_report.md          # GitHub bug report template
│       └── feature_request.md     # GitHub feature request template
├── docs/
│   ├── API.md                     # HTTP API & Serial CSI packet specification
│   ├── ARCHITECTURE.md            # Signal processing, calibration & clustering details
│   └── DATASET.md                 # Feature schema & ML starter examples
├── .gitattributes                 # Line-ending normalization rules
├── .gitignore                     # Python, venv, IDE, and OS ignore rules
├── CONTRIBUTING.md                # Contributor workflow & testing guide
├── CSI_Sense_Launcher.bat         # Windows batch launcher
├── LICENSE                        # MIT License
├── README.md                      # Project documentation
├── collect_data.py                # Multi-person HTTP tracker, REST API & 2D Web UI
├── csi_dataset.csv                # 1,500-row labeled CSI amplitude feature dataset
├── csi_visualizer.py              # Real-time 2D Matplotlib serial CSI plotter
├── esp32_csi_dashboard.py         # Cyberpunk-themed Tkinter 3D CSI desktop dashboard
└── requirements.txt               # Python package dependencies
```

---

## System Architecture

```mermaid
flowchart LR
    subgraph Serial_Mode["Serial Sensing Mode (Single ESP32)"]
        ESP["ESP32 over USB Serial\n(115200 baud, CSI,... lines)"]
        ESP --> VIZ["csi_visualizer.py\n2D Plot + EMA Presence Score"]
        ESP --> D3D["esp32_csi_dashboard.py\n3D Tkinter + Matplotlib GUI"]
    end

    subgraph Network_Mode["Multi-Node Tracking Mode (3 ESP32 Anchors)"]
        N1["ESP32-1 (0.5m, 0.5m)"] -->|POST /api/csi| SRV["collect_data.py\nThreadingHTTPServer :5000"]
        N2["ESP32-2 (7.5m, 0.5m)"] -->|POST /api/csi| SRV
        N3["ESP32-3 (4.0m, 5.5m)"] -->|POST /api/csi| SRV
        DEMO["Built-in Demo Simulator\n(3 simulated movers)"] -.-> SRV
        SRV -->|GET / & GET /api/status| WEB["Browser 2D Room Map\n(http://localhost:5000)"]
    end
```

---

## Prerequisites & Hardware Setup

- **Python:** 3.9 or higher recommended
- **Hardware (for live serial/network sensing):**
  - 1× ESP32 board connected via USB (for `esp32_csi_dashboard.py` or `csi_visualizer.py`), **or**
  - Up to 3× ESP32 nodes posting JSON telemetry to `collect_data.py` (demo mode works without hardware).
- **Expected Serial Output Format (for `esp32_csi_dashboard.py` & `csi_visualizer.py`):**
  Lines sent at `115200` baud starting with `CSI,`, followed by an initial integer value and interleaved `I, Q` integer pairs:

  ```text
  CSI,<meta_or_len>,<I0>,<Q0>,<I1>,<Q1>,...
  ```

---

## Installation

1. **Clone the repository:**

   ```bash
   git clone https://github.com/princekumar699/ESP32-CSI-Sense.git
   cd ESP32-CSI-Sense
   ```

2. **Create and activate a virtual environment (recommended):**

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

   > **Note (Linux):** `esp32_csi_dashboard.py` uses `tkinter`. On Debian/Ubuntu, install it if missing with `sudo apt-get install python3-tk`.

---

## Usage

### 1. 3D Serial Sensing Dashboard (`esp32_csi_dashboard.py`)

Connect your ESP32 via USB, verify the COM port (`COM3` by default, or `/dev/ttyUSB0` on Linux), and launch:

```bash
python esp32_csi_dashboard.py
```

- Keep the sensing area empty during the initial **10-second calibration** window (`CALIBRATION_SECONDS = 10`).
- Once calibrated, the 3D scene displays expanding signal ripples from the ESP32 node and renders a 3D person indicator when presence or movement exceeds the configured thresholds.
- Click **REFRESH SYSTEM** in the top bar to reset calibration and reconnect the serial port.

### 2. 2D Serial Amplitude Visualizer (`csi_visualizer.py`)

```bash
python csi_visualizer.py
```

- Connects to `COM3` at `115200` baud.
- Calibrates over **15 seconds** (`CALIBRATION_TIME = 15`), printing the median baseline and natural noise floor.
- Plots the last 400 CSI packet amplitudes in real time while printing `Signal`, `Difference`, `Score`, and `AREA EMPTY` / `PERSON PRESENT` in the terminal.

### 3. Multi-Person Web Tracker & HTTP Server (`collect_data.py`)

> **Note:** Despite its filename, `collect_data.py` is the **CSI Sense Multi-Person Tracker** HTTP server and browser dashboard (no external packages required).

```bash
python collect_data.py
```

Then open **http://localhost:5000** in your browser.

- Starts with **Demo Mode ON** (`system_data["demo"] = True`), simulating 3 people moving inside an `8.0m × 6.0m` room monitored by `ESP32-1`, `ESP32-2`, and `ESP32-3`.
- To feed real ESP32 measurements, disable demo mode via `POST /api/demo` and stream node observations to `POST /api/csi`. See [docs/API.md](docs/API.md).

### 4. Windows Launcher (`CSI_Sense_Launcher.bat`)

Double-click `CSI_Sense_Launcher.bat` on Windows to launch the system:

```bat
start "" http://localhost:5000
python esp32_csi_dashboard.py
```

> **Tip:** `CSI_Sense_Launcher.bat` changes directory to `C:\ESP32_CSI`, opens `http://localhost:5000`, and starts `esp32_csi_dashboard.py`. If you also want the web UI at `http://localhost:5000` active, run `python collect_data.py` in a separate terminal (or adjust the batch file to launch `collect_data.py` alongside the 3D dashboard).

---

## Configuration Reference

| Script | Constant | Default | Description |
| --- | --- | --- | --- |
| `esp32_csi_dashboard.py` | `COM_PORT` | `"COM3"` | Serial port of the ESP32 receiver |
| `esp32_csi_dashboard.py` | `BAUD_RATE` | `115200` | Serial baud rate |
| `esp32_csi_dashboard.py` | `CALIBRATION_SECONDS` | `10` | Empty-room baseline collection window (s) |
| `esp32_csi_dashboard.py` | `WINDOW_SIZE` | `20` | Rolling sample window size |
| `esp32_csi_dashboard.py` | `PRESENCE_THRESHOLD` | `2.5` | Deviation threshold for `PERSON PRESENT` |
| `esp32_csi_dashboard.py` | `MOVEMENT_THRESHOLD` | `5.0` | Deviation threshold for `PERSON MOVING` |
| `csi_visualizer.py` | `COM_PORT` | `"COM3"` | Serial port of the ESP32 receiver |
| `csi_visualizer.py` | `CALIBRATION_TIME` | `15` | Baseline calibration duration (s) |
| `csi_visualizer.py` | `PRESENCE_THRESHOLD` | `5.0` | Smoothed score threshold for presence |
| `csi_visualizer.py` | `GRAPH_POINTS` | `400` | Number of packets shown on the 2D plot |
| `collect_data.py` | `HOST` / `PORT` | `"0.0.0.0"` / `5000` | HTTP server bind address and port |
| `collect_data.py` | `ROOM_WIDTH` / `ROOM_HEIGHT` | `8.0` / `6.0` | Tracking room dimensions in meters |
| `collect_data.py` | `CLUSTER_DISTANCE` | `1.25` | Spatial clustering radius in meters |
| `collect_data.py` | `MAX_PEOPLE` | `10` | Maximum tracked targets returned |

---

## HTTP API Summary

Served by `collect_data.py` on port `5000`:

| Method | Endpoint | Description |
| --- | --- | --- |
| `GET` | `/` | Serves the 2D CSI Sense HTML/JS room dashboard |
| `GET` | `/api/status` | Returns tracked `people`, `nodes`, `room` dimensions, and `timestamp` |
| `POST` | `/api/csi` | Ingests a JSON observation `{ "node", "signal", "activity", "x", "y" }` |
| `POST` | `/api/demo` | Enables or disables demo simulation `{ "enabled": true \| false }` |

Full payload examples and curl/PowerShell commands are in [docs/API.md](docs/API.md).

---

## Dataset (`csi_dataset.csv`)

- **Rows:** 1,500 labeled samples (`1,501` lines including header)
- **Columns:** `mean`, `std`, `median`, `max`, `min`, `label`
- **Labels:** 3 numeric classes (`0`, `1`, `2`), arranged in contiguous 500-row blocks in the CSV.

See [docs/DATASET.md](docs/DATASET.md) for feature details and sample loading code.

---

## Documentation

- [docs/API.md](docs/API.md) — HTTP REST endpoints and Serial `CSI,...` frame specification
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — Signal processing, calibration math, and multi-node clustering
- [docs/DATASET.md](docs/DATASET.md) — Dataset structure and ML usage guide
- [CONTRIBUTING.md](CONTRIBUTING.md) — How to contribute and test changes

---

## Contributing

Contributions, bug reports, and feature requests are welcome! Please read [CONTRIBUTING.md](CONTRIBUTING.md) before opening a pull request.

---

## Author

**Prince Kumar** — [@princekumar699](https://github.com/princekumar699)

---

## License

This project is licensed under the MIT License — see [LICENSE](LICENSE) for details.
