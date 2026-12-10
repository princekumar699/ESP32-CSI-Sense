# System Architecture & Signal Processing

This document explains the signal-processing math, calibration procedure, heuristic vs justified algorithms, and multi-node design.

---

## 1. CSI Feature Extraction (`csi_processing.py`)

For each subcarrier pair $(p_0, p_1)$ after optional `first_word_invalid` removal (first 2 pairs dropped when flagged):

$$A_k = \sqrt{p_{0,k}^2 + p_{1,k}^2}$$

Subcarriers with $A_k = 0$ (DC null and guard subcarriers) are masked out before computing summary statistics (`amp_mean`, `amp_median`, `amp_std`, `amp_iqr`, `amp_max`, `amp_min`).

### Experimental Phase Sanitization (`_sanitize_linear_phase`)
- ESP-IDF `wifi_csi_info_t.buf` stores `int8_t` pairs in `(imaginary, real)` order.
- Raw phase $\phi_k = \operatorname{atan2}(p_{0,k}, p_{1,k})$ is distorted by Carrier Frequency Offset (CFO) and Sampling Frequency Offset (SFO).
- `csi_processing.py` unwraps $\phi_k$ across valid subcarrier indices and subtracts a linear least-squares fit (`slope * idx + intercept`), returning the residual phase standard deviation `phase_std`.
- **Status:** *Experimental* — useful for research logging, not yet hardware-validated for detection.

---

## 2. Calibration & 4-State Heuristic Detector (`CSISignalProcessor`)

### Calibration (Scientifically Justified Robust Baseline)
1. Calibration starts on the **first valid CSI packet** (preventing missed calibration if serial connection or ESP32 boot takes longer than `CALIBRATION_SECONDS`).
2. Finishes only once **both** `elapsed >= calibration_seconds` AND `len(baseline_samples) >= min_calibration_samples` (`15`).
3. Computes:
   - `baseline = median(baseline_samples)` (robust to packet spikes)
   - `noise_sigma = 1.4826 * median(|baseline_samples - baseline|)` (MAD-based noise floor)
   - `baseline_motion = median(rolling_window_stds)`

### Outlier Guard & Adaptive Thresholds (Experimental Heuristics)
- **Outlier Rejection:** Incoming packets deviating more than `8.0 * max(recent_mad_sigma, noise_sigma, 1.0)` from the recent window median are flagged and excluded from the sliding window (`outliers_rejected` counter).
- **Thresholds (Configurable):**
  - `presence_threshold = max(min_presence_threshold, 3.5 * noise_sigma)`
  - `movement_threshold = max(min_movement_threshold, 2.5 * max(noise_sigma, baseline_motion))`
- **4-State Decision Logic:**
  1. `CALIBRATING`: Collecting empty-room baseline or filling initial sliding window.
  2. `PERSON MOVING`: Temporal sliding-window `std >= movement_threshold`.
  3. `STATIONARY PRESENCE`: `|median(window) - baseline| >= presence_threshold` (or EMA deviation `>= presence_threshold`) while temporal `std < movement_threshold`.
  4. `AREA EMPTY`: Both deviation and temporal motion below thresholds.

> **Why this is NOT AI/ML:** All four states come from deterministic robust statistics and configurable thresholds. Stationary presence relies on baseline stability and will drift if doors/furniture move or router AGC shifts.

---

## 3. Multi-Node Architecture (`collect_data.py`)

Three anchor coordinates are defined in an `8.0m × 6.0m` space (`ESP32-1`, `ESP32-2`, `ESP32-3`).

- **Synchronization:** `receive_csi_data()` accepts optional sender `timestamp` (used if within `±5s` of host time, else host receipt time) and `seq` (counts `dropped_seq` gaps per node).
- **Node Health:** Nodes with no telemetry for `> 5.0s` transition to `connected: false`. Observations older than `2.0s` are expired on every write and `/api/status` read.
- **Localization Honesty:**
  - When nodes only send `signal` + `activity` (no `x/y`), `process_people()` only synthesizes a position if `>= 2` nodes report positive activity within the `2.0s` window using `estimate_position()` (a coarse signal-weighted anchor centroid, tagged `source: "proximity_heuristic"`).
  - Real meter-level indoor localization requires dedicated calibration experiments (e.g., CSI fingerprinting, multi-link Fresnel attenuation tomography, or FTM/RTT ranging) and ground-truth camera/motion-capture benchmarks.
