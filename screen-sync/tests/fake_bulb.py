"""A tiny fake Tuya (protocol 3.3) RGB bulb for testing without hardware.

It speaks enough of the local Tuya protocol for tinytuya: status queries,
control commands and heartbeats. Every command it receives is recorded, so
tests can check exactly what the app sent.

Run it by hand to watch colours arrive:
    python tests/fake_bulb.py --port 6668
and point a config.json bulb at ip 127.0.0.1 with the id/key printed.
"""

from __future__ import annotations

import argparse
import colorsys
import json
import socket
import struct
import threading
import time

from tinytuya import AESCipher
from tinytuya.core import message_helper as mh

PREFIX = 0x000055AA
HEADER_33 = b"3.3" + b"\x00" * 12
CONTROL, STATUS, HEART_BEAT, DP_QUERY = 7, 8, 9, 10


class FakeBulb:
    def __init__(self, dev_id="fakebulb00000000001", key="0123456789abcdef", host="127.0.0.1", port=0, music=True,
                 delay=0.0, confirms=True):
        self.dev_id = dev_id
        self.music = music  # False: ignore music mode without an error, like bulbs that lack it
        self.delay = delay  # seconds it takes to carry out one command
        self.confirms = confirms  # False: never confirm a colour
        self.key = key.encode("latin1")
        self.dps = {
            "20": True, "21": "white", "22": 800, "23": 500,
            "24": "000003e803e8", "25": "000e0d0000000000000000c803e8", "26": 0,
        }
        self.commands: list[dict] = []
        self.lock = threading.Lock()
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind((host, port))
        self.sock.listen(4)
        self.port = self.sock.getsockname()[1]
        self.connections = 0
        self._conns: list[socket.socket] = []
        self.on_command = None
        self._closed = False

    # --------------------------------------------------------------- server
    def start(self) -> "FakeBulb":
        threading.Thread(target=self._accept, daemon=True).start()
        return self

    def close(self) -> None:
        self._closed = True
        try:
            self.sock.close()
        except OSError:
            pass

    def drop_connections(self) -> None:
        """Simulate the bulb closing idle connections (real bulbs do this)."""
        for conn in self._conns:
            try:
                conn.shutdown(socket.SHUT_RDWR)
                conn.close()
            except OSError:
                pass
        self._conns.clear()

    def _accept(self) -> None:
        while not self._closed:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            self.connections += 1
            self._conns.append(conn)
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _serve(self, conn: socket.socket) -> None:
        buf = b""
        seq = 1
        with conn:
            while not self._closed:
                try:
                    chunk = conn.recv(4096)
                except OSError:
                    return
                if not chunk:
                    return
                buf += chunk
                while len(buf) >= 16:
                    prefix, _, _, length = struct.unpack(">4I", buf[:16])
                    if prefix != PREFIX:
                        buf = buf[1:]
                        continue
                    if len(buf) < 16 + length:
                        break
                    raw, buf = buf[:16 + length], buf[16 + length:]
                    msg = mh.unpack_message(raw, no_retcode=True)
                    for reply in self._handle(msg):
                        try:
                            conn.sendall(self._pack(seq, *reply))
                        except OSError:
                            return  # the app has hung up
                        seq += 1

    # ------------------------------------------------------------- protocol
    def _cipher(self) -> AESCipher:
        return AESCipher(self.key)

    def _pack(self, seq: int, cmd: int, body: dict | None, header: bool) -> bytes:
        payload = b""
        if body is not None:
            payload = self._cipher().encrypt(json.dumps(body).encode(), False)
            if header:
                payload = HEADER_33 + payload
        payload = struct.pack(">I", 0) + payload  # retcode 0
        return mh.pack_message(mh.TuyaMessage(seq, cmd, 0, payload, 0, True, PREFIX, False))

    def _decrypt(self, payload: bytes) -> dict:
        if payload.startswith(b"3.3"):
            payload = payload[len(HEADER_33):]
        text = self._cipher().decrypt(payload, False, decode_text=True)
        return json.loads(text)

    def _handle(self, msg):
        if msg.cmd == DP_QUERY:
            with self.lock:
                return [(DP_QUERY, {"devId": self.dev_id, "dps": dict(self.dps)}, False)]
        if msg.cmd == HEART_BEAT:
            return [(HEART_BEAT, None, False)]
        if msg.cmd == CONTROL:
            time.sleep(self.delay)
            req = self._decrypt(msg.payload)
            dps = req.get("dps", {})
            colour_only = not dps.keys() - {"24", "28"}
            if not self.music:
                dps = {dp: v for dp, v in dps.items() if dp != "28" and v != "music"}
            with self.lock:
                self.dps.update(dps)
                self.commands.append({"t": time.monotonic(), "dps": dict(dps)})
            if self.on_command:
                self.on_command(dps)
            if colour_only and not self.confirms:
                return []
            return [(CONTROL, None, False), (STATUS, {"devId": self.dev_id, "dps": dps, "t": int(time.time())}, True)]
        return [(msg.cmd, None, False)]

    # --------------------------------------------------------------- helpers
    def music_colours(self) -> list[tuple[int, float, float, float]]:
        """Decoded DP 28 commands: (transition, hue 0-360, sat 0-1, value 0-1)."""
        out = []
        with self.lock:
            for c in self.commands:
                v = c["dps"].get("28")
                if isinstance(v, str) and len(v) >= 13:
                    out.append((int(v[0], 16), int(v[1:5], 16), int(v[5:9], 16) / 1000, int(v[9:13], 16) / 1000))
        return out


def _describe(dps: dict) -> str:
    parts = []
    for dp, val in dps.items():
        hexval = None
        if dp == "28" and isinstance(val, str):
            hexval = val[1:13]
        elif dp == "24" and isinstance(val, str):
            hexval = val[:12]
        if hexval:
            h, s, v = int(hexval[0:4], 16), int(hexval[4:8], 16) / 1000, int(hexval[8:12], 16) / 1000
            r, g, b = (int(c * 255) for c in colorsys.hsv_to_rgb(h / 360, s, v))
            parts.append(f"\x1b[48;2;{r};{g};{b}m      \x1b[0m dp{dp} rgb({r},{g},{b})")
        else:
            parts.append(f"dp{dp}={val!r}")
    return "  ".join(parts)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=6668)
    args = ap.parse_args()
    bulb = FakeBulb(host=args.host, port=args.port)
    bulb.on_command = lambda dps: print(_describe(dps), flush=True)
    bulb.start()
    print(f"Fake bulb on {args.host}:{bulb.port}  id={bulb.dev_id}  key={bulb.key.decode()}  version=3.3", flush=True)
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        bulb.close()


if __name__ == "__main__":
    main()
