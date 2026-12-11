"""
Shared CSI packet parsing and signal-processing primitives for ESP32 CSI Sense.

Supports:
1. Custom project stream: ``CSI,<meta_or_len>,<v0>,<v1>,...``
2. Standard Espressif esp-csi / ESP32-CSI-Tool stream: ``CSI_DATA,...``
3. Optional node prefix: ``NODE=<id>;CSI,...`` or ``NODE=<id>;CSI_DATA,...``

All detection logic in this module uses calibrated statistical baselines
(median + Median Absolute Deviation) and sliding-window heuristics. It is NOT
a trained machine-learning model.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import math
import re
import time
from typing import Optional

import numpy as np


_BRACKET_ARRAY_RE = re.compile(r"\[([^\]]+)\]")
_NODE_PREFIX_RE = re.compile(r"^NODE=([A-Za-z0-9_.:-]+);(.*)$")


@dataclass
class CSIPacket:
    """Parsed CSI packet with preserved RF metadata and amplitude statistics."""

    node_id: str
    format_type: str
    timestamp: float
    device_timestamp: Optional[int]
    rssi: Optional[int]
    noise_floor: Optional[int]
    channel: Optional[int]
    csi_len: Optional[int]
    first_word_invalid: bool
    total_subcarriers: int
    valid_subcarriers: int
    amp_mean: float
    amp_std: float
    amp_median: float
    amp_iqr: float
    amp_max: float
    amp_min: float
    phase_std: Optional[float]

    # Backward-compatible dict-style keys expected by existing dashboard code
    @property
    def median(self) -> float:
        return self.amp_median

    @property
    def std(self) -> float:
        return self.amp_std


def _sanitize_linear_phase(pairs: np.ndarray) -> Optional[float]:
    """
    Experimental linear phase sanitization across subcarriers.

    ESP32 hardware stores signed int8 CSI pairs as (imag, real) = (Q, I).
    Raw phase contains carrier/sampling frequency offsets (CFO/SFO); removing
    the best-fit linear trend across subcarrier indices reduces linear phase
    slope drift. Returns residual phase std in radians, or None if too few
    subcarriers exist.
    """
    if len(pairs) < 6:
        return None
    raw_phase = np.arctan2(pairs[:, 0], pairs[:, 1])
    unwrapped = np.unwrap(raw_phase)
    idx = np.arange(len(unwrapped), dtype=float)
    slope, intercept = np.polyfit(idx, unwrapped, 1)
    residual = unwrapped - (slope * idx + intercept)
    return float(np.std(residual))


def _compute_stats(
    raw_values: list[int],
    *,
    node_id: str,
    format_type: str,
    timestamp: float,
    device_timestamp: Optional[int] = None,
    rssi: Optional[int] = None,
    noise_floor: Optional[int] = None,
    channel: Optional[int] = None,
    csi_len: Optional[int] = None,
    first_word_invalid: bool = False,
    min_valid_subcarriers: int = 5,
) -> Optional[CSIPacket]:
    """Convert raw interleaved CSI integers into validated CSIPacket stats."""
    usable = (len(raw_values) // 2) * 2
    if usable < 2:
        return None

    pairs = np.asarray(raw_values[:usable], dtype=float).reshape(-1, 2)

    # In ESP-IDF wifi_csi_info_t, when first_word_invalid is non-zero, the
    # first 4 bytes (2 subcarrier I/Q pairs) of the buffer are invalid.
    if first_word_invalid and len(pairs) > 2:
        pairs = pairs[2:]

    total_subcarriers = int(len(pairs))
    amp = np.sqrt(pairs[:, 0] ** 2 + pairs[:, 1] ** 2)

    # Filter out null / guard / zero-padded subcarriers (I == 0 and Q == 0)
    # so they do not artificially force min=0 and bias mean/std downward.
    valid_mask = amp > 0.0
    valid_amp = amp[valid_mask]
    valid_pairs = pairs[valid_mask]

    if valid_amp.size < min_valid_subcarriers:
        return None

    q75, q25 = np.percentile(valid_amp, [75, 25])
    phase_std = _sanitize_linear_phase(valid_pairs)

    return CSIPacket(
        node_id=node_id,
        format_type=format_type,
        timestamp=timestamp,
        device_timestamp=device_timestamp,
        rssi=rssi,
        noise_floor=noise_floor,
        channel=channel,
        csi_len=csi_len,
        first_word_invalid=first_word_invalid,
        total_subcarriers=total_subcarriers,
        valid_subcarriers=int(valid_amp.size),
        amp_mean=float(np.mean(valid_amp)),
        amp_std=float(np.std(valid_amp)),
        amp_median=float(np.median(valid_amp)),
        amp_iqr=float(q75 - q25),
        amp_max=float(np.max(valid_amp)),
        amp_min=float(np.min(valid_amp)),
        phase_std=phase_std,
    )


def _safe_int(token: str) -> Optional[int]:
    try:
        return int(token.strip())
    except (ValueError, AttributeError):
        return None


def parse_csi_line(
    line: str,
    default_node: str = "ESP32-1",
    min_valid_subcarriers: int = 5,
    timestamp: Optional[float] = None,
) -> Optional[CSIPacket]:
    """
    Parse one serial CSI line into a CSIPacket, or return None if invalid.

    Supported formats:
    - ``CSI,<meta_or_len>,<v0>,<v1>,...``
    - ``CSI_DATA,<type_or_seq>,<mac>,<rssi>,<rate>,<sig_mode>,<mcs>,...,<len>,<first_word>,"[v0,v1,...]"``
    - Optional leading ``NODE=<id>;`` tag on either format.
    """
    if not isinstance(line, str):
        return None

    text = line.strip()
    if not text:
        return None

    now = time.time() if timestamp is None else timestamp
    node_id = default_node

    node_match = _NODE_PREFIX_RE.match(text)
    if node_match:
        node_id = node_match.group(1)
        text = node_match.group(2).strip()

    # Format 1: Standard Espressif esp-csi / ESP32-CSI-Tool CSI_DATA line
    if text.startswith("CSI_DATA,"):
        bracket_match = _BRACKET_ARRAY_RE.search(text)
        if not bracket_match:
            return None

        array_body = bracket_match.group(1)
        raw_values: list[int] = []
        for tok in re.split(r"[\s,]+", array_body.strip()):
            if not tok:
                continue
            val = _safe_int(tok)
            if val is None:
                return None
            raw_values.append(val)

        prefix_part = text[: bracket_match.start()].rstrip('," ')
        meta_fields = [f.strip().strip('"') for f in prefix_part.split(",")]

        # Detect compact 8-column firmware format (firmware/main/main.c):
        # 0:CSI_DATA, 1:node_id, 2:timestamp, 3:rssi, 4:noise_floor,
        # 5:channel, 6:len, 7:first_word_invalid
        if len(meta_fields) == 8 and ":" not in meta_fields[2]:
            raw_node = meta_fields[1]
            if not node_match and raw_node:
                node_id = (
                    f"ESP32-{raw_node}" if raw_node.isdigit() else raw_node
                )
            device_ts = _safe_int(meta_fields[2])
            rssi = _safe_int(meta_fields[3])
            noise_floor = _safe_int(meta_fields[4])
            channel = _safe_int(meta_fields[5])
            csi_len = _safe_int(meta_fields[6])
            first_word_invalid = bool(_safe_int(meta_fields[7]) or 0)
        else:
            # Expected 24-column esp-csi order:
            # 0:CSI_DATA, 1:type/seq, 2:mac, 3:rssi, 4:rate, 5:sig_mode, 6:mcs,
            # 7:bandwidth, 8:smoothing, 9:not_sounding, 10:aggregation, 11:stbc,
            # 12:fec_coding, 13:sgi, 14:noise_floor, 15:ampdu_cnt, 16:channel,
            # 17:secondary_channel, 18:local_timestamp, 19:ant, 20:sig_len,
            # 21:rx_state, 22:len, 23:first_word_invalid
            rssi = _safe_int(meta_fields[3]) if len(meta_fields) > 3 else None
            noise_floor = _safe_int(meta_fields[14]) if len(meta_fields) > 14 else None
            channel = _safe_int(meta_fields[16]) if len(meta_fields) > 16 else None
            device_ts = _safe_int(meta_fields[18]) if len(meta_fields) > 18 else None
            csi_len = _safe_int(meta_fields[22]) if len(meta_fields) > 22 else None
            first_word_val = _safe_int(meta_fields[23]) if len(meta_fields) > 23 else 0
            first_word_invalid = bool(first_word_val)

            # If a custom node label appears in field 1 (non-numeric, non-generic),
            # preserve it unless NODE= was explicitly supplied.
            if (
                not node_match
                and len(meta_fields) > 1
                and meta_fields[1]
                and not meta_fields[1].isdigit()
                and meta_fields[1].upper() != "CSI_DATA"
            ):
                node_id = meta_fields[1]

        return _compute_stats(
            raw_values,
            node_id=node_id,
            format_type="CSI_DATA",
            timestamp=now,
            device_timestamp=device_ts,
            rssi=rssi,
            noise_floor=noise_floor,
            channel=channel,
            csi_len=csi_len,
            first_word_invalid=first_word_invalid,
            min_valid_subcarriers=min_valid_subcarriers,
        )

    # Format 2: Legacy custom stream: CSI,<header_or_len>,<v0>,<v1>,...
    if text.startswith("CSI,"):
        tokens = [tok.strip() for tok in text[4:].split(",") if tok.strip()]
        if len(tokens) < 3:
            return None

        parsed_ints: list[int] = []
        for tok in tokens:
            val = _safe_int(tok)
            if val is None:
                return None
            parsed_ints.append(val)

        header_val = parsed_ints[0]
        payload = parsed_ints[1:]
        csi_len = header_val if header_val == len(payload) else None

        return _compute_stats(
            payload,
            node_id=node_id,
            format_type="CSI",
            timestamp=now,
            csi_len=csi_len,
            first_word_invalid=False,
            min_valid_subcarriers=min_valid_subcarriers,
        )

    return None


@dataclass
class SensingState:
    """Output snapshot produced by CSISignalProcessor on each packet."""

    status: str
    signal: float
    baseline: Optional[float]
    noise_floor: float
    deviation: float
    motion: float
    ema_score: float
    confidence: float
    presence_threshold: float
    movement_threshold: float
    packet_count: int
    outliers_rejected: int
    calibration_progress: float
    is_outlier: bool = False


class CSISignalProcessor:
    """
    Calibrated statistical detector for empty / stationary / moving states.

    Design notes:
    - Calibration begins on the *first received valid packet* rather than
      process startup so delayed serial connections never skip calibration.
    - Empty-room noise is estimated using 1.4826 * MAD (robust sigma).
    - Stationary presence uses baseline deviation; movement uses sliding-window
      temporal standard deviation so a still person close to a link is not
      misclassified purely from high amplitude offset.
    """

    def __init__(
        self,
        calibration_seconds: float = 10.0,
        min_calibration_samples: int = 15,
        window_size: int = 20,
        min_presence_threshold: float = 2.5,
        min_movement_threshold: float = 1.5,
        adaptive_thresholds: bool = True,
        presence_sigma_k: float = 3.5,
        movement_sigma_k: float = 2.5,
        outlier_sigma_k: float = 8.0,
        ema_alpha: float = 0.15,
    ) -> None:
        self.calibration_seconds = max(1.0, float(calibration_seconds))
        self.min_calibration_samples = max(5, int(min_calibration_samples))
        self.window_size = max(5, int(window_size))
        self.min_presence_threshold = float(min_presence_threshold)
        self.min_movement_threshold = float(min_movement_threshold)
        self.adaptive_thresholds = bool(adaptive_thresholds)
        self.presence_sigma_k = float(presence_sigma_k)
        self.movement_sigma_k = float(movement_sigma_k)
        self.outlier_sigma_k = float(outlier_sigma_k)
        self.ema_alpha = min(1.0, max(0.01, float(ema_alpha)))

        self.reset()

    def reset(self) -> None:
        self.packet_count = 0
        self.outliers_rejected = 0
        self.calibration_start: Optional[float] = None
        self.baseline_samples: list[float] = []
        self.baseline: Optional[float] = None
        self.noise_sigma: float = 0.0
        self.baseline_motion: float = 0.0
        self.samples: deque[float] = deque(maxlen=self.window_size)
        self._pending_outliers: list[float] = []
        self.ema_score: float = 0.0
        self.presence_threshold = self.min_presence_threshold
        self.movement_threshold = self.min_movement_threshold
        self.last_status = "CALIBRATING"

    def _finalize_calibration(self) -> None:
        arr = np.asarray(self.baseline_samples, dtype=float)
        baseline_med = float(np.median(arr))
        mad = float(np.median(np.abs(arr - baseline_med)))
        # Scale MAD to Gaussian-equivalent standard deviation
        noise_sigma = 1.4826 * mad

        # Estimate empty-room temporal std across rolling windows if available
        if len(arr) >= self.window_size:
            win_stds = [
                float(np.std(arr[i : i + self.window_size]))
                for i in range(0, len(arr) - self.window_size + 1)
            ]
            baseline_motion = float(np.median(win_stds))
        else:
            baseline_motion = float(np.std(arr))

        self.baseline = baseline_med
        self.noise_sigma = noise_sigma
        self.baseline_motion = baseline_motion

        if self.adaptive_thresholds:
            self.presence_threshold = max(
                self.min_presence_threshold,
                self.presence_sigma_k * noise_sigma,
            )
            self.movement_threshold = max(
                self.min_movement_threshold,
                self.movement_sigma_k * max(noise_sigma, baseline_motion),
            )
        else:
            self.presence_threshold = self.min_presence_threshold
            self.movement_threshold = self.min_movement_threshold

    def update(self, packet: CSIPacket, use_mean: bool = False) -> SensingState:
        now = packet.timestamp
        signal = packet.amp_mean if use_mean else packet.amp_median
        self.packet_count += 1

        if self.calibration_start is None:
            self.calibration_start = now

        # Phase 1: Empty-room baseline calibration
        if self.baseline is None:
            self.baseline_samples.append(signal)
            self.samples.append(signal)
            elapsed = max(0.0, now - self.calibration_start)
            time_prog = min(1.0, elapsed / self.calibration_seconds)
            count_prog = min(
                1.0, len(self.baseline_samples) / self.min_calibration_samples
            )
            progress = min(time_prog, count_prog)

            if (
                elapsed >= self.calibration_seconds
                and len(self.baseline_samples) >= self.min_calibration_samples
            ):
                self._finalize_calibration()
            else:
                self.last_status = "CALIBRATING"
                return SensingState(
                    status="CALIBRATING",
                    signal=signal,
                    baseline=None,
                    noise_floor=0.0,
                    deviation=0.0,
                    motion=0.0,
                    ema_score=0.0,
                    confidence=0.0,
                    presence_threshold=self.presence_threshold,
                    movement_threshold=self.movement_threshold,
                    packet_count=self.packet_count,
                    outliers_rejected=self.outliers_rejected,
                    calibration_progress=progress,
                )

        # Phase 2: Post-calibration outlier guard
        # Reject isolated 1-2 packet spikes, but admit sustained step shifts (3+ packets)
        # so real entry/exit transitions are never blocked.
        is_outlier = False
        if len(self.samples) >= 5:
            recent_med = float(np.median(self.samples))
            recent_mad = float(np.median(np.abs(np.asarray(self.samples) - recent_med)))
            scale = max(1.4826 * recent_mad, self.noise_sigma, 1.0)
            if abs(signal - recent_med) > self.outlier_sigma_k * scale:
                self._pending_outliers.append(signal)
                if len(self._pending_outliers) < 3:
                    is_outlier = True
                    self.outliers_rejected += 1
                else:
                    # Sustained shift: undo tentative outlier counts and admit values
                    self.outliers_rejected = max(0, self.outliers_rejected - 2)
                    for val in self._pending_outliers:
                        self.samples.append(val)
                    self._pending_outliers.clear()
            else:
                self._pending_outliers.clear()
                self.samples.append(signal)
        else:
            self.samples.append(signal)

        window = np.asarray(self.samples, dtype=float)
        window_median = float(np.median(window))
        deviation = abs(window_median - self.baseline)
        motion = float(np.std(window))

        inst_diff = abs(signal - self.baseline) if not is_outlier else deviation
        self.ema_score = (
            (1.0 - self.ema_alpha) * self.ema_score + self.ema_alpha * inst_diff
        )

        # Wait until sliding window has enough samples for reliable std/median
        if len(self.samples) < min(self.window_size, 5):
            status = "CALIBRATING"
            confidence = 0.0
        elif motion >= self.movement_threshold:
            status = "PERSON MOVING"
            confidence = min(
                1.0,
                max(
                    motion / max(self.movement_threshold * 1.5, 1e-6),
                    deviation / max(self.presence_threshold * 1.5, 1e-6),
                ),
            )
        elif deviation >= self.presence_threshold or self.ema_score >= self.presence_threshold:
            status = "STATIONARY PRESENCE"
            confidence = min(
                1.0,
                max(deviation, self.ema_score) / max(self.presence_threshold * 1.5, 1e-6),
            )
        else:
            status = "AREA EMPTY"
            confidence = max(
                0.0,
                1.0 - max(deviation / max(self.presence_threshold, 1e-6), motion / max(self.movement_threshold, 1e-6)),
            )

        self.last_status = status
        return SensingState(
            status=status,
            signal=signal,
            baseline=self.baseline,
            noise_floor=self.noise_sigma,
            deviation=deviation,
            motion=motion,
            ema_score=self.ema_score,
            confidence=confidence,
            presence_threshold=self.presence_threshold,
            movement_threshold=self.movement_threshold,
            packet_count=self.packet_count,
            outliers_rejected=self.outliers_rejected,
            calibration_progress=1.0,
            is_outlier=is_outlier,
        )


def list_serial_ports() -> list[str]:
    """Return available serial port device names (empty list if pyserial missing)."""
    try:
        from serial.tools import list_ports

        return [p.device for p in list_ports.comports()]
    except Exception:
        return []
