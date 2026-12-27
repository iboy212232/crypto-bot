"""Run on the Docker host with python3 -m gui.candle_control."""
import json
import os
import socketserver
import subprocess
from pathlib import Path

from gui.micro_ai import progress


SOURCE = Path("/mnt/storage/cryptobot-gecko/data/candle-source")
MODES = ("auto", "gmgn", "hybrid", "gecko")


def execute(action):
    if action in MODES:
        tmp = SOURCE.with_suffix(".tmp")
        tmp.write_text(action)
        tmp.replace(SOURCE)
        return {"ok": True, "source": action}
    if action not in ("start", "stop", "status"):
        return {"ok": False, "msg": "Unknown action"}
    if action != "status":
        subprocess.run(["docker", action, "cryptobot-gecko"], check=True, timeout=20)
    state = subprocess.check_output(
        ["docker", "inspect", "-f", "{{.State.Status}}", "cryptobot-gecko"],
        text=True, timeout=4,
    ).strip()
    if action == "status":
        result = progress()
        result["collector"] = state
        result["source"] = SOURCE.read_text().strip() if SOURCE.exists() else "auto"
        return result
    if (action == "start" and state != "running") or (action == "stop" and state != "exited"):
        return {"ok": False, "msg": "The change of the fetcher state was not confirmed"}
    return {"ok": True, "collector": state}


class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        self.connection.settimeout(3)
        try:
            result = execute(self.rfile.readline(16).decode("ascii").strip())
        except (ValueError, OSError, subprocess.SubprocessError):
            result = {"ok": False, "msg": "Check the cryptobot-gecko service"}
        self.wfile.write(json.dumps(result).encode() + b"\n")


if __name__ == "__main__":
    os.umask(0o077)
    path = Path("/DATA/AppData/cryptobot/data/micro/control.sock")
    if path.is_socket():
        path.unlink()
    with socketserver.UnixStreamServer(str(path), Handler) as server:
        subprocess.run(["setfacl", "-m", "u:10001:rw", str(path)], check=True)
        server.serve_forever()
