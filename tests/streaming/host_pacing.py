"""Stress a built emulator host with control requests during live frames.

Usage: python tests/streaming/host_pacing.py HOST TEST_CORE [--check]
The bundled synthetic core runs at 60.0988 Hz. Only temporary data is used.
"""

import argparse
import json
import os
import subprocess
import tempfile
import time
from pathlib import Path


def measure(host: Path, core: Path, check: bool) -> None:
    with tempfile.TemporaryDirectory() as temp:
        rom = Path(temp) / "pattern.bin"
        rom.write_bytes(b"pattern")
        cmd = [str(host.resolve()), "--core", str(core.resolve()), "--rom", str(rom),
               "--save-dir", temp, "--system-dir", temp, "--scale-height", "240"]
        env = {**os.environ, "SOULSYNC_TEST_CORE_MODE": "latency"}
        with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, cwd=temp, env=env, text=True) as proc:
            def rpc(cmd):
                proc.stdin.write(json.dumps({"cmd": cmd}) + "\n")
                proc.stdin.flush()
                return json.loads(proc.stdout.readline())

            try:
                ready = json.loads(proc.stdout.readline())
                if not ready.get("ready"):
                    raise RuntimeError(ready)
                rpc("go")
                time.sleep(0.4)
                for active in (False, True):
                    first = rpc("stats")["frames_emulated"]
                    start = time.monotonic()
                    requests = 0
                    while time.monotonic() - start < 2:
                        if active:
                            if not rpc("core_options").get("ok"):
                                raise RuntimeError("core options failed")
                            requests += 1
                        time.sleep(0.005)
                    frames = rpc("stats")["frames_emulated"] - first
                    elapsed = time.monotonic() - start
                    print(f"{host.name} requests={requests} frames={frames} elapsed={elapsed:.3f} fps={frames / elapsed:.2f}")
                    if check and not (0 < frames <= 60.0988 * elapsed + 4):
                        raise RuntimeError("control work stalled or accelerated the game clock")
                rpc("pause")
                paused = rpc("stats")["frames_emulated"]
                time.sleep(0.1)
                if rpc("stats")["frames_emulated"] != paused:
                    raise RuntimeError("game advanced while paused")
                rpc("resume")
                time.sleep(0.3)
                if rpc("stats")["frames_emulated"] <= paused:
                    raise RuntimeError("resume failed")
                rpc("stop")
                if proc.wait(timeout=10) != 0:
                    raise RuntimeError("host did not shut down cleanly")
            finally:
                if proc.poll() is None:
                    proc.kill()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("host", type=Path)
    parser.add_argument("core", type=Path)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    measure(args.host, args.core, args.check)
