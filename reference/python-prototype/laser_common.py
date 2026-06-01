"""Shared helpers for the Atomstack A40 Pro V2 laser CLIs.

Covers:
  - machine profile loading (machine.toml / env / flags)
  - a GRBL-over-TCP client (the A40 Pro V2 WiFi bridge speaks raw GRBL on :8080)
  - the character-counting streaming protocol
  - a tiny G-code parser that turns a program into drawable segments

Hardware notes (A40 Pro V2, firmware GRBL C10-0132-V1002):
  - Control endpoint is a *raw TCP socket*, default 192.168.1.110:8080.
  - The WiFi bridge accepts ONE client at a time. Always close the socket when
    done so the phone app / LightBurn can reconnect.
  - Do NOT send 0x18 (Ctrl-X soft reset) on connect: the bridge resets the
    socket. Use `$X` to clear alarms instead.
  - `?` returns a realtime status report like:
        <Idle|MPos:0.000,0.000,40.964|FS:0,0|Pn:Z|WCO:0.000,0.000,0.000>
  - Bed/travel: 400 x 392 mm (X x Y), Z 40 mm. Spindle max S1000 = 100% power.
"""

from __future__ import annotations

import os
import re
import socket
import sys
import time
from dataclasses import dataclass, field

try:  # py3.11+ stdlib; nixpkgs python is well past this
    import tomllib
except ModuleNotFoundError:  # pragma: no cover
    tomllib = None


# --------------------------------------------------------------------------- #
# Machine profile
# --------------------------------------------------------------------------- #

@dataclass
class Machine:
    ip: str = "192.168.1.110"
    port: int = 8080
    bed_x: float = 400.0          # mm, matches GRBL $130
    bed_y: float = 392.0          # mm, matches GRBL $131
    bed_z: float = 40.0           # mm, matches GRBL $132
    spindle_max: int = 1000       # GRBL $30 -> S value for 100% power
    travel_feed: float = 3000.0   # mm/min for rapid-ish jog/frame moves

    @property
    def center(self) -> tuple[float, float]:
        return (self.bed_x / 2.0, self.bed_y / 2.0)

    def clamp(self, x: float, y: float) -> tuple[float, float]:
        return (min(max(x, 0.0), self.bed_x), min(max(y, 0.0), self.bed_y))


def _find_machine_toml() -> str | None:
    # explicit override wins
    env = os.environ.get("LASER_MACHINE_TOML")
    if env and os.path.isfile(env):
        return env
    # alongside the installed scripts, then CWD
    here = os.path.dirname(os.path.abspath(__file__))
    for cand in (os.path.join(here, "machine.toml"),
                 os.path.join(here, "..", "machine.toml"),
                 "machine.toml"):
        if os.path.isfile(cand):
            return cand
    return None


def load_machine() -> Machine:
    """Load the default machine profile, overlaying machine.toml then env vars.

    Env overrides (handy on enceladus where the toml is in the nix store):
      LASER_IP, LASER_PORT, LASER_BED_X, LASER_BED_Y, LASER_BED_Z,
      LASER_SPINDLE_MAX, LASER_TRAVEL_FEED
    """
    m = Machine()
    path = _find_machine_toml()
    if path and tomllib is not None:
        with open(path, "rb") as fh:
            data = tomllib.load(fh).get("machine", {})
        for k in ("ip", "port", "bed_x", "bed_y", "bed_z",
                  "spindle_max", "travel_feed"):
            if k in data:
                setattr(m, k, data[k])

    def _env(name, cast, attr):
        v = os.environ.get(name)
        if v is not None:
            setattr(m, attr, cast(v))

    _env("LASER_IP", str, "ip")
    _env("LASER_PORT", int, "port")
    _env("LASER_BED_X", float, "bed_x")
    _env("LASER_BED_Y", float, "bed_y")
    _env("LASER_BED_Z", float, "bed_z")
    _env("LASER_SPINDLE_MAX", int, "spindle_max")
    _env("LASER_TRAVEL_FEED", float, "travel_feed")
    return m


def power_to_s(percent: float, machine: Machine) -> int:
    """Convert a 0..100 power percentage to a GRBL S value (0..spindle_max)."""
    percent = min(max(percent, 0.0), 100.0)
    return int(round(percent / 100.0 * machine.spindle_max))


# --------------------------------------------------------------------------- #
# GRBL TCP client
# --------------------------------------------------------------------------- #

STATUS_RE = re.compile(r"<([^>]*)>")


class GrblError(RuntimeError):
    pass


