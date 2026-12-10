"""
CSI Sense Multi-Node HTTP Server & 2D Web Dashboard.

Note on filename:
This script is named ``collect_data.py`` for repository backward compatibility,
but it acts as the HTTP ingestion server, multi-node aggregator, and browser
dashboard (``http://127.0.0.1:5000`` by default). To record labeled serial CSI
frames to CSV, use ``record_csi_dataset.py``.

Important localization disclaimer:
- In demo mode (enabled by default unless ``--no-demo`` is passed), displayed
  people are *simulated* moving targets (``source: "demo_simulation"``).
- In live mode, ``estimate_position()`` computes a *coarse signal-weighted
  anchor centroid* (``source: "proximity_heuristic"``) when 2+ nodes report
  activity without explicit X/Y coordinates. It is NOT calibrated ToF/AoA/CSI
  fingerprinting localization.
"""

import argparse
import copy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
import random
import threading
import time
from urllib.parse import urlparse


# ============================================================
# CONFIGURATION
# ============================================================

HOST = "127.0.0.1"         # Safe localhost default; pass --host 0.0.0.0 for LAN ESP32 nodes
PORT = 5000

ROOM_WIDTH = 8.0
ROOM_HEIGHT = 6.0

# Three ESP32 anchor positions in meters
ESP32_NODES = {
    "ESP32-1": {"x": 0.5, "y": 0.5},
    "ESP32-2": {"x": 7.5, "y": 0.5},
    "ESP32-3": {"x": 4.0, "y": 5.5},
}

MAX_PEOPLE = 10
CLUSTER_DISTANCE = 1.25
OBSERVATION_TTL_SECONDS = 2.0
NODE_TIMEOUT_SECONDS = 5.0
MAX_BODY_BYTES = 65536


# ============================================================
# GLOBAL DATA (GUARDED BY lock)
# ============================================================

lock = threading.Lock()
CORS_ORIGIN = None  # Disabled by default; set via --cors-origin if needed

system_data = {
    "nodes": {},
    "people": [],
    "last_update": 0.0,
    "demo": True,
}

observations = {name: [] for name in ESP32_NODES}
# Track latest per-node telemetry for multi-node synchronization & packet-drop metrics
node_telemetry = {}


def _init_nodes():
    for name, position in ESP32_NODES.items():
        system_data["nodes"][name] = {
            "x": position["x"],
            "y": position["y"],
            "signal": -50.0,
            "activity": 0.0,
            "connected": False,
            "last_seen": 0.0,
            "packets": 0,
            "dropped_seq": 0,
            "last_seq": None,
            "channel": None,
            "noise_floor": None,
        }


_init_nodes()


# ============================================================
# UTILITY FUNCTIONS
# ============================================================

def distance(x1, y1, x2, y2):
    return math.sqrt((x1 - x2) ** 2 + (y1 - y2) ** 2)


def clamp(value, minimum, maximum):
    return max(minimum, min(maximum, value))


def _is_finite_number(val):
    if isinstance(val, bool):
        return False
    try:
        num = float(val)
    except (TypeError, ValueError):
        return False
    return math.isfinite(num)


# ============================================================
# PROTOTYPE CLUSTERING & COARSE PROXIMITY ESTIMATOR
# ============================================================

def cluster_people(points):
    """
    Greedy single-pass spatial clustering for nearby observations.

    This is an order-dependent prototype heuristic; later it can be replaced
    with DBSCAN or a calibrated multi-target tracker.
    """
    if not points:
        return []

    clusters = []
    for point in points:
        best_cluster = None
        best_distance = float("inf")

        for cluster in clusters:
            d = distance(point["x"], point["y"], cluster["x"], cluster["y"])
            if d < best_distance:
                best_distance = d
                best_cluster = cluster

        if best_cluster is not None and best_distance <= CLUSTER_DISTANCE:
            best_cluster["points"].append(point)
            count = len(best_cluster["points"])
            best_cluster["x"] = sum(p["x"] for p in best_cluster["points"]) / count
            best_cluster["y"] = sum(p["y"] for p in best_cluster["points"]) / count
            best_cluster["energy"] = (
                sum(p["energy"] for p in best_cluster["points"]) / count
            )
            best_cluster["sources"].add(point.get("source", "unknown"))
        else:
            clusters.append(
                {
                    "x": point["x"],
                    "y": point["y"],
                    "energy": point["energy"],
                    "points": [point],
                    "sources": {point.get("source", "unknown")},
                }
            )

    return clusters


