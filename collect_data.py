import json
import math
import random
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

# ============================================================
# CONFIGURATION
# ============================================================

HOST = "0.0.0.0"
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

# Distance used to group nearby signal observations
CLUSTER_DISTANCE = 1.25

# ============================================================
# GLOBAL DATA
# ============================================================

lock = threading.Lock()

system_data = {
    "nodes": {},
    "people": [],
    "last_update": 0,
    "demo": True
}

# Initialize nodes

for name, position in ESP32_NODES.items():

    system_data["nodes"][name] = {
        "x": position["x"],
        "y": position["y"],
        "signal": -50,
        "activity": 0,
        "connected": False,
        "last_seen": 0
    }


# ============================================================
# CSI FEATURE STORAGE
# ============================================================

# Each node stores observations.
#
# An observation is:
#
# {
#   "x": estimated_x,
#   "y": estimated_y,
#   "energy": signal/activity,
#   "timestamp": ...
# }

observations = {
    "ESP32-1": [],
    "ESP32-2": [],
    "ESP32-3": []
}


# ============================================================
# UTILITY FUNCTIONS
# ============================================================

def distance(x1, y1, x2, y2):

    return math.sqrt(
        (x1 - x2) ** 2 +
        (y1 - y2) ** 2
    )


def clamp(value, minimum, maximum):

    return max(
        minimum,
        min(maximum, value)
    )


# ============================================================
# SIMPLE MULTI-PERSON CLUSTERING
# ============================================================

def cluster_people(points):

    """
    Groups nearby signal-derived positions.

    This is a prototype clustering algorithm.
    Later this can be replaced with DBSCAN/KMeans/ML.
    """

    if not points:
        return []

    clusters = []

    for point in points:

        best_cluster = None
        best_distance = float("inf")

        for cluster in clusters:

            d = distance(
                point["x"],
                point["y"],
                cluster["x"],
                cluster["y"]
            )

            if d < best_distance:

                best_distance = d
                best_cluster = cluster

        if (
            best_cluster is not None
            and best_distance <= CLUSTER_DISTANCE
        ):

            best_cluster["points"].append(point)

            count = len(best_cluster["points"])

            best_cluster["x"] = (
                sum(p["x"] for p in best_cluster["points"])
                / count
            )

            best_cluster["y"] = (
                sum(p["y"] for p in best_cluster["points"])
                / count
            )

            best_cluster["energy"] = (
                sum(p["energy"] for p in best_cluster["points"])
                / count
            )

        else:

            clusters.append({
                "x": point["x"],
                "y": point["y"],
                "energy": point["energy"],
                "points": [point]
            })

    return clusters


# ============================================================
# POSITION ESTIMATION
# ============================================================

def estimate_position(node_measurements):

    """
    Weighted position estimation.

    node_measurements:

    [
        {
            "node": "ESP32-1",
            "strength": ...
        },
        ...
    ]

    Stronger CSI response gets higher weight.

    NOTE:
    This is an initial estimator. Real deployment should
    use a calibrated CSI-to-position model.
    """

    total_weight = 0
    x = 0
    y = 0

    for measurement in node_measurements:

        node = measurement["node"]
        strength = measurement["strength"]

        if node not in ESP32_NODES:
            continue

        position = ESP32_NODES[node]

        # Convert signal strength into a positive weight.
        #
        # Example:
        # -40 dBm → stronger
        # -70 dBm → weaker

        weight = max(
            0.1,
            strength + 100
        )

        x += position["x"] * weight
        y += position["y"] * weight

        total_weight += weight

    if total_weight == 0:

        return None

    x /= total_weight
    y /= total_weight

    x = clamp(
        x,
        0,
        ROOM_WIDTH
    )

    y = clamp(
        y,
        0,
        ROOM_HEIGHT
    )

    return x, y


# ============================================================
# MULTI-PERSON PROCESSING
# ============================================================

def process_people():

    """
    Combines observations from all three ESP32 nodes
    and calculates multiple person positions.
    """

    all_points = []

    current_time = time.time()

    for node_name in ESP32_NODES:

        node_observations = observations[node_name]

        # Remove old observations

        observations[node_name] = [
            obs
            for obs in node_observations
            if current_time - obs["timestamp"] < 2.0
        ]

        all_points.extend(
            observations[node_name]
        )

    clusters = cluster_people(
        all_points
    )

    people = []

    for index, cluster in enumerate(clusters):

        if len(people) >= MAX_PEOPLE:
            break

        people.append({

            "id": f"P{index + 1:02d}",

            "x": round(
                cluster["x"],
                2
            ),

            "y": round(
                cluster["y"],
                2
            ),

            "activity": round(
                cluster["energy"],
                2
            ),

            "samples": len(
                cluster["points"]
            ),

            "status": (
                "MOVING"
                if cluster["energy"] > 20
                else "STATIONARY"
            )
        })

    system_data["people"] = people
    system_data["last_update"] = current_time