class GrblClient:
    """Line-oriented GRBL client over the bridge's raw TCP socket.

    Use as a context manager so the socket is always released (single client!):

        with GrblClient(machine) as g:
            g.send_line("$X")
            print(g.status())
    """

    def __init__(self, machine: Machine, timeout: float = 5.0):
        self.machine = machine
        self.timeout = timeout
        self.sock: socket.socket | None = None
        self._buf = b""

    # -- lifecycle -------------------------------------------------------- #
    def __enter__(self) -> "GrblClient":
        self.connect()
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def connect(self) -> None:
        self.sock = socket.create_connection(
            (self.machine.ip, self.machine.port), timeout=self.timeout)
        self.sock.settimeout(self.timeout)
        # drain any greeting; never send 0x18 here (bridge resets the socket)
        self._drain(0.3)

    def close(self) -> None:
        if self.sock is not None:
            try:
                self.sock.close()
            finally:
                self.sock = None

    # -- raw io ----------------------------------------------------------- #
    def _drain(self, seconds: float) -> str:
        """Read whatever is currently buffered for up to `seconds`."""
        assert self.sock is not None
        end = _monotonic() + seconds
        out = b""
        self.sock.settimeout(0.2)
        while _monotonic() < end:
            try:
                chunk = self.sock.recv(2048)
                if not chunk:
                    break
                out += chunk
            except socket.timeout:
                break
        self.sock.settimeout(self.timeout)
        return out.decode(errors="replace")

    def _readline(self) -> str:
        """Read a single newline-terminated line from the socket."""
        assert self.sock is not None
        while b"\n" not in self._buf:
            chunk = self.sock.recv(2048)
            if not chunk:
                break
            self._buf += chunk
        line, _, rest = self._buf.partition(b"\n")
        self._buf = rest
        return line.decode(errors="replace").strip("\r")

    def write_realtime(self, byte: bytes) -> None:
        """Send a realtime command byte (?, !, ~, 0x85...) with no newline."""
        assert self.sock is not None
        self.sock.sendall(byte)

    # -- command/response ------------------------------------------------- #
    def send_line(self, line: str, expect_ok: bool = True) -> list[str]:
        """Send one G-code/system line and read until `ok` or `error:`.

        Returns the intermediate lines (e.g. `[...]` info, `<...>` status).
        Raises GrblError on `error:` / `ALARM:` when expect_ok is True.
        """
        assert self.sock is not None
        payload = (line.strip() + "\n").encode()
        self.sock.sendall(payload)
        extra: list[str] = []
        while True:
            resp = self._readline()
            if resp == "":
                continue
            if resp == "ok":
                return extra
            if resp.startswith("error:") or resp.startswith("ALARM:"):
                if expect_ok:
                    raise GrblError(f"{resp} (while sending: {line!r})")
                extra.append(resp)
                return extra
            extra.append(resp)

    def status(self) -> dict:
        """Send `?` and parse the realtime `<...>` report into a dict."""
        assert self.sock is not None
        self.write_realtime(b"?")
        deadline = _monotonic() + 2.0
        raw = ""
        while _monotonic() < deadline:
            raw += self._drain(0.2)
            m = STATUS_RE.search(raw)
            if m:
                return _parse_status(m.group(1))
        return {"state": "Unknown", "raw": raw.strip()}


def _parse_status(body: str) -> dict:
    """Parse `Idle|MPos:0,0,40|FS:0,0|...` into a dict."""
    fields = body.split("|")
    out: dict = {"state": fields[0]}
    for f in fields[1:]:
        if ":" not in f:
            continue
        key, val = f.split(":", 1)
        if key in ("MPos", "WPos", "WCO"):
            try:
                out[key] = [float(x) for x in val.split(",")]
            except ValueError:
                out[key] = val
        else:
            out[key] = val
    return out


# --------------------------------------------------------------------------- #
# Character-counting streamer
# --------------------------------------------------------------------------- #

GRBL_RX_BUFFER = 127  # bytes; classic GRBL serial RX buffer size


def stream_program(client: GrblClient, lines, *, on_progress=None,
                   rx_buffer: int = GRBL_RX_BUFFER):
    """Stream G-code using the character-counting protocol.

    Keeps as many lines in flight as fit in GRBL's RX buffer, decrementing the
    running char count on every `ok`. Aborts (feed-hold + M5) on error/alarm.

    `lines` is an iterable of G-code strings (comments/blanks are skipped).
    `on_progress(sent, total)` is called as lines are acknowledged.
    """
    assert client.sock is not None
    prog = [strip_comment(l) for l in lines]
    prog = [l for l in prog if l]
    total = len(prog)
    char_counts: list[int] = []
    sent = 0
    acked = 0
    i = 0

    def _pump_acks(block: bool):
        nonlocal acked
        # read any pending ok/error lines
        client.sock.settimeout(0.05 if not block else client.timeout)
        try:
            while True:
                resp = client._readline()
                if resp == "":
                    if not block:
                        return
                    continue
                if resp == "ok":
                    char_counts.pop(0)
                    acked += 1
                    if on_progress:
                        on_progress(acked, total)
                    return
                if resp.startswith("error:") or resp.startswith("ALARM:"):
                    abort_motion(client)
                    raise GrblError(f"{resp} during stream at line {acked + 1}")
                # info/status line: ignore, keep reading
        except socket.timeout:
            return
        finally:
            client.sock.settimeout(client.timeout)

    while acked < total:
        # fill the buffer
        while i < total:
            line = prog[i]
            need = len(line) + 1
            if sum(char_counts) + need > rx_buffer:
                break
            client.sock.sendall((line + "\n").encode())
            char_counts.append(need)
            sent += 1
            i += 1
        # drain at least one ack to make room / detect errors
        _pump_acks(block=True)
        # opportunistically drain more without blocking
        while char_counts and acked < total:
            before = acked
            _pump_acks(block=False)
            if acked == before:
                break