def estimate_position(node_measurements):
    """
    Coarse proximity-weighted centroid across ESP32 anchor nodes.

    WARNING:
    This is a heuristic based on anchor weights, NOT calibrated ranging,
    AoA, or CSI fingerprinting localization. Multipath and wall attenuation
    will cause substantial spatial error in real rooms.
    """
    total_weight = 0.0
    x = 0.0
    y = 0.0

    for measurement in node_measurements:
        node = measurement.get("node")
        strength = measurement.get("strength")
        if node not in ESP32_NODES or not _is_finite_number(strength):
            continue

        position = ESP32_NODES[node]
        # Map dBm-like signal (-100..-20) + optional activity into positive weight
        weight = max(0.1, float(strength) + 100.0)
        x += position["x"] * weight
        y += position["y"] * weight
        total_weight += weight

    if total_weight <= 0.0:
        return None

    return (
        clamp(x / total_weight, 0.0, ROOM_WIDTH),
        clamp(y / total_weight, 0.0, ROOM_HEIGHT),
    )


# ============================================================
# MULTI-PERSON / MULTI-NODE PROCESSING (CALLER HOLDS lock)
# ============================================================

def _refresh_node_health(now):
    for node_info in system_data["nodes"].values():
        last_seen = node_info.get("last_seen", 0.0)
        node_info["connected"] = bool(
            last_seen > 0.0 and (now - last_seen) <= NODE_TIMEOUT_SECONDS
        )


def process_people(now=None):
    """
    Expire stale observations, refresh node connectivity, and compute targets.
    Must be called with ``lock`` held.
    """
    current_time = time.time() if now is None else now
    _refresh_node_health(current_time)

    all_points = []
    for node_name in ESP32_NODES:
        observations[node_name] = [
            obs
            for obs in observations[node_name]
            if (current_time - obs["timestamp"]) < OBSERVATION_TTL_SECONDS
        ]
        all_points.extend(observations[node_name])

    # If nodes posted live activity without explicit coordinates, synthesize a
    # single coarse proximity centroid across currently active nodes (2+ nodes).
    if not all_points and not system_data["demo"]:
        active_nodes = [
            {"node": name, "strength": t["signal"], "activity": t["activity"]}
            for name, t in node_telemetry.items()
            if (current_time - t["timestamp"]) < OBSERVATION_TTL_SECONDS
            and t["activity"] > 0.0
        ]
        if len(active_nodes) >= 2:
            est = estimate_position(active_nodes)
            if est is not None:
                avg_act = sum(n["activity"] for n in active_nodes) / len(active_nodes)
                all_points.append(
                    {
                        "x": est[0],
                        "y": est[1],
                        "energy": avg_act,
                        "timestamp": current_time,
                        "source": "proximity_heuristic",
                    }
                )

    clusters = cluster_people(all_points)
    people = []
    for index, cluster in enumerate(clusters):
        if len(people) >= MAX_PEOPLE:
            break

        sources = sorted(cluster["sources"])
        source_label = sources[0] if len(sources) == 1 else "mixed"
        people.append(
            {
                "id": f"P{index + 1:02d}",
                "x": round(cluster["x"], 2),
                "y": round(cluster["y"], 2),
                "activity": round(cluster["energy"], 2),
                "samples": len(cluster["points"]),
                "status": "MOVING" if cluster["energy"] > 20 else "STATIONARY",
                "source": source_label,
            }
        )

    system_data["people"] = people
    system_data["last_update"] = current_time