# ============================================================
# RECEIVE ESP32 DATA
# ============================================================

def receive_csi_data(data):

    """
    Expected JSON:

    {
        "node": "ESP32-1",
        "signal": -45,
        "activity": 31,
        "x": 2.5,
        "y": 3.2
    }

    The x/y fields can initially be generated by your
    CSI processing algorithm.

    Later we replace these with the actual CSI position
    estimator.
    """

    node = data.get("node")

    if node not in ESP32_NODES:
        return False

    signal = float(
        data.get(
            "signal",
            -60
        )
    )

    activity = float(
        data.get(
            "activity",
            0
        )
    )

    # Position generated by CSI processor

    x = float(
        data.get(
            "x",
            ESP32_NODES[node]["x"]
        )
    )

    y = float(
        data.get(
            "y",
            ESP32_NODES[node]["y"]
        )
    )

    x = clamp(
        x,
        0,
        ROOM_WIDTH
    )

    y = clamp(
        y,
        0,
        ROOM_HEIGHT
    )

    now = time.time()

    with lock:

        system_data["nodes"][node].update({

            "signal": signal,

            "activity": activity,

            "connected": True,

            "last_seen": now
        })

        observations[node].append({

            "x": x,

            "y": y,

            "energy": activity,

            "timestamp": now
        })

        # Keep memory small

        observations[node] = observations[node][-100:]

        process_people()

    return True


# ============================================================
# DEMO MULTI-PERSON DATA
# ============================================================

demo_people = [

    {
        "x": 2.0,
        "y": 2.0,
        "vx": 0.02,
        "vy": 0.01
    },

    {
        "x": 5.0,
        "y": 2.5,
        "vx": -0.015,
        "vy": 0.02
    },

    {
        "x": 3.5,
        "y": 4.5,
        "vx": 0.01,
        "vy": -0.015
    }
]


def demo_loop():

    while True:

        if not system_data["demo"]:

            time.sleep(1)

            continue

        for person in demo_people:

            person["x"] += person["vx"]
            person["y"] += person["vy"]

            if person["x"] < 0.8 or person["x"] > 7.2:

                person["vx"] *= -1

            if person["y"] < 0.8 or person["y"] > 5.2:

                person["vy"] *= -1

        # Clear old observations

        now = time.time()

        with lock:

            for node in ESP32_NODES:

                observations[node].clear()

            # Generate measurements from each ESP32

            for person in demo_people:

                for node_name, node in ESP32_NODES.items():

                    real_distance = distance(
                        person["x"],
                        person["y"],
                        node["x"],
                        node["y"]
                    )

                    # Simulated signal strength

                    signal = (
                        -35
                        - real_distance * 5
                        + random.uniform(
                            -2,
                            2
                        )
                    )

                    activity = random.uniform(
                        15,
                        40
                    )

                    # Small measurement noise

                    measured_x = (
                        person["x"]
                        + random.uniform(
                            -0.35,
                            0.35
                        )
                    )

                    measured_y = (
                        person["y"]
                        + random.uniform(
                            -0.35,
                            0.35
                        )
                    )

                    observations[node_name].append({

                        "x": clamp(
                            measured_x,
                            0,
                            ROOM_WIDTH
                        ),

                        "y": clamp(
                            measured_y,
                            0,
                            ROOM_HEIGHT
                        ),

                        "energy": activity,

                        "timestamp": now
                    })

                    system_data["nodes"][
                        node_name
                    ].update({

                        "signal": round(
                            signal,
                            1
                        ),

                        "activity": round(
                            activity,
                            1
                        ),

                        "connected": True,

                        "last_seen": now
                    })

            process_people()

        time.sleep(0.25)


# ============================================================
# WEB UI
# ============================================================

