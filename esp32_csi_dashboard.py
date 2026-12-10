import argparse
import math
import queue
import threading
import time
import tkinter as tk
from tkinter import ttk

import numpy as np
import serial
from serial.serialutil import SerialException

from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from matplotlib.figure import Figure
from mpl_toolkits.mplot3d.art3d import Poly3DCollection

from csi_processing import CSISignalProcessor, list_serial_ports, parse_csi_line


# ============================================================
# SETTINGS
# ============================================================

COM_PORT = "COM3"          # Default serial port; selectable in UI or via --port
BAUD_RATE = 115200

CALIBRATION_SECONDS = 10.0
MIN_CALIBRATION_SAMPLES = 15
WINDOW_SIZE = 20

# Minimum absolute thresholds (adapted upward if calibrated room noise is higher)
PRESENCE_THRESHOLD = 2.5
MOVEMENT_THRESHOLD = 1.5


# ============================================================
# CYBERPUNK COLORS
# ============================================================

BG = "#05080d"
PANEL = "#08121a"
GRID = "#123128"
GREEN = "#35f47a"
GREEN_DARK = "#0b3a25"
BLUE = "#21a6ff"
CYAN = "#39d9ff"
RED = "#ff3954"
YELLOW = "#f6c945"
WHITE = "#dceaf2"
MUTED = "#77919f"


# ============================================================
# SERIAL THREAD
# ============================================================

class SerialReader(threading.Thread):
    """Background serial reader pushing parsed CSIPacket events onto a queue."""

    def __init__(self, port, baud, q, stop_event):
        super().__init__(daemon=True)
        self.port = port
        self.baud = baud
        self.q = q
        self.stop_event = stop_event
        self.ser = None

    def run(self):
        try:
            # Short timeout (0.25s) lets refresh/exit join the thread promptly
            self.ser = serial.Serial(self.port, self.baud, timeout=0.25)
            self.q.put(("connected", self.port))

            while not self.stop_event.is_set():
                raw = self.ser.readline()
                if not raw:
                    continue

                line = raw.decode("utf-8", errors="ignore").strip()
                packet = parse_csi_line(line)

                if packet is not None:
                    self.q.put(("csi", packet))

        except SerialException as exc:
            self.q.put(("error", str(exc)))
        except Exception as exc:
            self.q.put(("error", str(exc)))
        finally:
            if self.ser is not None:
                try:
                    self.ser.close()
                except Exception:
                    pass
            self.q.put(("disconnected", None))


# ============================================================
# 3D DASHBOARD
# ============================================================