# ============================================================
# RECEIVE ESP32 DATA
# ============================================================

def receive_csi_data(data):
    """
    Validate and ingest JSON node telemetry.

    Expected JSON:
    {
        "node": "ESP32-1",
        "signal": -45,
        "activity": 31,
        "x": 2.5,        # optional
        "y": 3.2,        # optional
        "seq": 104,      # optional monotonic packet sequence for drop detection
        "timestamp": ... # optional sender epoch timestamp
    }
    Returns (success: bool, error_message: str | None).
    """
    if not isinstance(data, dict):
        return False, "Payload must be a JSON object."

    node = data.get("node")
    if node not in ESP32_NODES:
        return False, f"Unknown or missing node '{node}'."

    signal_raw = data.get("signal", -60.0)
    activity_raw = data.get("activity", 0.0)
    if not _is_finite_number(signal_raw) or not _is_finite_number(activity_raw):
        return False, "'signal' and 'activity' must be finite numbers."

    signal = float(signal_raw)
    activity = max(0.0, float(activity_raw))

    has_xy = "x" in data and "y" in data
    if has_xy:
        if not _is_finite_number(data["x"]) or not _is_finite_number(data["y"]):
            return False, "'x' and 'y' must be finite numbers."
        x = clamp(float(data["x"]), 0.0, ROOM_WIDTH)
        y = clamp(float(data["y"]), 0.0, ROOM_HEIGHT)

    seq = data.get("seq")
    if seq is not None and (isinstance(seq, bool) or not isinstance(seq, int)):
        return False, "'seq' must be an integer when provided."

    channel = data.get("channel")
    if channel is not None and (isinstance(channel, bool) or not isinstance(channel, int)):
        return False, "'channel' must be an integer when provided."

    noise_floor = data.get("noise_floor")
    if noise_floor is not None and not _is_finite_number(noise_floor):
        return False, "'noise_floor' must be a finite number when provided."

    now = time.time()
    sender_ts = data.get("timestamp")
    obs_ts = now
    if _is_finite_number(sender_ts):
        # Accept sender timestamp only if within 5s of host clock to handle clock skew safely
        if abs(float(sender_ts) - now) <= 5.0:
            obs_ts = float(sender_ts)

    with lock:
        node_state = system_data["nodes"][node]
        dropped = node_state["dropped_seq"]
        last_seq = node_state["last_seq"]
        if seq is not None and last_seq is not None and seq > last_seq + 1:
            dropped += seq - last_seq - 1

        node_state.update(
            {
                "signal": round(signal, 2),
                "activity": round(activity, 2),
                "connected": True,
                "last_seen": now,
                "packets": node_state["packets"] + 1,
                "dropped_seq": dropped,
                "last_seq": seq if seq is not None else last_seq,
                "channel": channel if channel is not None else node_state["channel"],
                "noise_floor": (
                    float(noise_floor)
                    if noise_floor is not None
                    else node_state["noise_floor"]
                ),
            }
        )

        node_telemetry[node] = {
            "signal": signal,
            "activity": activity,
            "timestamp": obs_ts,
        }

        if has_xy:
            observations[node].append(
                {
                    "x": x,
                    "y": y,
                    "energy": activity,
                    "timestamp": obs_ts,
                    "source": "node_reported",
                }
            )
            observations[node] = observations[node][-100:]

        process_people(now)

    return True, None


# ============================================================
# DEMO MULTI-PERSON DATA (SIMULATION ONLY)
# ============================================================

demo_people = [
    {"x": 2.0, "y": 2.0, "vx": 0.02, "vy": 0.01},
    {"x": 5.0, "y": 2.5, "vx": -0.015, "vy": 0.02},
    {"x": 3.5, "y": 4.5, "vx": 0.01, "vy": -0.015},
]


