#!/usr/bin/env python3
"""Host-side unit tests for MMR Picker schema, JSON roundtrip, and live TCP bridge.

Run:
    python3 -m unittest /mnt/o/code/Miku_Miku_Rig/test_picker_schema.py
"""
from __future__ import annotations

import importlib.util
import json
import socket
import sys
import threading
import types
import unittest
from pathlib import Path

PICKER_DIR = Path(__file__).resolve().parent / "MikuMikuRig" / "picker"


def _load_submodule(name: str):
    pkg_name = "MikuMikuRig"
    sub_pkg = "MikuMikuRig.picker"
    if pkg_name not in sys.modules:
        m = types.ModuleType(pkg_name)
        m.__path__ = [str(PICKER_DIR.parent)]
        sys.modules[pkg_name] = m
    if sub_pkg not in sys.modules:
        p = types.ModuleType(sub_pkg)
        p.__path__ = [str(PICKER_DIR)]
        sys.modules[sub_pkg] = p
    full = f"{sub_pkg}.{name}"
    spec = importlib.util.spec_from_file_location(full, PICKER_DIR / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[full] = mod
    spec.loader.exec_module(mod)
    return mod


schema = _load_submodule("schema")
roundtrip = _load_submodule("roundtrip")
live_bridge = _load_submodule("live_bridge")


class TestPickerSchema(unittest.TestCase):
    def test_nodes_unique_and_valid(self):
        ids = [n["id"] for n in schema.PICKER_NODES]
        self.assertEqual(len(ids), len(set(ids)), "Duplicate picker node IDs")
        self.assertEqual(set(ids), set(schema.NODE_BY_ID.keys()))

        tags = [n["tag"] for n in schema.PICKER_NODES]
        self.assertEqual(len(tags), len(set(tags)), "Duplicate Set-of-Mark tags")

        for n in schema.PICKER_NODES:
            u, v = n["uv"]
            self.assertTrue(0.0 <= u <= 1.0 and 0.0 <= v <= 1.0, f"{n['id']} UV out of range: {n['uv']}")
            self.assertTrue(len(n["bones"]) >= 1)
            if n["limb"] is not None:
                self.assertIn(n["limb"], schema.LIMB_SPECS)
            mid = n["mirror_id"]
            if mid is not None:
                self.assertIn(mid, schema.NODE_BY_ID)
                self.assertEqual(schema.NODE_BY_ID[mid]["mirror_id"], n["id"])

    def test_limb_badges_and_landmarks(self):
        self.assertEqual(set(schema.LIMB_BADGE_UV.keys()), set(schema.LIMB_SPECS.keys()))
        for lid, (u, v) in schema.LIMB_BADGE_UV.items():
            self.assertTrue(0.0 <= u <= 1.0 and 0.0 <= v <= 1.0, f"Badge {lid} out of range")
        self.assertIn("head", schema.LANDMARK_BONES)
        self.assertIn("hand_L", schema.LANDMARK_BONES)
        self.assertIn("foot_R", schema.LANDMARK_BONES)


class TestRoundtripParser(unittest.TestCase):
    def test_parse_raw_and_fenced_json(self):
        raw = '{"modes": {"arm_L": "IK"}, "controls": {"head": {"rot_char_deg": [10, 0, -15]}}}'
        parsed = roundtrip.parse_reply(raw)
        self.assertEqual(parsed["modes"]["arm_L"], "IK")

        fenced = f"```json\n{raw}\n```"
        self.assertEqual(roundtrip.parse_reply(fenced), parsed)

        anim_raw = (
            '{"action": "animate", "fps": 30, "interpolation": "BEZIER", '
            '"keyframes": [{"frame": 1, "controls": {"torso": {"loc_char_m": [0, 0, 0]}}}, '
            '{"frame": 20, "copy_frame": 1}]}'
        )
        anim_parsed = roundtrip.parse_reply(anim_raw)
        self.assertEqual(anim_parsed["action"], "animate")
        self.assertEqual(len(anim_parsed["keyframes"]), 2)

    def test_reject_duplicate_or_unknown_keys(self):
        with self.assertRaises(ValueError):
            roundtrip.parse_reply('{"controls": {}, "controls": {}}')
        with self.assertRaises(ValueError):
            roundtrip.parse_reply('{"controls": {}, "python": "import os"}')
        with self.assertRaises(ValueError):
            roundtrip.parse_reply('{"snap_modes": true}')


class TestLiveBridge(unittest.TestCase):
    def test_tcp_null_delimited_protocol(self):
        received = []

        def serve_once(srv: socket.socket):
            conn, _ = srv.accept()
            with conn:
                buf = bytearray()
                while True:
                    chunk = conn.recv(4096)
                    if not chunk:
                        break
                    idx = chunk.find(b"\0")
                    if idx != -1:
                        buf.extend(chunk[:idx])
                        break
                    buf.extend(chunk)
                req = json.loads(buf.decode("utf-8"))
                received.append(req)
                resp = {"status": "ok", "result": {"action": "inspect", "state": {"rig": "MockRig"}}}
                conn.sendall((json.dumps(resp) + "\0").encode("utf-8"))

        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        port = srv.getsockname()[1]
        t = threading.Thread(target=serve_once, args=(srv,), daemon=True)
        t.start()
        try:
            res = live_bridge.send_live_request(
                {"action": "animate", "keyframes": [{"frame": 1}]}, host="127.0.0.1", port=port, timeout=5.0
            )
            self.assertEqual(res["action"], "inspect")
            self.assertEqual(res["state"]["rig"], "MockRig")
            self.assertEqual(received[0]["type"], "execute")
            self.assertTrue(received[0]["strict_json"])
            self.assertIn("animate", received[0]["code"])
        finally:
            srv.close()

    def test_tcp_error_propagation(self):
        def serve_err(srv: socket.socket):
            conn, _ = srv.accept()
            with conn:
                while b"\0" not in conn.recv(4096):
                    pass
                conn.sendall((json.dumps({"status": "error", "message": "Rig not found"}) + "\0").encode("utf-8"))

        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        port = srv.getsockname()[1]
        t = threading.Thread(target=serve_err, args=(srv,), daemon=True)
        t.start()
        try:
            with self.assertRaises(live_bridge.LiveBridgeError) as ctx:
                live_bridge.send_live_request({"action": "inspect"}, host="127.0.0.1", port=port, timeout=5.0)
            self.assertIn("Rig not found", str(ctx.exception))
        finally:
            srv.close()


if __name__ == "__main__":
    unittest.main()
