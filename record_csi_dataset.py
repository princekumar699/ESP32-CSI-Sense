"""
Reproducible ESP32 CSI Serial Logger & Multi-Node HTTP Bridge.

Records parsed CSI amplitude/phase features and RF metadata to a structured
CSV file (preserving session_id, timestamps, node_id, rssi, noise_floor,
channel, and non-zero subcarrier statistics) so future ML datasets avoid
session leakage and zero-subcarrier bias.

Optionally forwards live activity/signal summaries to ``collect_data.py`` via
``POST /api/csi``.
"""

import argparse
import csv
import json
import time
import urllib.request
import uuid

import serial
from serial.serialutil import SerialException

from csi_processing import CSISignalProcessor, parse_csi_line


CSV_HEADER = [
    "timestamp",
    "session_id",
    "node_id",
    "device_timestamp",
    "rssi",
    "noise_floor",
    "channel",
    "valid_subcarriers",
    "amp_mean",
    "amp_std",
    "amp_median",
    "amp_iqr",
    "amp_max",
    "amp_min_nonzero",
    "phase_std",
    "temporal_std",
    "label",
]


def _post_to_server(server_url, node_id, packet, state, seq):
    payload = {
        "node": node_id,
        "signal": packet.rssi if packet.rssi is not None else -60.0,
        "activity": round(state.motion * 10.0, 2),
        "seq": seq,
        "timestamp": packet.timestamp,
    }
    if packet.channel is not None:
        payload["channel"] = packet.channel
    if packet.noise_floor is not None:
        payload["noise_floor"] = packet.noise_floor

    req = urllib.request.Request(
        server_url.rstrip("/") + "/api/csi",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=1.0) as resp:
        resp.read()


def main():
    parser = argparse.ArgumentParser(
        description="Record labeled ESP32 CSI features to CSV and/or bridge to HTTP server"
    )
    parser.add_argument("--port", default="COM3", help="Serial COM port (e.g. COM3)")
    parser.add_argument("--baud", type=int, default=115200, help="Serial baud rate")
    parser.add_argument("--node-id", default="ESP32-1", help="Node identifier")
    parser.add_argument(
        "--label",
        default="unlabeled",
        help="Ground-truth class label (e.g. empty, stationary, moving)",
    )
    parser.add_argument(
        "--out",
        default="csi_recordings.csv",
        help="Output CSV path (appends if file already exists)",
    )
    parser.add_argument(
        "--duration",
        type=float,
        default=0.0,
        help="Recording duration in seconds (0 = run until Ctrl+C)",
    )
    parser.add_argument(
        "--server",
        default=None,
        help="Optional collect_data.py base URL (e.g. http://127.0.0.1:5000)",
    )
    args = parser.parse_args()

    session_id = uuid.uuid4().hex[:12]
    processor = CSISignalProcessor()

    try:
        ser = serial.Serial(args.port, args.baud, timeout=0.5)
    except SerialException as exc:
        print(f"ERROR opening {args.port}: {exc}")
        return 1

    write_header = False
    try:
        with open(args.out, "r", encoding="utf-8") as check_f:
            write_header = check_f.readline() == ""
    except FileNotFoundError:
        write_header = True

    start_time = time.time()
    seq = 0
    print(
        f"Recording session={session_id} node={args.node_id} "
        f"label={args.label} -> {args.out}"
    )

    try:
        with open(args.out, "a", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            if write_header:
                writer.writerow(CSV_HEADER)

            while True:
                if args.duration > 0 and (time.time() - start_time) >= args.duration:
                    break

                raw = ser.readline()
                if not raw:
                    continue

                line = raw.decode("utf-8", errors="ignore").strip()
                packet = parse_csi_line(line, default_node=args.node_id)
                if packet is None:
                    continue

                seq += 1
                state = processor.update(packet)

                writer.writerow(
                    [
                        f"{packet.timestamp:.6f}",
                        session_id,
                        packet.node_id,
                        packet.device_timestamp if packet.device_timestamp is not None else "",
                        packet.rssi if packet.rssi is not None else "",
                        packet.noise_floor if packet.noise_floor is not None else "",
                        packet.channel if packet.channel is not None else "",
                        packet.valid_subcarriers,
                        f"{packet.amp_mean:.6f}",
                        f"{packet.amp_std:.6f}",
                        f"{packet.amp_median:.6f}",
                        f"{packet.amp_iqr:.6f}",
                        f"{packet.amp_max:.6f}",
                        f"{packet.amp_min:.6f}",
                        f"{packet.phase_std:.6f}" if packet.phase_std is not None else "",
                        f"{state.motion:.6f}",
                        args.label,
                    ]
                )

                if args.server:
                    try:
                        _post_to_server(args.server, packet.node_id, packet, state, seq)
                    except Exception:
                        pass

                if seq % 20 == 0:
                    f.flush()
                    print(
                        f"\rCaptured {seq} packets | State: {state.status:<19}",
                        end="",
                        flush=True,
                    )
    except KeyboardInterrupt:
        print("\nStopped by user.")
    finally:
        ser.close()

    print(f"\nSaved {seq} packets to {args.out} (session {session_id}).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