HTML = r"""
<!DOCTYPE html>

<html>

<head>

<meta charset="UTF-8">

<title>CSI Sense</title>

<style>

* {
    box-sizing: border-box;
}

body {

    margin: 0;

    background: #07111f;

    color: #eaf2ff;

    font-family:
        Arial,
        sans-serif;
}

header {

    padding: 20px 30px;

    background: #0b1829;

    border-bottom:
        1px solid #243a53;

    display: flex;

    justify-content:
        space-between;

    align-items: center;
}

.logo {

    font-size: 24px;

    font-weight: bold;
}

.logo span {

    color: #00d9ff;
}

.status {

    color: #24e58a;
}

main {

    max-width: 1200px;

    margin: auto;

    padding: 25px;
}

.dashboard {

    display: grid;

    grid-template-columns:
        1fr 300px;

    gap: 20px;
}

.map {

    position: relative;

    height: 600px;

    background:

        linear-gradient(
            #17304a 1px,
            transparent 1px
        ),

        linear-gradient(
            90deg,
            #17304a 1px,
            transparent 1px
        );

    background-size: 50px 50px;

    border:
        1px solid #36516b;

    border-radius: 15px;

    overflow: hidden;
}

.wall {

    position: absolute;

    left: 7%;

    top: 7%;

    width: 86%;

    height: 86%;

    border:
        3px solid #708aa3;
}

.node {

    position: absolute;

    width: 22px;

    height: 22px;

    border-radius: 50%;

    background: #00d9ff;

    box-shadow:
        0 0 20px #00d9ff;

    transform:
        translate(-50%, -50%);
}

.node-label {

    position: absolute;

    transform:
        translate(-50%, 15px);

    color: #00d9ff;

    font-size: 12px;

    white-space: nowrap;
}

.person {

    position: absolute;

    width: 20px;

    height: 20px;

    background: #ffbd59;

    border-radius: 50%;

    transform:
        translate(-50%, -50%);

    box-shadow:
        0 0 18px #ffbd59;

    transition:
        left .3s linear,
        top .3s linear;
}

.person-label {

    position: absolute;

    top: 24px;

    left: -10px;

    font-size: 11px;

    white-space: nowrap;
}

.panel {

    display: flex;

    flex-direction: column;

    gap: 15px;
}

.card {

    background: #0d1d30;

    border:
        1px solid #203952;

    border-radius: 12px;

    padding: 18px;
}

.value {

    font-size: 28px;

    color: #00d9ff;

    margin-top: 5px;
}

.person-row {

    padding: 12px;

    border-bottom:
        1px solid #203952;
}

.person-row:last-child {

    border-bottom: none;
}

.person-id {

    color: #ffbd59;

    font-weight: bold;
}

.small {

    color: #829ab3;

    font-size: 13px;
}

@media(max-width: 800px) {

    .dashboard {

        grid-template-columns: 1fr;
    }
}

</style>

</head>

<body>

<header>

<div class="logo">
CSI<span>SENSE</span>
</div>

<div class="status">
● 3 ESP32 NETWORK
</div>

</header>

<main>

<h1>
Multi-Person CSI Tracking
</h1>

<p class="small">
Three-node CSI spatial sensing
</p>

<div class="dashboard">

<div class="map" id="map">

<div class="wall"></div>

</div>

<div class="panel">

<div class="card">

<div class="small">
PEOPLE DETECTED
</div>

<div
class="value"
id="peopleCount">
0
</div>

</div>

<div class="card">

<div class="small">
ESP32 NODES
</div>

<div
class="value">
3
</div>

</div>

<div class="card">

<div class="small">
LIVE TRACKING
</div>

<div
class="value">
ON
</div>

</div>

<div class="card">

<h3>
People
</h3>

<div id="peopleList">
Waiting...
</div>

</div>

</div>

</div>

</main>


<script>

const map =
document.getElementById("map");

const peopleElements = {};

const nodes = {

"ESP32-1": {
x: 0.5,
y: 0.5
},

"ESP32-2": {
x: 7.5,
y: 0.5
},

"ESP32-3": {
x: 4.0,
y: 5.5
}

};

function createNodes() {

Object.entries(nodes).forEach(
([name, position]) => {

const node =
document.createElement("div");

node.className =
"node";

const left =
(position.x / 8) * 86 + 7;

const top =
(position.y / 6) * 86 + 7;

node.style.left =
left + "%";

node.style.top =
top + "%";

map.appendChild(node);

const label =
document.createElement("div");

label.className =
"node-label";

label.innerText =
name;

label.style.left =
left + "%";

label.style.top =
top + "%";

map.appendChild(label);

});

}

function updatePeople(people) {

document.getElementById(
"peopleCount"
).innerText =
people.length;

const list =
document.getElementById(
"peopleList"
);

list.innerHTML = "";

const activeIds = [];

people.forEach(person => {

activeIds.push(person.id);

let element =
peopleElements[person.id];

if (!element) {

element =
document.createElement("div");

element.className =
"person";

const label =
document.createElement(
"span"
);

label.className =
"person-label";

element.appendChild(label);

map.appendChild(element);

peopleElements[
person.id
] = element;

}

const left =
(person.x / 8) * 86 + 7;

const top =
(person.y / 6) * 86 + 7;

element.style.left =
left + "%";

element.style.top =
top + "%";

element
.querySelector(
".person-label"
)
.innerText =
person.id;

const row =
document.createElement(
"div"
);

row.className =
"person-row";

row.innerHTML = `

<div class="person-id">
${person.id}
</div>

<div>
Position:
${person.x}m,
${person.y}m
</div>

<div class="small">
${person.status}
•
CSI samples:
${person.samples}
</div>

`;

list.appendChild(row);

});

Object.keys(
peopleElements
).forEach(id => {

if (!activeIds.includes(id)) {

peopleElements[id].remove();

delete peopleElements[id];

}

});

}

async function update() {

try {

const response =
await fetch("/api/status");

const data =
await response.json();

updatePeople(
data.people
);

}

catch(error) {

console.log(
"Connection error",
error
);

}

}

createNodes();

setInterval(
update,
300
);

update();

</script>

</body>

</html>
"""


