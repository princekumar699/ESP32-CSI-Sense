import http.client
import json
import os
import sys
import threading
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import collect_data
import csi_processing
import csi_visualizer


class TestCSIParser(unittest.TestCase):
    def test_legacy_csi_format_and_null_subcarrier_filtering(self):
        # First value=16 (payload len), includes two (0,0) null subcarriers and 6 valid pairs
        line = "CSI,16,0,0,3,4,6,8,0,0,5,12,8,15,9,12,12,16"
        pkt = csi_processing.parse_csi_line(line, timestamp=100.0)
        self.assertIsNotNone(pkt)
        self.assertEqual(pkt.format_type, "CSI")
        self.assertEqual(pkt.total_subcarriers, 8)
        self.assertEqual(pkt.valid_subcarriers, 6)
        # Non-zero amplitudes: 5, 10, 13, 17, 15, 20 -> min must be 5.0 (not 0.0!)
        self.assertAlmostEqual(pkt.amp_min, 5.0, places=5)
        self.assertAlmostEqual(pkt.amp_max, 20.0, places=5)
        self.assertEqual(pkt.csi_len, 16)

    def test_esp_csi_data_format_and_first_word_invalid(self):
        # Standard esp-csi line with first_word_invalid=1 (must drop first 2 I/Q pairs!)
        # First 2 pairs are corrupted huge values (999,999), next 6 pairs have amps=10
        line = (
            'CSI_DATA,1,24:6f:28:11:22:33,-47,11,1,7,0,1,1,0,0,0,0,-95,0,6,0,987654,0,84,0,16,1,'
            '"[999,999,999,999,6,8,6,8,6,8,6,8,6,8,6,8]"'
        )
        pkt = csi_processing.parse_csi_line(line, timestamp=200.0)
        self.assertIsNotNone(pkt)
        self.assertEqual(pkt.format_type, "CSI_DATA")
        self.assertTrue(pkt.first_word_invalid)
        self.assertEqual(pkt.rssi, -47)
        self.assertEqual(pkt.noise_floor, -95)
        self.assertEqual(pkt.channel, 6)
        self.assertEqual(pkt.device_timestamp, 987654)
        self.assertEqual(pkt.valid_subcarriers, 6)
        self.assertAlmostEqual(pkt.amp_median, 10.0, places=5)

    def test_compact_firmware_csi_data_format(self):
        # 8-column format emitted by firmware/main/main.c:
        # CSI_DATA,<node_id>,<timestamp>,<rssi>,<noise_floor>,<channel>,<len>,<first_word_invalid>,"[...]"
        header = "CSI_DATA_HEADER,node_id,timestamp,rssi,noise_floor,channel,len,first_word_invalid,data"
        self.assertIsNone(csi_processing.parse_csi_line(header))

        line = 'CSI_DATA,2,456789,-51,-94,11,16,1,"[999,999,999,999,3,4,6,8,5,12,8,15,9,12,12,16]"'
        pkt = csi_processing.parse_csi_line(line, timestamp=300.0)
        self.assertIsNotNone(pkt)
        self.assertEqual(pkt.format_type, "CSI_DATA")
        self.assertEqual(pkt.node_id, "ESP32-2")
        self.assertEqual(pkt.device_timestamp, 456789)
        self.assertEqual(pkt.rssi, -51)
        self.assertEqual(pkt.noise_floor, -94)
        self.assertEqual(pkt.channel, 11)
        self.assertEqual(pkt.csi_len, 16)
        self.assertTrue(pkt.first_word_invalid)
        # First 2 pairs discarded due to first_word_invalid=1; remaining 6 pairs have min amp 5.0
        self.assertEqual(pkt.valid_subcarriers, 6)
        self.assertAlmostEqual(pkt.amp_min, 5.0, places=5)

        # Verify NODE_ID 1, 2, 3 map to all three anchor IDs in collect_data.ESP32_NODES
        for nid in (1, 2, 3):
            p = csi_processing.parse_csi_line(
                f'CSI_DATA,{nid},1000,-48,-95,6,12,0,"[3,4,3,4,3,4,3,4,3,4,3,4]"'
            )
            self.assertIsNotNone(p)
            self.assertIn(p.node_id, collect_data.ESP32_NODES)

    def test_node_prefix_and_malformed_lines(self):
        line = "NODE=ESP32-2;CSI,12,3,4,3,4,3,4,3,4,3,4,3,4"
        pkt = csi_processing.parse_csi_line(line, timestamp=10.0)
        self.assertIsNotNone(pkt)
        self.assertEqual(pkt.node_id, "ESP32-2")

        self.assertIsNone(csi_processing.parse_csi_line(""))
        self.assertIsNone(csi_processing.parse_csi_line("LOG: Wi-Fi connected"))
        self.assertIsNone(csi_processing.parse_csi_line("CSI,10,1,2,bad_int,4,5,6"))
        self.assertIsNone(csi_processing.parse_csi_line("CSI,4,0,0,0,0"))
        self.assertIsNone(csi_processing.parse_csi_line("CSI_DATA,1,aa:bb,-40"))

    def test_visualizer_import_has_no_serial_side_effect_and_process_csi_works(self):
        amp = csi_visualizer.process_csi([12, 3, 4, 3, 4, 3, 4, 3, 4, 3, 4, 3, 4])
        self.assertAlmostEqual(amp, 5.0, places=5)


