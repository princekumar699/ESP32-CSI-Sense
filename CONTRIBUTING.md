# Contributing to ESP32 CSI Sense

Thank you for your interest in contributing to **ESP32 CSI Sense**!

## Getting Started

1. Fork the repository and clone your fork locally.
2. Create a Python virtual environment and install dependencies:
   ```bash
   python -m venv .venv
   pip install -r requirements.txt
   ```
3. Create a feature or fix branch:
   ```bash
   git checkout -b feat/your-feature-name
   ```

## Local Testing Tips

- **Unit & Server Tests (No Hardware Required):**
  ```bash
  python -m unittest discover -s tests -v
  ```
- **Web Dashboard & HTTP API (Demo Mode):**
  - Run `python collect_data.py` and open `http://127.0.0.1:5000` to test the multi-node tracking UI and HTTP API.
  - Send test telemetry via `POST /api/csi` (see [docs/API.md](docs/API.md)).
- **With ESP32 Hardware:**
  - Build and flash [firmware/main/main.c](firmware/main/main.c) (`idf.py build flash`), or use an `esp-csi` / custom `CSI,` firmware.
  - Pass your serial port via `--port COMx` (or select it in the `esp32_csi_dashboard.py` dropdown).
  - Verify your firmware emits newline-delimited `CSI_DATA,...` or `CSI,...` frames at `115200` baud.

## Code Guidelines

- Keep scripts compatible with Python 3.9+.
- Avoid adding heavy dependencies when the Python standard library suffices (for example, `collect_data.py` intentionally runs with zero third-party packages).
- Update `README.md` and `docs/` if you change configuration constants, endpoints, or serial packet formats.

## Submitting a Pull Request

1. Keep commits focused and descriptive.
2. Verify that edited Python files start cleanly without syntax or runtime errors.
3. Open a pull request describing what changed, why, and how you tested it.