def demo_loop():
    while True:
        with lock:
            demo_enabled = system_data["demo"]

        if not demo_enabled:
            time.sleep(0.5)
            continue

        now = time.time()
        with lock:
            if not system_data["demo"]:
                continue

            for person in demo_people:
                person["x"] += person["vx"]
                person["y"] += person["vy"]
                if person["x"] < 0.8 or person["x"] > 7.2:
                    person["vx"] *= -1
                if person["y"] < 0.8 or person["y"] > 5.2:
                    person["vy"] *= -1

            for node in ESP32_NODES:
                observations[node].clear()

            for person in demo_people:
                for node_name, node in ESP32_NODES.items():
                    real_distance = distance(
                        person["x"], person["y"], node["x"], node["y"]
                    )
                    signal = -35 - real_distance * 5 + random.uniform(-2, 2)
                    activity = random.uniform(15, 40)
                    measured_x = person["x"] + random.uniform(-0.35, 0.35)
                    measured_y = person["y"] + random.uniform(-0.35, 0.35)

                    observations[node_name].append(
                        {
                            "x": clamp(measured_x, 0.0, ROOM_WIDTH),
                            "y": clamp(measured_y, 0.0, ROOM_HEIGHT),
                            "energy": activity,
                            "timestamp": now,
                            "source": "demo_simulation",
                        }
                    )

                    system_data["nodes"][node_name].update(
                        {
                            "signal": round(signal, 1),
                            "activity": round(activity, 1),
                            "connected": True,
                            "last_seen": now,
                        }
                    )

            process_people(now)

        time.sleep(0.25)


# ============================================================
# WEB UI (XSS-SAFE DOM UPDATES, EXPLICIT DEMO/LIVE DISTINCTION)
# ============================================================

