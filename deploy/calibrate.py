"""Touch calibration for the Pi screen. Shows crosses, reads the raw taps, and saves the fix for labwc.

Run on the Pi:  python3 ~/gigbot/deploy/calibrate.py
"""
import http.server
import os
import re
import select
import shutil
import statistics
import struct
import subprocess
import tempfile
import threading
import time
from pathlib import Path

WIDTH, HEIGHT, RAW = 480, 320, 4096
TARGETS = [(60, 50), (420, 50), (420, 270), (60, 270), (240, 160)]
MAX_ERROR = 15  # pixels
RC = Path.home() / ".config/labwc/rc.xml"
EVENT = struct.Struct("llHHi")
PAGE = """<!doctype html><meta charset=utf-8><body style="margin:0;background:#0b0620;color:#e8e6ff;overflow:hidden">
<div id=c style="position:absolute;width:40px;height:40px;margin:-20px;
background:linear-gradient(#39ff14,#39ff14) 50%/2px 100% no-repeat,linear-gradient(#39ff14,#39ff14) 50%/100% 2px no-repeat"></div>
<p id=t style="position:absolute;top:85px;width:480px;margin:0;text-align:center;font:20px monospace;white-space:pre-line"></p>
<script>setInterval(async()=>{const [x,y,text]=(await(await fetch('/state')).text()).split('|');
c.hidden=x<0;c.style.left=x+'px';c.style.top=y+'px';t.textContent=text},150)</script>"""
state = {"x": -1, "y": -1, "text": "", "seen": False}


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/state":
            state["seen"] = True
        body = f"{state['x']}|{state['y']}|{state['text']}" if self.path == "/state" else PAGE
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(body.encode())

    def log_message(self, *args):
        pass


def show(x, y, text):
    state.update(x=x, y=y, text=text)


def solve(rows, values):
    """Least squares for v = a*x + b*y + c, by Cramer's rule."""
    def det(m):
        return (m[0][0] * (m[1][1] * m[2][2] - m[1][2] * m[2][1]) - m[0][1] * (m[1][0] * m[2][2] - m[1][2] * m[2][0])
                + m[0][2] * (m[1][0] * m[2][1] - m[1][1] * m[2][0]))
    rows = [(x, y, 1) for x, y in rows]
    normal = [[sum(r[i] * r[j] for r in rows) for j in range(3)] for i in range(3)]
    right = [sum(r[i] * v for r, v in zip(rows, values)) for i in range(3)]
    whole = det(normal)
    if abs(whole) < 1e-6:
        raise ValueError("the taps are all in one line")
    return [det([[right[i] if j == k else normal[i][j] for j in range(3)] for i in range(3)]) / whole for k in range(3)]


def fit(taps):
    """Raw taps (0 to 1) to a screen matrix (0 to 1), and the worst pixel error over all the crosses."""
    a, b, c = solve(taps, [x / WIDTH for x, _ in TARGETS])
    d, e, f = solve(taps, [y / HEIGHT for _, y in TARGETS])
    if not 0.6 < abs(a * e - b * d) < 2:
        raise ValueError("no real panel is this stretched")
    error = max(max(abs((a * x + b * y + c) * WIDTH - tx), abs((d * x + e * y + f) * HEIGHT - ty))
                for (x, y), (tx, ty) in zip(taps, TARGETS))
    return [a, b, c, d, e, f], error


def for_output(matrix, transform):
    """labwc turns touches with the screen after this matrix, so undo that turn here."""
    if transform == "normal":
        return matrix
    if transform == "180":
        a, b, c, d, e, f = matrix
        return [-a, -b, 1 - c, -d, -e, 1 - f]
    raise SystemExit(f"Screen rotation {transform} is not supported.")


def find_device():
    for block in Path("/proc/bus/input/devices").read_text().split("\n\n"):
        if "Touchscreen" in block:
            return "/dev/input/" + re.search(r"event\d+", block)[0]
    raise SystemExit("No touchscreen found.")


def read_tap(fd):
    """The median of one press. A press shorter than 5 readings is noise."""
    while True:
        while select.select([fd], [], [], 0)[0]:
            os.read(fd, EVENT.size * 64)
        xs, ys, x, y, down = [], [], None, None, False
        while True:
            data = os.read(fd, EVENT.size * 64)
            for *_, kind, code, value in EVENT.iter_unpack(data):
                if (kind, code) == (3, 0):
                    x = value
                elif (kind, code) == (3, 1):
                    y = value
                elif (kind, code) == (1, 330):
                    down = bool(value)
                elif kind == 0 and down and x is not None and y is not None:
                    xs.append(x)
                    ys.append(y)
            if xs and not down:
                break
        if len(xs) >= 5:
            return statistics.median(xs) / RAW, statistics.median(ys) / RAW


def save(matrix):
    text = RC.read_text()
    new, count = re.subn(r"(<calibrationMatrix>)[^<]*(</calibrationMatrix>)",
                         lambda m: m[1] + " ".join(f"{v:.5f}" for v in matrix) + m[2], text)
    if count != 1:
        raise SystemExit(f"{RC} needs exactly one <calibrationMatrix>.")
    backup = RC.with_suffix(".xml.bak")
    if not backup.exists():
        shutil.copy(RC, backup)
    RC.write_text(new)
    subprocess.run(["pkill", "-HUP", "-x", "labwc"], check=True)


def main():
    os.environ.setdefault("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
    os.environ.setdefault("WAYLAND_DISPLAY", "wayland-0")
    transform = re.search(r"Transform: (\S+)", subprocess.check_output(["wlr-randr"], text=True))[1]
    for_output([1, 0, 0, 0, 1, 0], transform)
    fd = os.open(find_device(), os.O_RDONLY)
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    profile = tempfile.mkdtemp()
    browser = subprocess.Popen(
        [shutil.which("chromium") or "chromium-browser", "--kiosk", "--ozone-platform=wayland",
         "--force-device-scale-factor=1", "--no-first-run", "--password-store=basic", f"--user-data-dir={profile}",
         f"http://127.0.0.1:{server.server_port}/"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        while not state["seen"]:
            if browser.poll() is not None:
                raise SystemExit("The browser did not start.")
            time.sleep(0.2)
        note = ""
        while True:
            taps = []
            for i, (x, y) in enumerate(TARGETS):
                show(x, y, f"{note}HOLD THE CROSS FOR 1 SECOND\n{i + 1} OF {len(TARGETS)}")
                taps.append(read_tap(fd))
                show(-1, -1, "OK")
                time.sleep(0.7)
            try:
                matrix, error = fit(taps)
            except ValueError:
                error = float("inf")
            print("taps", taps, "error", error, flush=True)
            if error <= MAX_ERROR:
                break
            note = "THAT WAS OFF, TRY AGAIN\n"
        save(for_output(matrix, transform))
        print("saved", matrix, flush=True)
        show(-1, -1, "TOUCH IS FIXED")
        time.sleep(2)
    finally:
        browser.terminate()
        browser.wait()
        shutil.rmtree(profile, ignore_errors=True)


if __name__ == "__main__":
    main()
