"""show what SoulSync plays on your Discord profile.

Discord only listens to programs on its own computer, so this runs there:

    python soulsync_discord.py

it needs nothing but python 3.8 or newer. it asks your SoulSync what you're
playing every few seconds and hands it to Discord; stop it with ctrl+c and
your status goes. SoulSync fills in the three lines below when you download
this from its player settings. LINK is a secret: whoever has it can see what
you're playing. on the computer SoulSync itself runs on none of this is
needed, it uses this same file (core/playback/discord_status.py).
"""

import json
import os
import struct
import sys
import time
import urllib.error
import urllib.request

SERVER = ""
LINK = ""
APP_ID = ""

ASK_EVERY = 5
# discord takes five updates in twenty seconds
GAP = 4.5
RETRY = 15
# said again now and then: a Discord started again in the middle of a song
AGAIN = 60
# a jump in the song, not the odd second a beat is late
JUMP = 3
LONGEST = 128
FRAME_MAX = 1024 * 1024

HANDSHAKE, FRAME, CLOSE, PING, PONG = range(5)


class NoDiscord(Exception):
    """Discord isn't running here, or went away"""


class Refused(Exception):
    """Discord answered, and doesn't want this"""


def places():
    """where Discord may be listening on this computer"""
    if os.name == "nt":
        return [r"\\.\pipe\discord-ipc-%d" % i for i in range(10)]
    roots = []
    for name in ("XDG_RUNTIME_DIR", "TMPDIR", "TMP", "TEMP"):
        if os.environ.get(name):
            roots.append(os.environ[name])
    roots.append("/tmp")
    out = []
    for root in dict.fromkeys(roots):
        # flatpak and snap keep theirs one folder down
        for sub in ("", "app/com.discordapp.Discord", "snap.discord"):
            out += [os.path.join(root, sub, "discord-ipc-%d" % i) for i in range(10)]
    return out


def found():
    """is a Discord listening here?"""
    if os.name == "nt":
        try:
            return any(n.startswith("discord-ipc-") for n in os.listdir("\\\\.\\pipe\\"))
        except OSError:
            return False
    return any(os.path.exists(p) for p in places())


class _Pipe:
    """a windows named pipe, read and written like a file"""

    def __init__(self, path):
        self.f = open(path, "r+b", buffering=0)  # noqa: SIM115 - closed by close()

    def read(self, n):
        return self.f.read(n) or b""

    def write(self, data):
        self.f.write(data)

    def close(self):
        self.f.close()


class _Socket:
    def __init__(self, path):
        import socket
        self.s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.s.settimeout(5)
        try:
            self.s.connect(path)
        except OSError:
            self.s.close()
            raise

    def read(self, n):
        return self.s.recv(n)

    def write(self, data):
        self.s.sendall(data)

    def close(self):
        self.s.close()


class Discord:
    """one connection to the Discord on this computer"""

    def __init__(self, app_id, opener=None, where=places):
        self.app_id = str(app_id)
        self.open = opener or (_Pipe if os.name == "nt" else _Socket)
        self.where = where
        self.line = None
        self.count = 0

    def _send(self, op, data):
        body = json.dumps(data).encode("utf-8")
        self.line.write(struct.pack("<II", op, len(body)) + body)

    def _exactly(self, n):
        out = b""
        while len(out) < n:
            part = self.line.read(n - len(out))
            if not part:
                raise NoDiscord("Discord closed the connection")
            out += part
        return out

    def _answer(self):
        """the next thing Discord says that isn't a ping"""
        while True:
            op, size = struct.unpack("<II", self._exactly(8))
            if size > FRAME_MAX:
                raise NoDiscord("Discord sent something odd")
            raw = self._exactly(size)
            if op == PING:
                self.line.write(struct.pack("<II", PONG, len(raw)) + raw)
                continue
            try:
                data = json.loads(raw.decode("utf-8")) if raw else {}
            except ValueError:
                raise NoDiscord("Discord sent something odd") from None
            if op == CLOSE or data.get("evt") == "ERROR":
                why = data.get("message") or (data.get("data") or {}).get("message")
                raise Refused(str(why or "Discord said no"))
            return data

    def connect(self):
        if self.line:
            return
        for path in self.where():
            try:
                self.line = self.open(path)
            except OSError:
                continue
            try:
                self._send(HANDSHAKE, {"v": 1, "client_id": self.app_id})
                self._answer()
                return
            except (OSError, NoDiscord):
                self.close()
            except Refused:
                self.close()
                raise
        raise NoDiscord("Discord isn't running on this computer")

    def show(self, activity):
        """put this on the profile, None takes it off"""
        self.connect()
        self.count += 1
        try:
            self._send(FRAME, {"cmd": "SET_ACTIVITY", "nonce": "%d-%d" % (os.getpid(), self.count),
                               "args": {"pid": os.getpid(), "activity": activity}})
            self._answer()
        except OSError:
            self.close()
            raise NoDiscord("Discord went away") from None
        except NoDiscord:
            self.close()
            raise

    def close(self):
        line, self.line = self.line, None
        if line:
            try:
                line.close()
            except OSError:
                pass


