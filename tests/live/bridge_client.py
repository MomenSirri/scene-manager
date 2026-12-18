"""Minimal client for the Scene Manager bridge running inside 3ds Max (live tests only).

Protocol (scene_manager/bridge/max_server.py): one JSON line {"token","cmd","args","id"} per request,
one JSON line back {"ok","result"|"error","id"}. Port and token come from ~/.scene_manager/bridge.json.
"""
import json
import os
import socket
import textwrap
import time

INFO = os.path.join(os.path.expanduser("~"), ".scene_manager", "bridge.json")


class BridgeError(RuntimeError):
    def __init__(self, cmd, error, tb=""):
        super().__init__("%s: %s" % (cmd, error))
        self.cmd, self.error, self.tb = cmd, error, tb


class Bridge:
    def __init__(self, timeout=600.0):
        with open(INFO, "r", encoding="utf-8") as f:
            info = json.load(f)
        self.port, self.token = int(info["port"]), info["token"]
        self.timeout = timeout
        self.sock = None
        self.buf = b""
        self._id = 0
        self.last_ms = 0.0

    def connect(self):
        self.sock = socket.create_connection(("127.0.0.1", self.port), timeout=self.timeout)
        self.buf = b""
        return self

    def close(self):
        if self.sock is not None:
            self.sock.close()
            self.sock = None

    def raw(self, cmd, args=None):
        """Send one request; return the decoded reply dict (ok/result/error)."""
        if self.sock is None:
            self.connect()
        self._id += 1
        line = json.dumps({"token": self.token, "cmd": cmd, "args": args or {}, "id": self._id}) + "\n"
        t0 = time.perf_counter()
        self.sock.sendall(line.encode("utf-8"))
        while b"\n" not in self.buf:
            chunk = self.sock.recv(1 << 20)
            if not chunk:
                raise ConnectionError("bridge closed the connection")
            self.buf += chunk
        reply, self.buf = self.buf.split(b"\n", 1)
        self.last_ms = (time.perf_counter() - t0) * 1000.0
        return json.loads(reply.decode("utf-8"))

    def call(self, cmd, **args):
        r = self.raw(cmd, args)
        if not r.get("ok"):
            raise BridgeError(cmd, r.get("error"), r.get("traceback", ""))
        return r.get("result")

    def py(self, code):
        """Run Python inside Max and return `result`."""
        return self.call("run_python", code=textwrap.dedent(code))["result"]

    def mxs(self, code):
        return self.call("run_maxscript", code=code)["result"]