HTML = r"""
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<title>CSI Sense</title>
<style>
* { box-sizing: border-box; }
body {
    margin: 0;
    background: #07111f;
    color: #eaf2ff;
    font-family: Arial, sans-serif;
}
header {
    padding: 18px 30px;
    background: #0b1829;
    border-bottom: 1px solid #243a53;
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 12px;
    flex-wrap: wrap;
}
.logo { font-size: 24px; font-weight: bold; }
.logo span { color: #00d9ff; }
.header-right { display: flex; align-items: center; gap: 14px; }
.badge {
    padding: 6px 12px;
    border-radius: 999px;
    font-size: 12px;
    font-weight: bold;
    border: 1px solid #243a53;
}
.badge-demo { background: #2c220a; color: #ffbd59; border-color: #7a5812; }
.badge-live { background: #0a2a1d; color: #24e58a; border-color: #1c6b48; }
button.toggle-btn {
    background: #122942;
    color: #eaf2ff;
    border: 1px solid #355a80;
    border-radius: 8px;
    padding: 7px 12px;
    cursor: pointer;
    font-size: 12px;
    font-weight: bold;
}
button.toggle-btn:hover { background: #1a3a5c; }
main { max-width: 1200px; margin: auto; padding: 25px; }
.dashboard { display: grid; grid-template-columns: 1fr 320px; gap: 20px; }
.map {
    position: relative;
    height: 600px;
    background:
        linear-gradient(#17304a 1px, transparent 1px),
        linear-gradient(90deg, #17304a 1px, transparent 1px);
    background-size: 50px 50px;
    border: 1px solid #36516b;
    border-radius: 15px;
    overflow: hidden;
}
.wall {
    position: absolute;
    left: 7%; top: 7%; width: 86%; height: 86%;
    border: 3px solid #708aa3;
}
.node {
    position: absolute;
    width: 22px; height: 22px;
    border-radius: 4px;
    background: #00d9ff;
    box-shadow: 0 0 16px #00d9ff;
    transform: translate(-50%, -50%);
}
.node.offline {
    background: #485b6e;
    box-shadow: none;
}
.node-label {
    position: absolute;
    transform: translate(-50%, 15px);
    color: #00d9ff;
    font-size: 12px;
    white-space: nowrap;
}
.person {
    position: absolute;
    width: 20px; height: 20px;
    background: #ffbd59;
    border-radius: 50%;
    transform: translate(-50%, -50%);
    box-shadow: 0 0 18px #ffbd59;
    transition: left .3s linear, top .3s linear;
}
.person.live {
    background: #24e58a;
    box-shadow: 0 0 18px #24e58a;
}
.person-label {
    position: absolute;
    top: 24px; left: -10px;
    font-size: 11px;
    white-space: nowrap;
}
.panel { display: flex; flex-direction: column; gap: 15px; }
.card {
    background: #0d1d30;
    border: 1px solid #203952;
    border-radius: 12px;
    padding: 18px;
}
.value { font-size: 28px; color: #00d9ff; margin-top: 5px; }
.person-row { padding: 10px 0; border-bottom: 1px solid #203952; }
.person-row:last-child { border-bottom: none; }
.person-id { color: #ffbd59; font-weight: bold; }
.person-id.live { color: #24e58a; }
.small { color: #829ab3; font-size: 13px; }
@media(max-width: 800px) { .dashboard { grid-template-columns: 1fr; } }
</style>
</head>
<body>
<header>
    <div class="logo">CSI<span>SENSE</span></div>
    <div class="header-right">
        <span id="modeBadge" class="badge badge-demo">SIMULATED DEMO DATA</span>
        <button id="toggleDemoBtn" class="toggle-btn" type="button">Switch to Live Mode</button>
    </div>
</header>
<main>
    <h1>Multi-Node CSI Spatial View</h1>
    <p class="small" id="subtitle">
        Squares = ESP32 anchors | Amber = simulated demo targets | Green = live heuristic/node estimates
    </p>
    <div class="dashboard">
        <div class="map" id="map"><div class="wall"></div></div>
        <div class="panel">
            <div class="card">
                <div class="small">TRACKED TARGETS</div>
                <div class="value" id="peopleCount">0</div>
            </div>
            <div class="card">
                <div class="small">ONLINE ESP32 NODES</div>
                <div class="value" id="onlineNodes">0 / 3</div>
            </div>
            <div class="card">
                <div class="small">DATA SOURCE</div>
                <div class="value" id="dataModeText" style="font-size:20px;">DEMO</div>
            </div>
            <div class="card">
                <h3 style="margin-top:0;">Targets</h3>
                <div id="peopleList" class="small">Waiting...</div>
            </div>
        </div>
    </div>
</main>
<script>
const map = document.getElementById("map");
const peopleElements = {};
const nodeElements = {};
let roomWidth = 8;
let roomHeight = 6;
let currentDemo = true;

function syncNodes(nodes) {
    let onlineCount = 0;
    const totalCount = Object.keys(nodes).length;

    Object.entries(nodes).forEach(([name, info]) => {
        if (info.connected) onlineCount += 1;

        if (!nodeElements[name]) {
            const node = document.createElement("div");
            node.className = "node";
            const label = document.createElement("div");
            label.className = "node-label";
            label.textContent = name;
            map.appendChild(node);
            map.appendChild(label);
            nodeElements[name] = { node, label };
        }

        const left = (info.x / roomWidth) * 86 + 7;
        const top = (info.y / roomHeight) * 86 + 7;
        const entry = nodeElements[name];
        entry.node.style.left = left + "%";
        entry.node.style.top = top + "%";
        entry.node.className = info.connected ? "node" : "node offline";
        entry.label.style.left = left + "%";
        entry.label.style.top = top + "%";
    });

    document.getElementById("onlineNodes").textContent = `${onlineCount} / ${totalCount}`;
}

function updatePeople(people, isDemo) {
    document.getElementById("peopleCount").textContent = String(people.length);
    const list = document.getElementById("peopleList");
    list.textContent = "";

    if (people.length === 0) {
        const emptyMsg = document.createElement("div");
        emptyMsg.className = "small";
        emptyMsg.textContent = isDemo ? "Simulating..." : "No live node targets detected.";
        list.appendChild(emptyMsg);
    }

    const activeIds = [];
    people.forEach(person => {
        activeIds.push(person.id);
        let element = peopleElements[person.id];
        if (!element) {
            element = document.createElement("div");
            const label = document.createElement("span");
            label.className = "person-label";
            element.appendChild(label);
            map.appendChild(element);
            peopleElements[person.id] = element;
        }

        const isSim = person.source === "demo_simulation";
        element.className = isSim ? "person" : "person live";
        element.style.left = ((person.x / roomWidth) * 86 + 7) + "%";
        element.style.top = ((person.y / roomHeight) * 86 + 7) + "%";
        element.querySelector(".person-label").textContent = person.id;

        const row = document.createElement("div");
        row.className = "person-row";

        const idDiv = document.createElement("div");
        idDiv.className = isSim ? "person-id" : "person-id live";
        idDiv.textContent = person.id;

        const posDiv = document.createElement("div");
        posDiv.textContent = `Position: ${person.x}m, ${person.y}m`;

        const metaDiv = document.createElement("div");
        metaDiv.className = "small";
        metaDiv.textContent = `${person.status} • samples: ${person.samples} • ${person.source}`;

        row.appendChild(idDiv);
        row.appendChild(posDiv);
        row.appendChild(metaDiv);
        list.appendChild(row);
    });

    Object.keys(peopleElements).forEach(id => {
        if (!activeIds.includes(id)) {
            peopleElements[id].remove();
            delete peopleElements[id];
        }
    });
}

function updateModeBanner(isDemo) {
    currentDemo = isDemo;
    const badge = document.getElementById("modeBadge");
    const btn = document.getElementById("toggleDemoBtn");
    const modeText = document.getElementById("dataModeText");

    if (isDemo) {
        badge.textContent = "SIMULATED DEMO DATA";
        badge.className = "badge badge-demo";
        btn.textContent = "Switch to Live Mode";
        modeText.textContent = "DEMO";
    } else {
        badge.textContent = "LIVE HARDWARE MODE";
        badge.className = "badge badge-live";
        btn.textContent = "Switch to Demo Mode";
        modeText.textContent = "LIVE";
    }
}

document.getElementById("toggleDemoBtn").addEventListener("click", async () => {
    try {
        await fetch("/api/demo", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ enabled: !currentDemo }),
        });
        await update();
    } catch (err) {
        console.log("Failed to toggle mode", err);
    }
});

async function update() {
    try {
        const response = await fetch("/api/status");
        const data = await response.json();
        if (data.room) {
            roomWidth = data.room.width || 8;
            roomHeight = data.room.height || 6;
        }
        updateModeBanner(Boolean(data.demo));
        syncNodes(data.nodes || {});
        updatePeople(data.people || [], Boolean(data.demo));
    } catch (error) {
        console.log("Connection error", error);
    }
}

setInterval(update, 300);
update();
</script>
</body>
</html>
"""


