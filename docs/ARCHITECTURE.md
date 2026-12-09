# System Architecture & Signal Processing

This document explains how the three Python modules process CSI data, calibrate room baselines, and track targets.

---

## 1. Serial CSI Feature Extraction

Both `csi_visualizer.py` and `esp32_csi_dashboard.py` extract subcarrier magnitudes from raw interleaved I/Q integer payloads:

$$A_k = \sqrt{I_k^2 + Q_k^2}$$

- **`csi_visualizer.py` (`process_csi`)** summarizes each packet by its **mean amplitude** across all `(I, Q)` pairs.
- **`esp32_csi_dashboard.py` (`parse_csi_line`)** summarizes each packet by both **median amplitude** (`"median"`) and **standard deviation** (`"std"`), using the median for robust presence/movement detection.

---

## 2. Empty-Room Calibration & Classification

### 2D Visualizer (`csi_visualizer.py`)

1. **Calibration (`CALIBRATION_TIME = 15` s):**
   - Collects packet mean amplitudes into `baseline_values`.
   - Computes `baseline = np.median(baseline_values)`.
   - Estimates the natural noise floor using median absolute deviation: `noise = np.median(np.abs(baseline_values - baseline))`.
2. **Exponential Moving Average (EMA):**
   - `difference = abs(amplitude - baseline)`
   - `presence_score = 0.9 * presence_score + 0.1 * difference`
3. **Decision:**
   - `PERSON PRESENT` if `presence_score > PRESENCE_THRESHOLD` (`5.0`), otherwise `AREA EMPTY`.

### 3D Tkinter Dashboard (`esp32_csi_dashboard.py`)

1. **Threading Model:**
   - `SerialReader` (`threading.Thread`, daemon) reads serial lines and pushes `("connected", None)`, `("csi", sample)`, `("error", msg)`, or `("disconnected", None)` events into a `queue.Queue`.
   - The Tkinter main loop drains the queue every `50 ms` (`process_queue`) and redraws the 3D Matplotlib scene every `120 ms` (`update_3d`).
2. **Calibration (`CALIBRATION_SECONDS = 10` s):**
   - Collects median packet amplitudes into `baseline_samples`, then computes `self.baseline = np.median(baseline_samples)`.
3. **Sliding Window Classification (`WINDOW_SIZE = 20`):**
   - `window_median = np.median(samples)`
   - `deviation = abs(window_median - self.baseline)`
   - `motion = np.std(samples)`
   - **State mapping:**
     - `deviation >= MOVEMENT_THRESHOLD` (`5.0`) -> `PERSON MOVING`
     - `deviation >= PRESENCE_THRESHOLD` (`2.5`) -> `PERSON PRESENT`
     - Otherwise -> `AREA EMPTY`
   - Confidence is normalized as `min(1.0, deviation / (MOVEMENT_THRESHOLD * 1.5))`.

---

## 3. Multi-Node Tracking & Clustering (`collect_data.py`)

`collect_data.py` coordinates observations across three fixed anchor coordinates in an `8.0m × 6.0m` room:

- `ESP32-1`: `(0.5, 0.5)`
- `ESP32-2`: `(7.5, 0.5)`
- `ESP32-3`: `(4.0, 5.5)`

### Processing Pipeline (`process_people`)

1. **Retention Window:** Discards observations older than `2.0` seconds (`current_time - obs["timestamp"] < 2.0`), capping each node's buffer to the latest `100` samples.
2. **Greedy Spatial Clustering (`cluster_people`):**
   - Iterates over all active points across nodes.
   - Assigns each point to the nearest existing cluster centroid if Euclidean distance $\le$ `CLUSTER_DISTANCE` (`1.25` m), updating the cluster's running mean `(x, y)` and mean `energy`.
   - Otherwise creates a new cluster.
3. **Target Output:**
   - Caps tracked people at `MAX_PEOPLE = 10`, assigning sequential IDs (`P01`, `P02`, ...) and setting `status` to `"MOVING"` when `energy > 20` or `"STATIONARY"` otherwise.
4. **Weighted Position Helper (`estimate_position`):**
   - Provides a prototype weighted centroid estimator using `weight = max(0.1, strength + 100)` across node measurements, clamped to `[0, ROOM_WIDTH]` and `[0, ROOM_HEIGHT]`.
