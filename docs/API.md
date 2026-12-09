# API & Serial Protocol Specification

This document specifies both the **HTTP REST API** exposed by `collect_data.py` and the **Serial CSI Line Protocol** consumed by `esp32_csi_dashboard.py` and `csi_visualizer.py`.

---

## 1. HTTP REST API (`collect_data.py`)

- **Default Base URL:** `http://localhost:5000` (`HOST = "0.0.0.0"`, `PORT = 5000`)
- **CORS:** Responses from `send_json()` include `Access-Control-Allow-Origin: *`.

### `GET /`

Returns the embedded HTML/CSS/JavaScript 2D room tracking dashboard (`text/html`).

---

### `GET /api/status`

Returns the current room configuration, anchor node states, and clustered tracked people.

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
      "status": "MOVING"
    }
  ],
  "nodes": {
    "ESP32-1": {
      "x": 0.5,
      "y": 0.5,
      "signal": -44.2,
      "activity": 28.1,
      "connected": true,
      "last_seen": 1787228000.12
    },
    "ESP32-2": {
      "x": 7.5,
      "y": 0.5,
      "signal": -58.9,
      "activity": 22.4,
      "connected": true,
      "last_seen": 1787228000.12
    },
    "ESP32-3": {
      "x": 4.0,
      "y": 5.5,
      "signal": -53.1,
      "activity": 31.0,
      "connected": true,
      "last_seen": 1787228000.12
    }
  },
  "room": {
    "width": 8.0,
    "height": 6.0
  },
  "timestamp": 1787228000.12
}
```

**Person Status Rule:**
- `"MOVING"` when `cluster["energy"] > 20`
- `"STATIONARY"` otherwise

---

### `POST /api/csi`

Ingests a CSI observation from one of the configured anchor nodes (`ESP32-1`, `ESP32-2`, `ESP32-3`).

**Request Body (`application/json`):**

| Field | Type | Required | Default | Description |
| --- | --- | --- | --- | --- |
| `node` | `string` | Yes | — | Must be `"ESP32-1"`, `"ESP32-2"`, or `"ESP32-3"` |
| `signal` | `number` | No | `-60` | Signal strength (e.g., RSSI/CSI dBm) |
| `activity` | `number` | No | `0` | Motion/activity energy metric |
| `x` | `number` | No | Node `x` | Estimated target X position in meters (clamped to `[0, 8.0]`) |
| `y` | `number` | No | Node `y` | Estimated target Y position in meters (clamped to `[0, 6.0]`) |

**Example Request (curl):**

```bash
curl -X POST http://localhost:5000/api/csi \
  -H "Content-Type: application/json" \
  -d '{"node": "ESP32-1", "signal": -45, "activity": 31, "x": 2.5, "y": 3.2}'
```

**Example Request (PowerShell):**

```powershell
Invoke-RestMethod -Uri "http://localhost:5000/api/csi" `
  -Method Post `
  -ContentType "application/json" `
  -Body '{"node":"ESP32-1","signal":-45,"activity":31,"x":2.5,"y":3.2}'
```

**Response (`200 OK`):**

```json
{ "success": true }
```

If `node` is unknown, returns `{ "success": false }`.

---

### `POST /api/demo`

Enables or disables the background 3-person demo simulation (`demo_loop`).

**Request Body (`application/json`):**

```json
{ "enabled": false }
```

**Response (`200 OK`):**

```json
{ "success": true, "demo": false }
```

---

## 2. Serial CSI Line Protocol (`esp32_csi_dashboard.py` & `csi_visualizer.py`)

Both serial-based scripts open `COM_PORT` (`"COM3"` by default) at `115200` baud and parse UTF-8 newline-terminated lines matching:

```text
CSI,<first_value>,<I0>,<Q0>,<I1>,<Q1>,...,<In>,<Qn>
```

### Parsing Rules

1. Lines not starting with `"CSI,"` are ignored.
2. The `"CSI,"` prefix is stripped and remaining comma-separated tokens are parsed as integers.
3. The first integer (`values[0]`) is skipped; `values[1:]` is paired into `(I, Q)` subcarrier components.
4. Per-subcarrier amplitude is computed as $\sqrt{I^2 + Q^2}$.
5. Minimum length requirements:
   - `csi_visualizer.py`: requires at least 3 integers (`len(values) >= 3`) and at least one `(I, Q)` pair.
   - `esp32_csi_dashboard.py`: requires at least 5 integers (`len(values) >= 5`) and at least 5 computed amplitude values (`amp.size >= 5`).