def abort_motion(client: GrblClient) -> None:
    """Best-effort emergency stop: feed-hold then laser off."""
    try:
        client.write_realtime(b"!")     # feed hold
        time.sleep(0.1)
        client.send_line("M5", expect_ok=False)
    except Exception:  # noqa: BLE001 - this is the panic path
        pass


# --------------------------------------------------------------------------- #
# G-code parsing -> segments (for preview / bbox / time estimate)
# --------------------------------------------------------------------------- #

@dataclass
class Segment:
    x0: float
    y0: float
    x1: float
    y1: float
    rapid: bool          # True for G0 travel (laser off)
    power: float         # 0..1 fraction of spindle_max for this move


@dataclass
class ParsedProgram:
    segments: list[Segment] = field(default_factory=list)
    spindle_max: int = 1000

    @property
    def bbox(self) -> tuple[float, float, float, float]:
        xs, ys = [], []
        for s in self.segments:
            xs += [s.x0, s.x1]
            ys += [s.y0, s.y1]
        if not xs:
            return (0.0, 0.0, 0.0, 0.0)
        return (min(xs), min(ys), max(xs), max(ys))

    def estimate_seconds(self, default_feed: float = 1000.0) -> float:
        # caller threads feed via segment length / feed; we approximate using a
        # constant feed because per-move feed is captured at parse time below.
        total = 0.0
        for s in self.segments:
            dist = ((s.x1 - s.x0) ** 2 + (s.y1 - s.y0) ** 2) ** 0.5
            feed = s._feed if getattr(s, "_feed", 0) else default_feed  # type: ignore[attr-defined]
            if feed <= 0:
                feed = default_feed
            total += dist / feed * 60.0
        return total


WORD_RE = re.compile(r"([A-Za-z])\s*(-?\d*\.?\d+)")


def strip_comment(line: str) -> str:
    # GRBL comments: ; to EOL, and ( ... ) inline
    line = re.sub(r"\(.*?\)", "", line)
    line = line.split(";", 1)[0]
    return line.strip()


def parse_gcode(text: str, spindle_max: int = 1000) -> ParsedProgram:
    """Parse a (modal) G-code program into drawable, power-tagged segments."""
    prog = ParsedProgram(spindle_max=spindle_max)
    x = y = 0.0
    s_val = 0.0
    feed = 0.0
    laser_on = False         # M3/M4 vs M5
    motion = 0               # current modal motion: 0=G0, 1=G1
    for raw in text.splitlines():
        line = strip_comment(raw)
        if not line:
            continue
        words = WORD_RE.findall(line)
        nx, ny = x, y
        saw_move = False
        for letter, num in words:
            L = letter.upper()
            val = float(num)
            if L == "G":
                g = int(val)
                if g in (0, 1):
                    motion = g
            elif L == "M":
                m = int(val)
                if m in (3, 4):
                    laser_on = True
                elif m == 5:
                    laser_on = False
            elif L == "X":
                nx = val
                saw_move = True
            elif L == "Y":
                ny = val
                saw_move = True
            elif L == "S":
                s_val = val
            elif L == "F":
                feed = val
        if saw_move and (nx != x or ny != y):
            rapid = (motion == 0)
            power = 0.0 if (rapid or not laser_on) else (s_val / spindle_max
                                                         if spindle_max else 0.0)
            seg = Segment(x, y, nx, ny, rapid, max(0.0, min(1.0, power)))
            seg._feed = feed  # type: ignore[attr-defined]
            prog.segments.append(seg)
            x, y = nx, ny
        elif saw_move:
            x, y = nx, ny
    return prog


# --------------------------------------------------------------------------- #
# misc
# --------------------------------------------------------------------------- #

def _monotonic() -> float:
    # time.monotonic is allowed; only Date.now/random are restricted in the
    # *workflow sandbox*, not in scripts we ship. Plain runtime code is fine.
    return time.monotonic()


def die(msg: str, code: int = 1):
    print(f"error: {msg}", file=sys.stderr)
    raise SystemExit(code)


def fmt_hms(seconds: float) -> str:
    seconds = int(round(seconds))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}h{m:02d}m{s:02d}s"
    if m:
        return f"{m}m{s:02d}s"
    return f"{s}s"