# ============================================================
# HTTP SERVER
# ============================================================

class DashboardHandler(
    BaseHTTPRequestHandler
):

    def send_json(self, data):

        payload =
            json.dumps(data).encode(
                "utf-8"
            )

        self.send_response(200)

        self.send_header(
            "Content-Type",
            "application/json"
        )

        self.send_header(
            "Content-Length",
            str(len(payload))
        )

        self.send_header(
            "Access-Control-Allow-Origin",
            "*"
        )

        self.end_headers()

        self.wfile.write(
            payload
        )


    def do_GET(self):

        path =
            urlparse(
                self.path
            ).path

        if path == "/":

            payload =
                HTML.encode(
                    "utf-8"
                )

            self.send_response(200)

            self.send_header(
                "Content-Type",
                "text/html"
            )

            self.send_header(
                "Content-Length",
                str(len(payload))
            )

            self.end_headers()

            self.wfile.write(
                payload
            )

            return


        if path == "/api/status":

            with lock:

                response = {

                    "people":
                        system_data[
                            "people"
                        ],

                    "nodes":
                        system_data[
                            "nodes"
                        ],

                    "room": {

                        "width":
                            ROOM_WIDTH,

                        "height":
                            ROOM_HEIGHT
                    },

                    "timestamp":
                        system_data[
                            "last_update"
                        ]
                }

            self.send_json(
                response
            )

            return


        self.send_response(404)

        self.end_headers()


    def do_POST(self):

        path =
            urlparse(
                self.path
            ).path

        if path == "/api/csi":

            try:

                length =
                    int(
                        self.headers.get(
                            "Content-Length",
                            0
                        )
                    )

                body =
                    self.rfile.read(
                        length
                    )

                data =
                    json.loads(
                        body
                    )

                success =
                    receive_csi_data(
                        data
                    )

                self.send_json({

                    "success":
                        success

                })

            except Exception as error:

                self.send_json({

                    "success":
                        False,

                    "error":
                        str(error)

                })

            return

        if path == "/api/demo":

            try:

                length =
                    int(
                        self.headers.get(
                            "Content-Length",
                            0
                        )
                    )

                body =
                    self.rfile.read(
                        length
                    )

                data =
                    json.loads(
                        body
                    )

                system_data[
                    "demo"
                ] = bool(
                    data.get(
                        "enabled",
                        True
                    )
                )

                self.send_json({

                    "success":
                        True,

                    "demo":
                        system_data[
                            "demo"
                        ]

                })

            except Exception as error:

                self.send_json({

                    "success":
                        False,

                    "error":
                        str(error)

                })

            return

        self.send_response(404)

        self.end_headers()


# ============================================================
# MAIN
# ============================================================

def main():

    print()
    print("=" * 55)
    print("        CSI SENSE - MULTI PERSON TRACKER")
    print("=" * 55)
    print()
    print("ESP32 Nodes:")

    for name, position in ESP32_NODES.items():

        print(
            f"  {name}: "
            f"X={position['x']}m "
            f"Y={position['y']}m"
        )

    print()
    print(
        f"Room: "
        f"{ROOM_WIDTH}m x "
        f"{ROOM_HEIGHT}m"
    )

    print()
    print(
        f"Dashboard: "
        f"http://localhost:{PORT}"
    )

    print()
    print(
        "Demo multi-person tracking: ON"
    )

    print()
    print(
        "Press CTRL+C to stop."
    )

    print("=" * 55)

    # Start demo thread

    demo_thread =
        threading.Thread(
            target=demo_loop,
            daemon=True
        )

    demo_thread.start()

    # Start server

    server =
        ThreadingHTTPServer(
            (HOST, PORT),
            DashboardHandler
        )

    try:

        server.serve_forever()

    except KeyboardInterrupt:

        print(
            "\nStopping CSI Sense..."
        )

        server.shutdown()


if __name__ == "__main__":

    main()