class TestCSISignalProcessor(unittest.TestCase):
    def _make_pkt(self, amp_i, amp_q, ts):
        vals = ",".join([f"{amp_i},{amp_q}"] * 8)
        return csi_processing.parse_csi_line(f"CSI,16,{vals}", timestamp=ts)

    def test_calibration_waits_for_first_packet_and_classifies_four_states(self):
        proc = csi_processing.CSISignalProcessor(
            calibration_seconds=5.0,
            min_calibration_samples=10,
            window_size=10,
            min_presence_threshold=3.0,
            min_movement_threshold=1.5,
            adaptive_thresholds=False,
        )

        # Delayed start at t=1000 must still calibrate (not skip calibration!)
        for i in range(15):
            st = proc.update(self._make_pkt(6, 8, 1000.0 + i * 0.5))
            if i < 10:
                self.assertEqual(st.status, "CALIBRATING")

        self.assertIsNotNone(proc.baseline)
        self.assertAlmostEqual(proc.baseline, 10.0, places=5)

        # Empty room (amp = 10)
        for i in range(10):
            st = proc.update(self._make_pkt(6, 8, 1020.0 + i * 0.2))
        self.assertEqual(st.status, "AREA EMPTY")

        # Single massive outlier spike must be rejected without flipping to MOVING
        st_outlier = proc.update(self._make_pkt(300, 400, 1025.0))
        self.assertTrue(st_outlier.is_outlier)
        self.assertEqual(proc.outliers_rejected, 1)
        self.assertEqual(st_outlier.status, "AREA EMPTY")

        # Stationary presence (shifted steady baseline to 20, low temporal std)
        for i in range(12):
            st = proc.update(self._make_pkt(12, 16, 1030.0 + i * 0.2))
        self.assertEqual(st.status, "STATIONARY PRESENCE")

        # Person moving (oscillating amplitude -> high temporal std)
        for i in range(10):
            val = (6, 8) if i % 2 == 0 else (18, 24)
            st = proc.update(self._make_pkt(val[0], val[1], 1040.0 + i * 0.2))
        self.assertEqual(st.status, "PERSON MOVING")


class TestCollectDataServer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with collect_data.lock:
            collect_data.system_data["demo"] = False
            for node in collect_data.ESP32_NODES:
                collect_data.observations[node].clear()
            collect_data.node_telemetry.clear()
            collect_data._init_nodes()
            collect_data.system_data["people"] = []

        cls.server = collect_data.create_server("127.0.0.1", 0)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def _request(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=3)
        hdrs = headers or {}
        if body is not None and "Content-Type" not in hdrs:
            hdrs["Content-Type"] = "application/json"
        conn.request(method, path, body=body, headers=hdrs)
        resp = conn.getresponse()
        raw = resp.read().decode("utf-8")
        conn.close()
        return resp.status, resp.getheader("Access-Control-Allow-Origin"), raw

    def test_status_and_validation_and_multinode_centroid(self):
        # Reject invalid payload & NaN & oversized Content-Length
        status, cors, raw = self._request("POST", "/api/csi", body='{"node":"BAD"}')
        self.assertEqual(status, 400)
        self.assertIsNone(cors)  # No wildcard CORS by default

        status, _, _ = self._request("POST", "/api/csi", body='[1,2,3]')
        self.assertEqual(status, 400)

        status, _, _ = self._request(
            "POST",
            "/api/csi",
            body="x",
            headers={"Content-Length": str(collect_data.MAX_BODY_BYTES + 1)},
        )
        self.assertEqual(status, 413)

        # Post from two nodes without explicit x/y -> coarse proximity heuristic + seq tracking
        st1, _, _ = self._request(
            "POST",
            "/api/csi",
            body=json.dumps({"node": "ESP32-1", "signal": -40, "activity": 30, "seq": 1}),
        )
        st2, _, _ = self._request(
            "POST",
            "/api/csi",
            body=json.dumps({"node": "ESP32-2", "signal": -55, "activity": 25, "seq": 5}),
        )
        self.assertEqual(st1, 200)
        self.assertEqual(st2, 200)

        status, _, raw = self._request("GET", "/api/status")
        self.assertEqual(status, 200)
        payload = json.loads(raw)
        self.assertFalse(payload["demo"])
        self.assertTrue(payload["nodes"]["ESP32-1"]["connected"])
        self.assertEqual(len(payload["people"]), 1)
        self.assertEqual(payload["people"][0]["source"], "proximity_heuristic")


if __name__ == "__main__":
    unittest.main()