def _words(text):
    """Discord takes 2 to 128 letters: there are songs called U and 7"""
    text = " ".join(str(text or "").split())
    if len(text) == 1:
        text = '"%s"' % text
    return text if len(text) <= LONGEST else text[:LONGEST - 1].rstrip() + "…"


def activity(song, now):
    """what the profile says: Listening to, the song, who by, the album's
    cover and how far in it is"""
    out = {"type": 2, "status_display_type": 2, "details": _words(song.get("title")), "instance": False}
    if song.get("artist"):
        out["state"] = _words(song["artist"])
    start = now - float(song.get("position") or 0)
    out["timestamps"] = {"start": int(start)}
    if song.get("duration"):
        out["timestamps"]["end"] = int(start + float(song["duration"]))
    if song.get("cover"):
        out["assets"] = {"large_image": song["cover"]}
        if song.get("album"):
            out["assets"]["large_text"] = _words(song["album"])
    return out


class Status:
    """keeps the profile in step with the song, no more often than Discord
    takes it. a Discord that isn't running, or was started again, is tried
    every quarter of a minute."""

    def __init__(self, discord):
        self.discord = discord
        self.shown = None   # (which song, when it started) on the profile now
        self.sent = 0.0
        self.again = 0.0
        self.problem = ""

    def _same(self, which, start):
        if which is None or self.shown is None:
            return which is None and self.shown is None
        return which == self.shown[0] and abs(start - self.shown[1]) < JUMP

    def tick(self, song, now):
        which = start = None
        if song and song.get("title"):
            which = tuple(song.get(k) for k in ("title", "artist", "album", "cover", "duration"))
            start = now - float(song.get("position") or 0)
        if now - self.sent < GAP or now < self.again:
            return
        if self._same(which, start) and (which is None or now - self.sent < AGAIN):
            return
        try:
            self.discord.show(activity(song, now) if which else None)
        except (NoDiscord, Refused) as e:
            # it forgot the status when it went
            self.shown = None
            self.discord.close()
            self.again = now + RETRY
            self.problem = str(e)
            return
        self.problem = ""
        self.sent = now
        self.shown = (which, start) if which else None

    def clear(self):
        """take the status off, now"""
        if self.shown is not None:
            try:
                self.discord.show(None)
            except (NoDiscord, Refused):
                pass
        self.shown = None
        self.discord.close()


class LinkGone(Exception):
    """SoulSync doesn't know this link anymore"""


def ask(url):
    req = urllib.request.Request(url, headers={"User-Agent": "SoulSync-Discord", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as res:
            return json.loads(res.read(65536).decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise LinkGone() from None
        raise


def main():
    if not (SERVER and LINK and APP_ID):
        print("Download this from SoulSync: the player's Settings, Playback, Discord status.")
        return 2
    url = SERVER.rstrip("/") + LINK
    status = Status(Discord(APP_ID))
    said = None
    lost = 0
    print("SoulSync on Discord. Leave this open, ctrl+c stops it.")
    try:
        while True:
            line = None
            try:
                song = ask(url).get("song")
                lost = 0
            except LinkGone:
                print("This link was turned off or replaced. Download the file again from SoulSync.")
                return 1
            except (OSError, ValueError) as e:
                lost += 1
                song = None
                line = "Can't reach SoulSync: %s" % e
            # one missed answer isn't the end of a song
            if not lost or lost > 2:
                status.tick(song, time.time())
            line = line or status.problem or (
                "Playing: %s by %s" % (song.get("title"), song.get("artist")) if song else "Nothing playing")
            if line != said:
                print(line)
                said = line
            time.sleep(ASK_EVERY)
    except KeyboardInterrupt:
        return 0
    finally:
        status.clear()


if __name__ == "__main__":
    sys.exit(main())
