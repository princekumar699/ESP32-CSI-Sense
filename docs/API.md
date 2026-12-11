# API & Serial Protocol Specification

This document specifies the **HTTP REST API** exposed by `collect_data.py` and the **Serial CSI Line Protocols** parsed by `csi_processing.py`.

---

## 1. HTTP REST API (`collect_data.py`)

- **Default Base URL:** `http://127.0.0.1:5000` (`HOST = "127.0.0.1"`, `PORT = 5000`; pass `--host 0.0.0.0` only when LAN ESP32 nodes must connect)
- **CORS:** Disabled by default (same-origin); pass `--cors-origin <origin>` if cross-origin browser access is needed.
- **Request Size Limit:** JSON `POST` bodies are capped at `65,536` bytes (`413 Payload Too Large` if exceeded, `400 Bad Request` on malformed headers/JSON).

### `GET /`

Serves the XSS-safe HTML/CSS/JavaScript 2D room view (`text/html; charset=utf-8`).

### `GET /api/status`

Expires stale observations (`> 2.0s` old), marks nodes offline after `5.0s` without packets, and returns a thread-safe snapshot.

**Example Response (`200 OK`):**

```json
{
  "people": [
    {
      "id": "P01",
      "x": 2.14,
      "y": 2.08,
      "activity": 27.45,
      "samples": 3,
      "status": "MOVING",
      "source": "demo_simulation"
    }
  ],
  "nodes": {
    "ESP32-1": {
      "x": 0.5,
      "y": 0.5,
      "signal": -44.2,
      "activity": 28.1,
      "connected": true,
      "last_seen": 1787228000.12,
      "packets": 42,
      "dropped_seq": 0,
      "last_seq": 42,
      "channel": 6,
      "noise_floor": -95.0
    }
  },
  "room": { "width": 8.0, "height": 6.0 },
  "demo": true,
  "timestamp": 1787228000.12
}
```

### `POST /api/csi`

Ingests telemetry from one of the configured anchor nodes (`ESP32-1`, `ESP32-2`, `ESP32-3`).

**Request Body (`application/json`):**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `node` | `string` | Yes | `"ESP32-1"`, `"ESP32-2"`, or `"ESP32-3"` |
| `signal` | `number` | No | Signal strength in dBm (default `-60.0`; must be finite) |
| `activity` | `number` | No | Activity/motion metric `>= 0` (default `0.0`; must be finite) |
| `x`, `y` | `number` | No | Optional coordinates in meters (clamped to `[0, 8.0]` × `[0, 6.0]`; omit if node does not localize) |
| `seq` | `int` | No | Optional monotonic sequence counter for packet-drop detection (`dropped_seq`) |
| `timestamp` | `number` | No | Optional sender epoch timestamp (used for sync if within ±5s of host clock) |
| `channel` | `int` | No | Optional Wi-Fi channel |
| `noise_floor` | `number` | No | Optional RF noise floor in dBm |

**Responses:**
- `200 OK`: `{"success": true}`
- `400 Bad Request`: `{"success": false, "error": "..."}`
- `413 Payload Too Large`: `{"success": false, "error": "..."}`

### `POST /api/demo`

Enables or disables the simulated 3-person demo loop (`{"enabled": true | false}`). Switching modes clears buffered observations so simulated and live points never mix.

---

## 2. Serial CSI Line Protocols (`csi_processing.py`)

Both `esp32_csi_dashboard.py`, `csi_visualizer.py`, and `record_csi_dataset.py` use `parse_csi_line()`, which accepts:

### Format A — Firmware Compact `CSI_DATA` (`firmware/main/main.c`)

At boot, the firmware prints a CSV header (`CSI_DATA_HEADER,...`, ignored by the parser) followed by 8-column packet lines:

```text
CSI_DATA,1,1234567,-45,-95,6,128,0,"[12,-4,8,15,...]"
```

Columns: `CSI_DATA, node_id, timestamp, rssi, noise_floor, channel, len, first_word_invalid, "[b0,b1,...]"`. Numeric `node_id` values (`1`, `2`, `3`) map automatically to `ESP32-1`, `ESP32-2`, `ESP32-3`.

### Format B — Standard Espressif `esp-csi` (`CSI_DATA,...`)

```text
CSI_DATA,1,24:6f:28:aa:bb:cc,-45,11,1,7,0,1,1,0,0,0,0,-95,0,6,0,1234567,0,84,0,128,0,"[12,-4,8,15,...]"
```

Both `CSI_DATA` formats preserve `rssi`, `noise_floor`, `channel`, `device_timestamp`, `csi_len`, and `first_word_invalid`. When `first_word_invalid` is non-zero, the first 4 bytes (2 subcarrier I/Q pairs) are discarded per ESP-IDF `wifi_csi_info_t` hardware behavior.

### Format C — Legacy Custom Stream (`CSI,...`)

```text
CSI,<len_or_meta>,<v0>,<v1>,<v2>,<v3>,...
```

Optionally prefix either format with `NODE=ESP32-2;` to tag multi-node serial streams.

### Subcarrier Validation Rules
1. Interleaved integers are reshaped into `(pair_0, pair_1)` subcarrier vectors.
2. Null/guard/zero-padded subcarriers (`amp == 0.0`) are filtered out before computing `amp_mean`, `amp_std`, `amp_median`, `amp_iqr`, `amp_max`, `amp_min`, and experimental `phase_std`.
3. Packets with fewer than `5` valid non-zero subcarriers are rejected (`None`).
