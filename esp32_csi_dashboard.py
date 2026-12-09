import tkinter as tk
from tkinter import ttk
import threading
import queue
import time
import math
from collections import deque

import numpy as np
import serial
from serial.serialutil import SerialException

from matplotlib.figure import Figure
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from mpl_toolkits.mplot3d.art3d import Poly3DCollection


# ============================================================
# SETTINGS
# ============================================================

COM_PORT = "COM3"          # CHANGE to your ESP32 COM port
BAUD_RATE = 115200

CALIBRATION_SECONDS = 10
WINDOW_SIZE = 20

# Starting thresholds. Tune after testing your room.
PRESENCE_THRESHOLD = 2.5
MOVEMENT_THRESHOLD = 5.0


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
# CSI PARSER
# ============================================================

def parse_csi_line(line):
    if not line.startswith("CSI,"):
        return None

    try:
        values = [int(x) for x in line[4:].split(",") if x.strip()]
    except ValueError:
        return None

    if len(values) < 5:
        return None

    raw = np.asarray(values[1:], dtype=float)

    # Classic ESP32 CSI stream used in this project:
    # interpret payload as I/Q pairs for a simple host-side feature.
    usable = (len(raw) // 2) * 2
    pairs = raw[:usable].reshape(-1, 2)

    amp = np.sqrt(pairs[:, 0] ** 2 + pairs[:, 1] ** 2)

    if amp.size < 5:
        return None

    return {
        "median": float(np.median(amp)),
        "std": float(np.std(amp)),
    }


# ============================================================
# SERIAL THREAD
# ============================================================

class SerialReader(threading.Thread):
    def __init__(self, port, baud, q, stop_event):
        super().__init__(daemon=True)
        self.port = port
        self.baud = baud
        self.q = q
        self.stop_event = stop_event
        self.ser = None

    def run(self):
        try:
            self.ser = serial.Serial(self.port, self.baud, timeout=1)
            self.q.put(("connected", None))

            while not self.stop_event.is_set():
                raw = self.ser.readline()
                if not raw:
                    continue

                line = raw.decode("utf-8", errors="ignore").strip()
                sample = parse_csi_line(line)

                if sample:
                    self.q.put(("csi", sample))

        except SerialException as exc:
            self.q.put(("error", str(exc)))
        except Exception as exc:
            self.q.put(("error", str(exc)))
        finally:
            if self.ser:
                try:
                    self.ser.close()
                except Exception:
                    pass
            self.q.put(("disconnected", None))


# ============================================================
# 3D DASHBOARD
# ============================================================

class CSI3DDashboard(tk.Tk):
    def __init__(self):
        super().__init__()

        self.title("ESP32 CSI 3D Wi-Fi Sensing")
        self.geometry("1500x900")
        self.minsize(1100, 700)
        self.configure(bg=BG)

        self.q = queue.Queue()
        self.stop_event = threading.Event()
        self.reader = None

        self.connected = False
        self.packet_count = 0
        self.start_time = time.time()

        self.samples = deque(maxlen=WINDOW_SIZE)
        self.baseline_samples = []
        self.baseline = None
        self.calibration_start = time.time()

        self.signal = 0.0
        self.noise = 0.0
        self.deviation = 0.0
        self.motion = 0.0

        self.status = "CALIBRATING"
        self.confidence = 0.0

        # Animation state
        self.ripple_phase = 0.0
        self.last_frame = time.time()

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
            font=("Segoe UI", 20, "bold")
        ).pack(side="left", padx=22)

        tk.Label(
            top,
            text="WI-FI HUMAN SENSING",
            bg=BG,
            fg=MUTED,
            font=("Segoe UI", 10, "bold")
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
            highlightbackground=GRID
        )
        self.status_pill.pack(side="right", padx=(8, 10))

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
            highlightbackground=GRID
        )
        viz_panel.grid(row=0, column=0, sticky="nsew", padx=(0, 8))

        tk.Label(
            viz_panel,
            text="LIVE 3D SENSING FIELD",
            bg=PANEL,
            fg=WHITE,
            font=("Segoe UI", 11, "bold")
        ).pack(anchor="w", padx=14, pady=(10, 4))

        self.figure = Figure(
            figsize=(10, 7),
            dpi=100,
            facecolor=PANEL
        )
        self.ax = self.figure.add_subplot(111, projection="3d")
        self.ax.set_facecolor("#03070b")

        self.canvas = FigureCanvasTkAgg(
            self.figure,
            master=viz_panel
        )
        self.canvas.get_tk_widget().pack(
            fill="both",
            expand=True,
            padx=8,
            pady=8
        )

        # Right info panel
        info = tk.Frame(
            main,
            bg=PANEL,
            width=300,
            highlightthickness=1,
            highlightbackground=GRID
        )
        info.grid(row=0, column=1, sticky="ns")
        info.grid_propagate(False)

        tk.Label(
            info,
            text="SENSING STATUS",
            bg=PANEL,
            fg=WHITE,
            font=("Segoe UI", 11, "bold")
        ).pack(anchor="w", padx=16, pady=(14, 12))

        self.big_status = tk.Label(
            info,
            text="CALIBRATING",
            bg="#17150c",
            fg=YELLOW,
            font=("Consolas", 18, "bold"),
            pady=15
        )
        self.big_status.pack(fill="x", padx=16)

        self.metric_signal = self.metric(info, "CSI SIGNAL")
        self.metric_noise = self.metric(info, "NOISE")
        self.metric_motion = self.metric(info, "MOTION")
        self.metric_conf = self.metric(info, "CONFIDENCE")
        self.metric_packets = self.metric(info, "PACKETS")

        tk.Label(
            info,
            text="FIELD SETUP",
            bg=PANEL,
            fg=WHITE,
            font=("Segoe UI", 10, "bold")
        ).pack(anchor="w", padx=16, pady=(24, 8))

        setup_text = (
            "ESP32 box = Wi-Fi sensing node\n"
            "Blue waves = emitted CSI signal\n"
            "Green human = detected person\n"
            "Grid = sensing floor / field\n\n"
            "Keep the router path reasonably stable\n"
            "while calibrating the empty room."
        )

        tk.Label(
            info,
            text=setup_text,
            bg=PANEL,
            fg=MUTED,
            justify="left",
            font=("Segoe UI", 9),
            wraplength=260
        ).pack(anchor="w", padx=16)

        self.help_label = tk.Label(
            info,
            text="Calibration: keep field empty.",
            bg=PANEL,
            fg=YELLOW,
            justify="left",
            font=("Segoe UI", 9, "bold"),
            wraplength=260
        )
        self.help_label.pack(anchor="w", padx=16, pady=18)

    def metric(self, parent, name):
        frame = tk.Frame(parent, bg="#091821")
        frame.pack(fill="x", padx=16, pady=5)

        tk.Label(
            frame,
            text=name,
            bg="#091821",
            fg=MUTED,
            font=("Segoe UI", 8, "bold")
        ).pack(anchor="w", padx=10, pady=(7, 0))

        value = tk.Label(
            frame,
            text="0.00",
            bg="#091821",
            fg=CYAN,
            font=("Consolas", 16, "bold")
        )
        value.pack(anchor="w", padx=10, pady=(2, 8))

        return value

    # --------------------------------------------------------
    # SERIAL
    # --------------------------------------------------------

    def start_serial(self):
        self.reader = SerialReader(
            COM_PORT,
            BAUD_RATE,
            self.q,
            self.stop_event
        )
        self.reader.start()

    def process_queue(self):
        try:
            while True:
                kind, data = self.q.get_nowait()

                if kind == "connected":
                    self.connected = True
                    self.status_pill.config(
                        text=f"● CONNECTED  {COM_PORT}",
                        fg=GREEN
                    )

                elif kind == "error":
                    self.connected = False
                    self.status_pill.config(
                        text="● SERIAL ERROR",
                        fg=RED
                    )
                    self.help_label.config(
                        text=str(data),
                        fg=RED
                    )

                elif kind == "disconnected":
                    self.connected = False
                    self.status_pill.config(
                        text="● DISCONNECTED",
                        fg=RED
                    )

                elif kind == "csi":
                    self.consume(data)

        except queue.Empty:
            pass

        self.after(50, self.process_queue)

    def consume(self, sample):
        self.packet_count += 1

        self.signal = sample["median"]
        self.noise = sample["std"]

        self.samples.append(self.signal)

        # Calibration
        if self.baseline is None:
            elapsed = time.time() - self.calibration_start

            if elapsed < CALIBRATION_SECONDS:
                self.status = "CALIBRATING"
                self.confidence = 0.0
                self.baseline_samples.append(self.signal)
                return

            if self.baseline_samples:
                self.baseline = float(
                    np.median(self.baseline_samples)
                )

                self.help_label.config(
                    text="Calibration complete. Enter the sensing field.",
                    fg=GREEN
                )

        if self.baseline is None or len(self.samples) < WINDOW_SIZE:
            return

        window = np.asarray(self.samples)

        window_median = float(np.median(window))
        self.deviation = abs(window_median - self.baseline)
        self.motion = float(np.std(window))

        if self.deviation >= MOVEMENT_THRESHOLD:
            self.status = "PERSON MOVING"
        elif self.deviation >= PRESENCE_THRESHOLD:
            self.status = "PERSON PRESENT"
        else:
            self.status = "AREA EMPTY"

        self.confidence = min(
            1.0,
            self.deviation / max(MOVEMENT_THRESHOLD * 1.5, 1e-6)
        )

    # --------------------------------------------------------
    # 3D SCENE
    # --------------------------------------------------------

    def draw_box(self, ax, x, y, z, sx, sy, sz, color):
        corners = np.array([
            [x,      y,      z],
            [x+sx,   y,      z],
            [x+sx,   y+sy,   z],
            [x,      y+sy,   z],
            [x,      y,      z+sz],
            [x+sx,   y,      z+sz],
            [x+sx,   y+sy,   z+sz],
            [x,      y+sy,   z+sz],
        ])

        faces = [
            [corners[i] for i in [0,1,2,3]],
            [corners[i] for i in [4,5,6,7]],
            [corners[i] for i in [0,1,5,4]],
            [corners[i] for i in [2,3,7,6]],
            [corners[i] for i in [1,2,6,5]],
            [corners[i] for i in [4,7,3,0]],
        ]

        poly = Poly3DCollection(
            faces,
            alpha=0.88,
            facecolors=color,
            edgecolors=color,
            linewidths=1.2
        )
        ax.add_collection3d(poly)

    def draw_person(self, ax, x, y, z, detected=True):
        color = GREEN if detected else GREEN_DARK

        # head
        u = np.linspace(0, 2*np.pi, 16)
        v = np.linspace(0, np.pi, 8)

        r = 0.18
        xs = x + r * np.outer(np.cos(u), np.sin(v))
        ys = y + r * np.outer(np.sin(u), np.sin(v))
        zs = z + 1.65 + r * np.outer(np.ones_like(u), np.cos(v))

        ax.plot_surface(
            xs, ys, zs,
            color=color,
            alpha=0.75,
            linewidth=0
        )

        # torso
        ax.plot(
            [x, x],
            [y, y],
            [z + 0.65, z + 1.55],
            color=color,
            linewidth=7
        )

        # arms
        ax.plot(
            [x-0.42, x, x+0.42],
            [y, y, y],
            [z+1.28, z+1.48, z+1.28],
            color=color,
            linewidth=4
        )

        # legs
        ax.plot(
            [x, x-0.35],
            [y, y],
            [z+0.65, z],
            color=color,
            linewidth=5
        )

        ax.plot(
            [x, x+0.35],
            [y, y],
            [z+0.65, z],
            color=color,
            linewidth=5
        )

        # detection ring
        if detected:
            t = np.linspace(0, 2*np.pi, 80)
            rr = 0.8
            ax.plot(
                x + rr*np.cos(t),
                y + rr*np.sin(t),
                np.full_like(t, z + 0.02),
                color=GREEN,
                linewidth=1.5,
                alpha=0.7
            )

    def draw_signal(self, ax):
        # ESP32 position
        ex, ey, ez = 1.2, 1.0, 0.08

        # The 3D signal source is the box.
        # Ripples expand over the floor as a visual representation
        # of Wi-Fi/CSI propagation, not a literal EM field model.
        phase = self.ripple_phase

        for i, radius in enumerate(np.linspace(0.35, 4.2, 8)):
            rr = radius + (phase % 0.55)

            if rr > 4.8:
                rr -= 4.0

            t = np.linspace(0, 2*np.pi, 80)

            x = ex + rr * np.cos(t)
            y = ey + rr * np.sin(t)
            z = np.full_like(t, 0.12 + 0.015 * i)

            ax.plot(
                x, y, z,
                color=BLUE if i % 2 == 0 else CYAN,
                linewidth=1.5,
                alpha=max(0.18, 0.8 - i * 0.08)
            )

        # Vertical signal beams / dome-like fan
        for a in np.linspace(-0.85, 0.85, 7):
            x_end = ex + 4.5 * math.cos(a)
            y_end = ey + 4.5 * math.sin(a)

            ax.plot(
                [ex, x_end],
                [ey, y_end],
                [ez, 0.12],
                color=BLUE,
                alpha=0.10,
                linewidth=1
            )

    def update_3d(self):
        self.ripple_phase += 0.065

        self.ax.clear()

        # Floor / flat sensing surface
        floor_x = np.linspace(0, 8, 30)
        floor_y = np.linspace(0, 6, 25)
        X, Y = np.meshgrid(floor_x, floor_y)
        Z = np.zeros_like(X)

        self.ax.plot_surface(
            X, Y, Z,
            color="#07131b",
            alpha=0.90,
            edgecolor=GRID,
            linewidth=0.25,
            shade=False
        )

        # ESP32 box
        self.draw_box(
            self.ax,
            0.8, 0.6, 0.05,
            0.8, 0.55, 0.35,
            BLUE
        )

        self.ax.text(
            1.2, 0.88, 0.55,
            "ESP32",
            color=CYAN,
            fontsize=10,
            fontweight="bold"
        )

        # Signal
        self.draw_signal(self.ax)

        # Person appears only when detected.
        if self.status in ("PERSON PRESENT", "PERSON MOVING"):
            person_x = 5.5
            person_y = 3.2

            self.draw_person(
                self.ax,
                person_x,
                person_y,
                0.02,
                detected=True
            )

            self.ax.text(
                person_x,
                person_y,
                2.05,
                "PERSON\nDETECTED",
                color=GREEN,
                fontsize=11,
                fontweight="bold",
                ha="center"
            )
        else:
            # Show a faint "scan area" marker while empty.
            t = np.linspace(0, 2*np.pi, 80)
            self.ax.plot(
                5.5 + 0.7*np.cos(t),
                3.2 + 0.7*np.sin(t),
                np.full_like(t, 0.03),
                color=GRID,
                linewidth=1
            )

        # Camera / HUD-like viewpoint
        self.ax.set_xlim(0, 8)
        self.ax.set_ylim(0, 6)
        self.ax.set_zlim(0, 2.7)

        self.ax.set_xlabel("X", color=MUTED, labelpad=3)
        self.ax.set_ylabel("Y", color=MUTED, labelpad=3)
        self.ax.set_zlabel("Z", color=MUTED, labelpad=3)

        self.ax.tick_params(
            axis="x",
            colors=MUTED,
            labelsize=7
        )
        self.ax.tick_params(
            axis="y",
            colors=MUTED,
            labelsize=7
        )
        self.ax.tick_params(
            axis="z",
            colors=MUTED,
            labelsize=7
        )

        # Dark panes
        for axis in (self.ax.xaxis, self.ax.yaxis, self.ax.zaxis):
            axis.pane.set_facecolor("#03070b")
            axis.pane.set_edgecolor("#10221b")

        # Dynamic title/status
        if self.status == "PERSON MOVING":
            status_color = CYAN
        elif self.status == "PERSON PRESENT":
            status_color = GREEN
        elif self.status == "AREA EMPTY":
            status_color = MUTED
        else:
            status_color = YELLOW

        self.ax.set_title(
            f"3D WI-FI SENSING FIELD   |   {self.status}   |   "
            f"CSI {self.packet_count}",
            color=status_color,
            fontsize=11,
            pad=12
        )

        # A nice viewing angle.
        self.ax.view_init(elev=28, azim=-55)

        self.figure.tight_layout(pad=1.2)
        self.canvas.draw_idle()

        self.after(120, self.update_3d)

    # --------------------------------------------------------
    # REFRESH SYSTEM
    # --------------------------------------------------------

    def refresh_system(self):
        """Soft-reset the sensing pipeline and reconnect the ESP32."""
        self.refresh_btn.config(state="disabled", text="↻  REFRESHING...")

        # Stop the current serial worker.
        self.stop_event.set()

        # Reset sensing state.
        self.packet_count = 0
        self.start_time = time.time()
        self.samples.clear()
        self.baseline_samples.clear()
        self.baseline = None
        self.calibration_start = time.time()

        self.signal = 0.0
        self.noise = 0.0
        self.deviation = 0.0
        self.motion = 0.0
        self.status = "CALIBRATING"
        self.confidence = 0.0

        # Reset UI.
        self.status_pill.config(
            text="● RECONNECTING",
            fg=YELLOW
        )
        self.big_status.config(
            text="CALIBRATING",
            fg=YELLOW,
            bg="#17150c"
        )
        self.metric_signal.config(text="0.00")
        self.metric_noise.config(text="0.00")
        self.metric_motion.config(text="0.00")
        self.metric_conf.config(text="0%")
        self.metric_packets.config(text="0")
        self.help_label.config(
            text="System refreshed. Keep the sensing field empty for calibration.",
            fg=YELLOW
        )

        # Schedule a clean worker restart after the old thread gets time to close.
        self.after(350, self._restart_after_refresh)

    def _restart_after_refresh(self):
        # Create a fresh event so the new worker is not immediately stopped.
        self.stop_event = threading.Event()

        # Drain stale queue messages.
        try:
            while True:
                self.q.get_nowait()
        except queue.Empty:
            pass

        self.start_serial()

        self.refresh_btn.config(
            state="normal",
            text="⟳  REFRESH SYSTEM"
        )

    # --------------------------------------------------------
    # EXIT
    # --------------------------------------------------------

    def on_close(self):
        self.stop_event.set()
        self.destroy()


# ============================================================
# MAIN
# ============================================================

if __name__ == "__main__":
    app = CSI3DDashboard()
    app.mainloop()
