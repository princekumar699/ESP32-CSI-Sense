import serial
import numpy as np
import matplotlib.pyplot as plt
from collections import deque
import time

# =====================================================
# SETTINGS
# =====================================================

COM_PORT = "COM3"       # CHANGE THIS IF NECESSARY
BAUD_RATE = 115200

GRAPH_POINTS = 400

CALIBRATION_TIME = 15

# Start with this value.
# We will tune it using your real data.
PRESENCE_THRESHOLD = 5.0

# =====================================================
# SERIAL
# =====================================================

print("==============================================")
print("       ESP32 WIFI PRESENCE DETECTOR")
print("==============================================")

print(f"Connecting to {COM_PORT}...")

try:
    ser = serial.Serial(
        COM_PORT,
        BAUD_RATE,
        timeout=1
    )

except Exception as e:
    print("ERROR connecting to ESP32:")
    print(e)
    input("Press Enter to exit...")
    raise SystemExit

print("ESP32 connected!")
print()

# =====================================================
# DATA
# =====================================================

signal_history = deque(
    maxlen=GRAPH_POINTS
)

baseline_values = []

baseline = None

presence_score = 0

packet_count = 0

start_time = time.time()

# =====================================================
# GRAPH
# =====================================================

plt.ion()

fig, ax = plt.subplots(
    figsize=(11, 6)
)

line, = ax.plot([])

ax.set_xlabel("CSI Packet")
ax.set_ylabel("CSI Amplitude")

ax.grid(True)

# =====================================================
# CSI PROCESSING
# =====================================================

def process_csi(values):

    if len(values) < 3:
        return None

    raw = values[1:]

    amplitudes = []

    for i in range(
        0,
        len(raw) - 1,
        2
    ):

        I = raw[i]
        Q = raw[i + 1]

        amplitude = np.sqrt(
            I * I + Q * Q
        )

        amplitudes.append(amplitude)

    if not amplitudes:
        return None

    return np.mean(amplitudes)


# =====================================================
# MAIN
# =====================================================

try:

    while True:

        data = ser.readline().decode(
            "utf-8",
            errors="ignore"
        ).strip()

        if not data.startswith("CSI,"):
            continue

        try:

            # Remove "CSI,"
            data = data[4:]

            values = [
                int(x)
                for x in data.split(",")
                if x.strip()
            ]

            amplitude = process_csi(values)

            if amplitude is None:
                continue

            packet_count += 1

            signal_history.append(
                amplitude
            )

            # =================================================
            # CALIBRATION
            # =================================================

            elapsed = (
                time.time() - start_time
            )

            if baseline is None:

                baseline_values.append(
                    amplitude
                )

                remaining = (
                    CALIBRATION_TIME
                    - elapsed
                )

                print(
                    f"\r"
                    f"Calibrating empty room... "
                    f"{max(0, remaining):5.1f}s",
                    end=""
                )

                if elapsed >= CALIBRATION_TIME:

                    baseline = np.median(
                        baseline_values
                    )

                    # Estimate natural noise
                    deviations = np.abs(
                        np.array(
                            baseline_values
                        ) - baseline
                    )

                    noise = np.median(
                        deviations
                    )

                    print()
                    print()
                    print(
                        f"Baseline = {baseline:.2f}"
                    )

                    print(
                        f"Natural noise = {noise:.2f}"
                    )

                    print()
                    print(
                        "Calibration complete."
                    )

                    print(
                        "Now enter the sensing area."
                    )

                continue

            # =================================================
            # DIFFERENCE FROM EMPTY ROOM
            # =================================================

            difference = abs(
                amplitude - baseline
            )

            # Smooth the score
            presence_score = (
                0.9 * presence_score
                +
                0.1 * difference
            )

            # =================================================
            # PRESENCE DECISION
            # =================================================

            if presence_score > PRESENCE_THRESHOLD:

                status = "PERSON PRESENT"

            else:

                status = "AREA EMPTY"

            # =================================================
            # TERMINAL
            # =================================================

            print(
                f"\r"
                f"Signal: {amplitude:7.2f} | "
                f"Difference: {difference:6.2f} | "
                f"Score: {presence_score:6.2f} | "
                f"{status}",
                end=""
            )

            # =================================================
            # GRAPH
            # =================================================

            line.set_data(
                range(
                    len(signal_history)
                ),
                signal_history
            )

            ax.set_xlim(
                0,
                max(
                    50,
                    len(signal_history)
                )
            )

            minimum = min(
                signal_history
            )

            maximum = max(
                signal_history
            )

            if minimum == maximum:

                minimum -= 1
                maximum += 1

            margin = (
                maximum - minimum
            ) * 0.2

            ax.set_ylim(
                minimum - margin,
                maximum + margin
            )

            ax.set_title(
                "ESP32 Wi-Fi Presence | "
                + status
            )

            fig.canvas.draw()

            fig.canvas.flush_events()

        except ValueError:

            continue

except KeyboardInterrupt:

    print("\n\nStopping...")

finally:

    ser.close()
    plt.close()

    print("\nESP32 disconnected.")