# ============================================================
# HTTP SERVER
# ============================================================

class ReusableThreadingHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


class DashboardHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        # Keep console output clean unless debugging
        pass

    def send_json(self, data, status=200):
        payload = json.dumps(data).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        if CORS_ORIGIN:
            self.send_header("Access-Control-Allow-Origin", CORS_ORIGIN)
        self.end_headers()
        self.wfile.write(payload)

    def _read_json_body(self):
        raw_len = self.headers.get("Content-Length", "0")
        try:
            length = int(raw_len)
        except ValueError:
            return None, (400, "Invalid Content-Length header.")

        if length < 0:
            return None, (400, "Negative Content-Length header.")
        if length > MAX_BODY_BYTES:
            return None, (413, f"Request body exceeds {MAX_BODY_BYTES} bytes.")

        body = self.rfile.read(length)
        try:
            return json.loads(body.decode("utf-8")), None
        except Exception as exc:
            return None, (400, f"Invalid JSON: {exc}")

    def do_GET(self):
        path = urlparse(self.path).path

        if path == "/":
            payload = HTML.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return

        if path == "/api/status":
            with lock:
                if not system_data["demo"]:
                    process_people()
                snapshot = {
                    "people": copy.deepcopy(system_data["people"]),
                    "nodes": copy.deepcopy(system_data["nodes"]),
                    "room": {"width": ROOM_WIDTH, "height": ROOM_HEIGHT},
                    "demo": system_data["demo"],
                    "timestamp": system_data["last_update"],
                }
            self.send_json(snapshot, status=200)
            return

        self.send_json({"error": "Not found"}, status=404)

    def do_POST(self):
        path = urlparse(self.path).path

        if path == "/api/csi":
            data, err = self._read_json_body()
            if err is not None:
                code, msg = err
                self.send_json({"success": False, "error": msg}, status=code)
                return

            success, error_msg = receive_csi_data(data)
            if success:
                self.send_json({"success": True}, status=200)
            else:
                self.send_json(
                    {"success": False, "error": error_msg}, status=400
                )
            return

        if path == "/api/demo":
            data, err = self._read_json_body()
            if err is not None:
                code, msg = err
                self.send_json({"success": False, "error": msg}, status=code)
                return

            if not isinstance(data, dict) or not isinstance(
                data.get("enabled", True), bool
            ):
                self.send_json(
                    {"success": False, "error": "'enabled' must be a boolean."},
                    status=400,
                )
                return

            enabled = data.get("enabled", True)
            with lock:
                system_data["demo"] = enabled
                for node in ESP32_NODES:
                    observations[node].clear()
                node_telemetry.clear()
                if not enabled:
                    system_data["people"] = []
                    for info in system_data["nodes"].values():
                        info["connected"] = False
                        info["last_seen"] = 0.0
                else:
                    process_people()

            self.send_json({"success": True, "demo": enabled}, status=200)
            return

        self.send_json({"error": "Not found"}, status=404)


