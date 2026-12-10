import argparse
from collections import deque
import time

import matplotlib.pyplot as plt
import serial
from serial.serialutil import SerialException

from csi_processing import CSISignalProcessor, parse_csi_line


# =====================================================
# SETTINGS
# =====================================================

COM_PORT = "COM3"       # Override via --port COMx
BAUD_RATE = 115200

GRAPH_POINTS = 400
CALIBRATION_TIME = 15.0
MIN_CALIBRATION_SAMPLES = 15
WINDOW_SIZE = 20

# Minimum thresholds (adapted upward if calibrated room noise is higher)
PRESENCE_THRESHOLD = 5.0
MOVEMENT_THRESHOLD = 1.5
PLOT_INTERVAL_SECONDS = 0.1


def process_csi(values):
    """
    Backward-compatible helper returning mean non-zero CSI amplitude from raw ints.
    """
    if len(values) < 3:
        return None
    line = "CSI," + ",".join(str(int(v)) for v in values)
    packet = parse_csi_line(line)
    return packet.amp_mean if packet is not None else None


def run_visualizer(
    port=COM_PORT,
    baud=BAUD_RATE,
    calibration_time=CALIBRATION_TIME,
    presence_threshold=PRESENCE_THRESHOLD,
    movement_threshold=MOVEMENT_THRESHOLD,
    adaptive=True,
):
    print("==============================================")
    print("       ESP32 WIFI PRESENCE DETECTOR")
    print("==============================================")
    print(f"Connecting to {port} at {baud} baud...")

    try:
        ser = serial.Serial(port, baud, timeout=0.25)
    except SerialException as exc:
        print(f"ERROR connecting to ESP32 on {port}: {exc}")
        return 1
    except Exception as exc:
        print(f"Unexpected serial error: {exc}")
        return 1

    print("ESP32 connected! Waiting for CSI frames...\n")

    processor = CSISignalProcessor(
        calibration_seconds=calibration_time,
        min_calibration_samples=MIN_CALIBRATION_SAMPLES,
        window_size=WINDOW_SIZE,
        min_presence_threshold=presence_threshold,
        min_movement_threshold=movement_threshold,
        adaptive_thresholds=adaptive,
    )

    signal_history = deque(maxlen=GRAPH_POINTS)
    last_plot_time = 0.0
    calibration_announced = False

    plt.ion()
    fig, ax = plt.subplots(figsize=(11, 6))
    (line,) = ax.plot([], [], color="#00a8e8", linewidth=1.6)
    ax.set_xlabel("CSI Packet")
    ax.set_ylabel("CSI Mean Amplitude (non-zero subcarriers)")
    ax.set_title("ESP32 Wi-Fi Presence | CALIBRATING")
    ax.grid(True)

    try:
        while plt.fignum_exists(fig.number):
            raw = ser.readline()
            if not raw:
                plt.pause(0.01)
                continue

            text = raw.decode("utf-8", errors="ignore").strip()
            packet = parse_csi_line(text)
            if packet is None:
                continue

            state = processor.update(packet, use_mean=True)
            signal_history.append(state.signal)

            if state.status == "CALIBRATING":
                remaining = max(0.0, calibration_time * (1.0 - state.calibration_progress))
                print(
                    f"\rCalibrating empty room... {remaining:5.1f}s "
                    f"({state.packet_count} pkts)",
                    end="",
                    flush=True,
                )
            else:
                if not calibration_announced:
                    calibration_announced = True
                    print(
                        f"\n\nCalibration complete.\n"
                        f"  Baseline = {state.baseline:.2f}\n"
                        f"  Noise sigma (MAD) = {state.noise_floor:.2f}\n"
                        f"  Presence threshold = {state.presence_threshold:.2f}\n"
                        f"  Movement threshold = {state.movement_threshold:.2f}\n"
                        f"Now enter the sensing area.\n"
                    )

                print(
                    f"\rSignal: {state.signal:7.2f} | "
                    f"Dev: {state.deviation:6.2f} | "
                    f"Motion: {state.motion:5.2f} | "
                    f"EMA: {state.ema_score:6.2f} | "
                    f"{state.status:<19}",
                    end="",
                    flush=True,
                )

            now = time.time()
            if now - last_plot_time >= PLOT_INTERVAL_SECONDS and signal_history:
                last_plot_time = now
                line.set_data(range(len(signal_history)), signal_history)
                ax.set_xlim(0, max(50, len(signal_history)))

                minimum = min(signal_history)
                maximum = max(signal_history)
                if minimum == maximum:
                    minimum -= 1.0
                    maximum += 1.0
                margin = (maximum - minimum) * 0.2
                ax.set_ylim(minimum - margin, maximum + margin)
                ax.set_title(f"ESP32 Wi-Fi Presence | {state.status}")

                fig.canvas.draw_idle()
                fig.canvas.flush_events()

    except KeyboardInterrupt:
        print("\n\nStopping...")
    finally:
        ser.close()
        plt.close(fig)
        print("\nESP32 disconnected.")

    return 0


def parse_args():
    parser = argparse.ArgumentParser(
        description="Real-time 2D ESP32 CSI Amplitude & Presence Visualizer"
    )
    parser.add_argument("--port", default=COM_PORT, help="Serial COM port (e.g. COM3)")
    parser.add_argument("--baud", type=int, default=BAUD_RATE, help="Serial baud rate")
    parser.add_argument(
        "--calibration",
        type=float,
        default=CALIBRATION_TIME,
        help="Empty-room calibration duration in seconds",
    )
    parser.add_argument(
        "--threshold",
        type=float,
        default=PRESENCE_THRESHOLD,
        help="Minimum presence deviation threshold",
    )
    parser.add_argument(
        "--motion-threshold",
        type=float,
        default=MOVEMENT_THRESHOLD,
        help="Minimum temporal std threshold for movement",
    )
    parser.add_argument(
        "--fixed-thresholds",
        action="store_true",
        help="Use exact --threshold / --motion-threshold without noise adaptation",
    )
    return parser.parse_args()


if __name__ == "__main__":
    args = parse_args()
    raise SystemExit(
        run_visualizer(
            port=args.port,
            baud=args.baud,
            calibration_time=args.calibration,
            presence_threshold=args.threshold,
            movement_threshold=args.motion_threshold,
            adaptive=not args.fixed_thresholds,
        )
    )