class CSI3DDashboard(tk.Tk):
    def __init__(
        self,
        port=COM_PORT,
        baud=BAUD_RATE,
        calibration_seconds=CALIBRATION_SECONDS,
        presence_threshold=PRESENCE_THRESHOLD,
        movement_threshold=MOVEMENT_THRESHOLD,
    ):
        super().__init__()

        self.title("ESP32 CSI 3D Wi-Fi Sensing")
        self.geometry("1500x900")
        self.minsize(1100, 700)
        self.configure(bg=BG)

        self.port = port
        self.baud = baud

        self.q = queue.Queue()
        self.stop_event = threading.Event()
        self.reader = None
        self.closing = False

        self.processor = CSISignalProcessor(
            calibration_seconds=calibration_seconds,
            min_calibration_samples=MIN_CALIBRATION_SAMPLES,
            window_size=WINDOW_SIZE,
            min_presence_threshold=presence_threshold,
            min_movement_threshold=movement_threshold,
            adaptive_thresholds=True,
        )

        self.connected = False
        self.packet_count = 0
        self.signal = 0.0
        self.noise = 0.0
        self.deviation = 0.0
        self.motion = 0.0
        self.status = "CALIBRATING"
        self.confidence = 0.0
        self.last_rssi = None
        self.last_channel = None

        # Animation state
        self.ripple_phase = 0.0
        self._layout_applied = False

        self.protocol("WM_DELETE_WINDOW", self.on_close)

        self.build_ui()
        self.after(50, self.process_queue)
        self.after(120, self.update_3d)

        self.start_serial()

    # --------------------------------------------------------
    # UI
    # --------------------------------------------------------

    def build_ui(self):
        self.grid_rowconfigure(1, weight=1)
        self.grid_columnconfigure(0, weight=1)

        top = tk.Frame(self, bg=BG, height=72)
        top.grid(row=0, column=0, sticky="ew")
        top.grid_propagate(False)

        tk.Label(
            top,
            text="ESP32 CSI 3D",
            bg=BG,
            fg=GREEN,
            font=("Segoe UI", 20, "bold"),
        ).pack(side="left", padx=22)

        tk.Label(
            top,
            text="SINGLE-NODE PRESENCE & MOTION (NOT 2D LOCALIZATION)",
            bg=BG,
            fg=MUTED,
            font=("Segoe UI", 9, "bold"),
        ).pack(side="left", padx=8)

        self.status_pill = tk.Label(
            top,
            text="● CONNECTING",
            bg=PANEL,
            fg=YELLOW,
            padx=14,
            pady=9,
            font=("Consolas", 10, "bold"),
            highlightthickness=1,
            highlightbackground=GRID,
        )
        self.status_pill.pack(side="right", padx=(8, 12))

        self.refresh_btn = tk.Button(
            top,
            text="⟳  REFRESH SYSTEM",
            command=self.refresh_system,
            bg="#0b1c26",
            fg=CYAN,
            activebackground="#12384a",
            activeforeground=WHITE,
            relief="flat",
            bd=0,
            padx=14,
            pady=9,
            font=("Consolas", 9, "bold"),
            highlightthickness=1,
            highlightbackground=GRID,
            cursor="hand2",
        )
        self.refresh_btn.pack(side="right", padx=8)

        # Serial port selector
        port_frame = tk.Frame(top, bg=BG)
        port_frame.pack(side="right", padx=8)

        tk.Label(
            port_frame,
            text="PORT:",
            bg=BG,
            fg=MUTED,
            font=("Consolas", 9, "bold"),
        ).pack(side="left", padx=(0, 4))

        detected_ports = list_serial_ports()
        if self.port not in detected_ports:
            detected_ports = [self.port] + detected_ports

        self.port_var = tk.StringVar(value=self.port)
        self.port_combo = ttk.Combobox(
            port_frame,
            textvariable=self.port_var,
            values=detected_ports,
            width=10,
        )
        self.port_combo.pack(side="left")
        self.port_combo.bind(
            "<<ComboboxSelected>>", lambda _evt: self.refresh_system()
        )

        main = tk.Frame(self, bg=BG)
        main.grid(row=1, column=0, sticky="nsew", padx=12, pady=(0, 12))
        main.grid_columnconfigure(0, weight=1)
        main.grid_columnconfigure(1, weight=0)
        main.grid_rowconfigure(0, weight=1)

        # 3D panel
        viz_panel = tk.Frame(
            main,
            bg=PANEL,
            highlightthickness=1,
            highlightbackground=GRID,
        )
        viz_panel.grid(row=0, column=0, sticky="nsew", padx=(0, 8))

        tk.Label(
            viz_panel,
            text="LIVE 3D SENSING FIELD (SYMBOLIC SINGLE-LINK INDICATOR)",
            bg=PANEL,
            fg=WHITE,
            font=("Segoe UI", 11, "bold"),
        ).pack(anchor="w", padx=14, pady=(10, 4))

        self.figure = Figure(figsize=(10, 7), dpi=100, facecolor=PANEL)
        self.ax = self.figure.add_subplot(111, projection="3d")
        self.ax.set_facecolor("#03070b")

        self.canvas = FigureCanvasTkAgg(self.figure, master=viz_panel)
        self.canvas.get_tk_widget().pack(
            fill="both", expand=True, padx=8, pady=8
        )

        # Right info panel
        info = tk.Frame(
            main,
            bg=PANEL,
            width=310,
            highlightthickness=1,
            highlightbackground=GRID,
        )
        info.grid(row=0, column=1, sticky="ns")
        info.grid_propagate(False)

        tk.Label(
            info,
            text="SENSING STATUS",
            bg=PANEL,
            fg=WHITE,
            font=("Segoe UI", 11, "bold"),
        ).pack(anchor="w", padx=16, pady=(14, 12))

        self.big_status = tk.Label(
            info,
            text="CALIBRATING",
            bg="#17150c",
            fg=YELLOW,
            font=("Consolas", 14, "bold"),
            pady=14,
        )
        self.big_status.pack(fill="x", padx=16)

        self.metric_signal = self.metric(info, "CSI SIGNAL (MEDIAN AMP)")
        self.metric_noise = self.metric(info, "NOISE FLOOR (MAD SIGMA)")
        self.metric_motion = self.metric(info, "MOTION (TEMPORAL STD)")
        self.metric_conf = self.metric(info, "CONFIDENCE")
        self.metric_packets = self.metric(info, "PACKETS (OUTLIERS)")

        tk.Label(
            info,
            text="FIELD NOTES",
            bg=PANEL,
            fg=WHITE,
            font=("Segoe UI", 10, "bold"),
        ).pack(anchor="w", padx=16, pady=(18, 6))

        setup_text = (
            "Blue box = ESP32 receiver\n"
            "Blue waves = symbolic CSI link\n"
            "Green figure = symbolic presence indicator\n\n"
            "Single-node serial CSI cannot triangulate X/Y coordinates. "
            "Figure placement is fixed to the link zone."
        )

        tk.Label(
            info,
            text=setup_text,
            bg=PANEL,
            fg=MUTED,
            justify="left",
            font=("Segoe UI", 9),
            wraplength=275,
        ).pack(anchor="w", padx=16)

        self.help_label = tk.Label(
            info,
            text="Waiting for serial CSI packets to start calibration...",
            bg=PANEL,
            fg=YELLOW,
            justify="left",
            font=("Segoe UI", 9, "bold"),
            wraplength=275,
        )
        self.help_label.pack(anchor="w", padx=16, pady=14)

    def metric(self, parent, name):
        frame = tk.Frame(parent, bg="#091821")
        frame.pack(fill="x", padx=16, pady=5)

        tk.Label(
            frame,
            text=name,
            bg="#091821",
            fg=MUTED,
            font=("Segoe UI", 8, "bold"),
        ).pack(anchor="w", padx=10, pady=(7, 0))

        value = tk.Label(
            frame,
            text="0.00",
            bg="#091821",
            fg=CYAN,
            font=("Consolas", 15, "bold"),
        )
        value.pack(anchor="w", padx=10, pady=(2, 8))

        return value

    # --------------------------------------------------------
    # SERIAL
    # --------------------------------------------------------

    def start_serial(self):
        self.port = self.port_var.get().strip() or self.port
        self.reader = SerialReader(
            self.port, self.baud, self.q, self.stop_event
        )
        self.reader.start()

    def process_queue(self):
        if self.closing:
            return

        try:
            while True:
                kind, data = self.q.get_nowait()

                if kind == "connected":
                    self.connected = True
                    self.status_pill.config(
                        text=f"● CONNECTED  {data}", fg=GREEN
                    )
                    self.help_label.config(
                        text="Connected. Keep sensing field empty during baseline calibration.",
                        fg=YELLOW,
                    )

                elif kind == "error":
                    self.connected = False
                    self.status_pill.config(text="● SERIAL ERROR", fg=RED)
                    self.help_label.config(text=str(data), fg=RED)

                elif kind == "disconnected":
                    self.connected = False
                    if not self.stop_event.is_set():
                        self.status_pill.config(
                            text="● DISCONNECTED", fg=RED
                        )

                elif kind == "csi":
                    self.consume(data)

        except queue.Empty:
            pass

        self.after(50, self.process_queue)

    def _status_style(self, status):
        if status == "PERSON MOVING":
            return CYAN, "#09212c"
        if status == "STATIONARY PRESENCE":
            return GREEN, "#092316"
        if status == "AREA EMPTY":
            return MUTED, "#0d161d"
        return YELLOW, "#17150c"

    def consume(self, packet):
        state = self.processor.update(packet)

        self.packet_count = state.packet_count
        self.signal = state.signal
        self.noise = state.noise_floor
        self.deviation = state.deviation
        self.motion = state.motion
        self.status = state.status
        self.confidence = state.confidence
        self.last_rssi = packet.rssi
        self.last_channel = packet.channel

        fg_color, bg_color = self._status_style(state.status)

        if state.status == "CALIBRATING":
            pct = int(round(state.calibration_progress * 100))
            self.big_status.config(
                text=f"CALIBRATING {pct}%", fg=fg_color, bg=bg_color
            )
            self.help_label.config(
                text=f"Calibrating empty room ({state.packet_count} packets)...",
                fg=YELLOW,
            )
        else:
            self.big_status.config(
                text=state.status, fg=fg_color, bg=bg_color
            )
            if state.status == "AREA EMPTY":
                self.help_label.config(
                    text=(
                        f"Baseline: {state.baseline:.2f} | "
                        f"Presence>{state.presence_threshold:.2f}, "
                        f"Motion>{state.movement_threshold:.2f}"
                    ),
                    fg=GREEN,
                )
            elif state.status == "STATIONARY PRESENCE":
                self.help_label.config(
                    text=f"Baseline shift detected (Δ={state.deviation:.2f}).",
                    fg=GREEN,
                )
            else:
                self.help_label.config(
                    text=f"Dynamic CSI variation (motion={state.motion:.2f}).",
                    fg=CYAN,
                )

        # Update right-hand metric cards (fixes frozen UI metrics bug)
        self.metric_signal.config(text=f"{state.signal:.2f}")
        self.metric_noise.config(text=f"{state.noise_floor:.2f}")
        self.metric_motion.config(text=f"{state.motion:.2f}")
        self.metric_conf.config(text=f"{int(round(state.confidence * 100))}%")
        self.metric_packets.config(
            text=f"{state.packet_count} ({state.outliers_rejected})"
        )

    # --------------------------------------------------------
    # 3D SCENE
    # --------------------------------------------------------

    def draw_box(self, ax, x, y, z, sx, sy, sz, color):
        corners = np.array(
            [
                [x, y, z],
                [x + sx, y, z],
                [x + sx, y + sy, z],
                [x, y + sy, z],
                [x, y, z + sz],
                [x + sx, y, z + sz],
                [x + sx, y + sy, z + sz],
                [x, y + sy, z + sz],
            ]
        )

        faces = [
            [corners[i] for i in [0, 1, 2, 3]],
            [corners[i] for i in [4, 5, 6, 7]],
            [corners[i] for i in [0, 1, 5, 4]],
            [corners[i] for i in [2, 3, 7, 6]],
            [corners[i] for i in [1, 2, 6, 5]],
            [corners[i] for i in [4, 7, 3, 0]],
        ]

        poly = Poly3DCollection(
            faces,
            alpha=0.88,
            facecolors=color,
            edgecolors=color,
            linewidths=1.2,
        )
        ax.add_collection3d(poly)

    def draw_person(self, ax, x, y, z, color=GREEN):
        # head
        u = np.linspace(0, 2 * np.pi, 16)
        v = np.linspace(0, np.pi, 8)

        r = 0.18
        xs = x + r * np.outer(np.cos(u), np.sin(v))
        ys = y + r * np.outer(np.sin(u), np.sin(v))
        zs = z + 1.65 + r * np.outer(np.ones_like(u), np.cos(v))

        ax.plot_surface(xs, ys, zs, color=color, alpha=0.75, linewidth=0)

        # torso
        ax.plot([x, x], [y, y], [z + 0.65, z + 1.55], color=color, linewidth=7)
        # arms
        ax.plot(
            [x - 0.42, x, x + 0.42],
            [y, y, y],
            [z + 1.28, z + 1.48, z + 1.28],
            color=color,
            linewidth=4,
        )
        # legs
        ax.plot([x, x - 0.35], [y, y], [z + 0.65, z], color=color, linewidth=5)
        ax.plot([x, x + 0.35], [y, y], [z + 0.65, z], color=color, linewidth=5)

        # detection ring
        t = np.linspace(0, 2 * np.pi, 80)
        rr = 0.8
        ax.plot(
            x + rr * np.cos(t),
            y + rr * np.sin(t),
            np.full_like(t, z + 0.02),
            color=color,
            linewidth=1.5,
            alpha=0.7,
        )

    def draw_signal(self, ax):
        ex, ey, ez = 1.2, 1.0, 0.08
        phase = self.ripple_phase

        for i, radius in enumerate(np.linspace(0.35, 4.2, 8)):
            rr = radius + (phase % 0.55)
            if rr > 4.8:
                rr -= 4.0

            t = np.linspace(0, 2 * np.pi, 80)
            x = ex + rr * np.cos(t)
            y = ey + rr * np.sin(t)
            z = np.full_like(t, 0.12 + 0.015 * i)

            ax.plot(
                x,
                y,
                z,
                color=BLUE if i % 2 == 0 else CYAN,
                linewidth=1.5,
                alpha=max(0.18, 0.8 - i * 0.08),
            )

        for a in np.linspace(-0.85, 0.85, 7):
            x_end = ex + 4.5 * math.cos(a)
            y_end = ey + 4.5 * math.sin(a)
            ax.plot(
                [ex, x_end],
                [ey, y_end],
                [ez, 0.12],
                color=BLUE,
                alpha=0.10,
                linewidth=1,
            )

    def update_3d(self):
        if self.closing:
            return

        self.ripple_phase += 0.065
        self.ax.clear()

        # Symbolic sensing floor
        floor_x = np.linspace(0, 8, 30)
        floor_y = np.linspace(0, 6, 25)
        X, Y = np.meshgrid(floor_x, floor_y)
        Z = np.zeros_like(X)

        self.ax.plot_surface(
            X,
            Y,
            Z,
            color="#07131b",
            alpha=0.90,
            edgecolor=GRID,
            linewidth=0.25,
            shade=False,
        )

        # ESP32 box
        self.draw_box(self.ax, 0.8, 0.6, 0.05, 0.8, 0.55, 0.35, BLUE)
        self.ax.text(
            1.2,
            0.88,
            0.55,
            "ESP32",
            color=CYAN,
            fontsize=10,
            fontweight="bold",
        )

        self.draw_signal(self.ax)

        # Fixed zone marker (NOT localized X/Y — single node detects state only)
        zone_x, zone_y = 5.5, 3.2
        if self.status in ("STATIONARY PRESENCE", "PERSON MOVING"):
            fig_color = CYAN if self.status == "PERSON MOVING" else GREEN
            self.draw_person(self.ax, zone_x, zone_y, 0.02, color=fig_color)
            self.ax.text(
                zone_x,
                zone_y,
                2.05,
                f"{self.status}\n(Link Zone Indicator)",
                color=fig_color,
                fontsize=10,
                fontweight="bold",
                ha="center",
            )
        else:
            t = np.linspace(0, 2 * np.pi, 80)
            self.ax.plot(
                zone_x + 0.7 * np.cos(t),
                zone_y + 0.7 * np.sin(t),
                np.full_like(t, 0.03),
                color=GRID,
                linewidth=1,
            )

        self.ax.set_xlim(0, 8)
        self.ax.set_ylim(0, 6)
        self.ax.set_zlim(0, 2.7)

        self.ax.set_xlabel("X (symbolic)", color=MUTED, labelpad=3)
        self.ax.set_ylabel("Y (symbolic)", color=MUTED, labelpad=3)
        self.ax.set_zlabel("Z", color=MUTED, labelpad=3)

        self.ax.tick_params(axis="x", colors=MUTED, labelsize=7)
        self.ax.tick_params(axis="y", colors=MUTED, labelsize=7)
        self.ax.tick_params(axis="z", colors=MUTED, labelsize=7)

        for axis in (self.ax.xaxis, self.ax.yaxis, self.ax.zaxis):
            axis.pane.set_facecolor("#03070b")
            axis.pane.set_edgecolor("#10221b")

        status_color, _ = self._status_style(self.status)
        self.ax.set_title(
            f"3D WI-FI SENSING FIELD   |   {self.status}   |   CSI {self.packet_count}",
            color=status_color,
            fontsize=11,
            pad=12,
        )

        self.ax.view_init(elev=28, azim=-55)

        if not self._layout_applied:
            self.figure.tight_layout(pad=1.2)
            self._layout_applied = True

        self.canvas.draw_idle()
        self.after(120, self.update_3d)

    # --------------------------------------------------------
    # REFRESH SYSTEM
    # --------------------------------------------------------

    def refresh_system(self):
        """Soft-reset calibration and cleanly reconnect the serial worker."""
        self.refresh_btn.config(state="disabled", text="↻  REFRESHING...")
        self.stop_event.set()

        # Refresh port list in dropdown
        ports = list_serial_ports()
        chosen = self.port_var.get().strip() or self.port
        if chosen and chosen not in ports:
            ports = [chosen] + ports
        if ports:
            self.port_combo.configure(values=ports)

        self.processor.reset()
        self.packet_count = 0
        self.signal = 0.0
        self.noise = 0.0
        self.deviation = 0.0
        self.motion = 0.0
        self.status = "CALIBRATING"
        self.confidence = 0.0

        self.status_pill.config(text="● RECONNECTING", fg=YELLOW)
        self.big_status.config(
            text="CALIBRATING", fg=YELLOW, bg="#17150c"
        )
        self.metric_signal.config(text="0.00")
        self.metric_noise.config(text="0.00")
        self.metric_motion.config(text="0.00")
        self.metric_conf.config(text="0%")
        self.metric_packets.config(text="0 (0)")
        self.help_label.config(
            text="System refreshed. Keep the sensing field empty for calibration.",
            fg=YELLOW,
        )

        self.after(100, self._wait_and_restart)

    def _wait_and_restart(self):
        if self.closing:
            return

        if self.reader is not None and self.reader.is_alive():
            self.reader.join(timeout=0.5)

        self.stop_event = threading.Event()
        try:
            while True:
                self.q.get_nowait()
        except queue.Empty:
            pass

        self.start_serial()
        self.refresh_btn.config(state="normal", text="⟳  REFRESH SYSTEM")

    # --------------------------------------------------------
    # EXIT
    # --------------------------------------------------------

    def on_close(self):
        self.closing = True
        self.stop_event.set()
        if self.reader is not None and self.reader.is_alive():
            self.reader.join(timeout=0.5)
        self.destroy()


def parse_args():
    parser = argparse.ArgumentParser(
        description="ESP32 CSI 3D Wi-Fi Sensing Dashboard"
    )
    parser.add_argument("--port", default=COM_PORT, help="Serial COM port (e.g. COM3)")
    parser.add_argument("--baud", type=int, default=BAUD_RATE, help="Serial baud rate")
    parser.add_argument(
        "--calibration",
        type=float,
        default=CALIBRATION_SECONDS,
        help="Empty-room calibration duration in seconds",
    )
    parser.add_argument(
        "--presence-threshold",
        type=float,
        default=PRESENCE_THRESHOLD,
        help="Minimum baseline deviation threshold for presence",
    )
    parser.add_argument(
        "--movement-threshold",
        type=float,
        default=MOVEMENT_THRESHOLD,
        help="Minimum temporal std threshold for movement",
    )
    return parser.parse_args()


if __name__ == "__main__":
    args = parse_args()
    app = CSI3DDashboard(
        port=args.port,
        baud=args.baud,
        calibration_seconds=args.calibration,
        presence_threshold=args.presence_threshold,
        movement_threshold=args.movement_threshold,
    )
    app.mainloop()