# ============================================================
# MAIN
# ============================================================

def create_server(host=HOST, port=PORT):
    return ReusableThreadingHTTPServer((host, port), DashboardHandler)


def parse_args():
    parser = argparse.ArgumentParser(
        description="CSI Sense Multi-Node HTTP Tracker & Web Dashboard"
    )
    parser.add_argument(
        "--host",
        default=HOST,
        help="Bind address (default 127.0.0.1; use 0.0.0.0 for LAN ESP32 nodes)",
    )
    parser.add_argument("--port", type=int, default=PORT, help="HTTP port")
    parser.add_argument(
        "--no-demo",
        action="store_true",
        help="Start in live mode with demo simulation disabled",
    )
    parser.add_argument(
        "--cors-origin",
        default=None,
        help="Optional Access-Control-Allow-Origin header value",
    )
    return parser.parse_args()


def main():
    global CORS_ORIGIN
    args = parse_args()
    CORS_ORIGIN = args.cors_origin

    with lock:
        system_data["demo"] = not args.no_demo

    print()
    print("=" * 55)
    print("        CSI SENSE - MULTI-NODE TRACKER SERVER")
    print("=" * 55)
    print()
    print("ESP32 Anchors:")
    for name, position in ESP32_NODES.items():
        print(f"  {name}: X={position['x']}m Y={position['y']}m")

    print()
    print(f"Room: {ROOM_WIDTH}m x {ROOM_HEIGHT}m")
    print(f"Dashboard: http://{args.host}:{args.port}")
    print(f"Demo simulation: {'ON' if not args.no_demo else 'OFF'}")
    print("Press CTRL+C to stop.")
    print("=" * 55)

    demo_thread = threading.Thread(target=demo_loop, daemon=True)
    demo_thread.start()

    server = create_server(args.host, args.port)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping CSI Sense...")
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    main()
