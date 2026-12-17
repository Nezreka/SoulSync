"""bounded, read-only identification of console media and add-ons."""

from pathlib import Path
import re
import struct


def _u32(data, off):
    return struct.unpack_from(">I", data, off)[0]


def _sfo(data):
    if data[:4] != b"\0PSF":
        return None
    keys, values, count = struct.unpack_from("<III", data, 8)
    for i in range(min(count, 512)):
        key, _, size, _, offset = struct.unpack_from("<HHIII", data, 20 + i * 16)
        if data[keys + key :].startswith(b"TITLE_ID\0"):
            title = data[values + offset : values + offset + min(size, 16)].rstrip(b"\0").upper()
            if re.fullmatch(rb"[A-Z]{4}\d{5}", title):
                return title.decode()
    return None


def _iso_sfo(f):
    # iso9660 primary volume, then PS3_GAME/PARAM.SFO
    f.seek(16 * 2048)
    pvd = f.read(2048)
    if pvd[:6] != b"\x01CD001":
        return None
    entry = pvd[156:]
    for wanted in (b"PS3_GAME", b"PARAM.SFO", None):
        sector = struct.unpack_from("<I", entry, 2)[0]
        size = struct.unpack_from("<I", entry, 10)[0]
        f.seek(sector * 2048)
        data = f.read(min(size, 2**20))
        if not wanted:
            return _sfo(data)
        pos = 0
        while pos < len(data):
            length = data[pos]
            if not length:
                pos = (pos // 2048 + 1) * 2048
                continue
            entry = data[pos : pos + length]
            if entry[33 : 33 + entry[32]].split(b";")[0].upper() == wanted:
                break
            pos += length
        else:
            return None


def base_title_id(path: Path, system: str):
    try:
        if system == "ps3":
            if path.suffix.lower() == ".iso":
                with path.open("rb") as f:
                    return _iso_sfo(f)
            if path.name.lower() == "ps3_disc.sfb":
                path = path.parent / "PS3_GAME" / "PARAM.SFO"
            elif path.name.lower() == "eboot.bin":
                path = path.parent.parent / "PARAM.SFO"
            with path.open("rb") as f:
                return _sfo(f.read(2**20))
        if system not in ("xbox", "xbox360"):
            return None
        with path.open("rb") as f:
            base = 0
            if path.suffix.lower() in (".iso", ".xiso"):
                # xdvdfs root directory, including common full-disc partitions
                for part in (0, 0xFD90000, 0x2080000, 0x18300000):
                    f.seek(part + 0x10000)
                    header = f.read(28)
                    if header.startswith(b"MICROSOFT*XBOX*MEDIA"):
                        break
                else:
                    return None
                root, size = struct.unpack_from("<II", header, 20)
                f.seek(part + root * 2048)
                directory = f.read(min(size, 2**20))
                target = b"default.xex" if system == "xbox360" else b"default.xbe"
                for hit in re.finditer(re.escape(target), directory, re.I):
                    off = hit.start() - 14
                    if off >= 0 and directory[off + 13] == len(target):
                        base = part + struct.unpack_from("<I", directory, off + 4)[0] * 2048
                        break
                else:
                    return None
            f.seek(base)
            data = f.read(65536)
            if system == "xbox360" and data[:4] == b"XEX2":
                for i in range(min(_u32(data, 20), 512)):
                    key, offset = struct.unpack_from(">II", data, 24 + i * 8)
                    if key == 0x40006:
                        return f"{_u32(data, offset + 12):08X}"
            if system == "xbox" and data[:4] == b"XBEH":
                addr = struct.unpack_from("<I", data, 0x118)[0] - struct.unpack_from("<I", data, 0x104)[0]
                if addr >= 0:
                    return f"{struct.unpack_from('<I', data, addr + 8)[0]:08X}"
    except (OSError, IndexError, struct.error):
        return None


def _pkg(f, size):
    header = f.read(192)
    if len(header) != 192 or header[:4] != b"\x7fPKG" or header[6:8] != b"\0\1":
        raise ValueError("invalid PS3 package header")
    offset, count, length = struct.unpack_from(">III", header, 8)
    total, payload, payload_size = struct.unpack_from(">QQQ", header, 24)
    if (
        total != size
        or not payload_size
        or payload + payload_size > size
        or offset < 192
        or offset + length > payload
        or length > 2**20
        or not 0 < count <= 256
    ):
        raise ValueError("invalid package bounds")
    content = header[48:96].split(b"\0")[0].decode("ascii").upper()
    match = re.fullmatch(r"[A-Z0-9]{6}-([A-Z]{4}\d{5})_[A-Z0-9]{2}-[A-Z0-9_]{16}", content)
    if not match:
        raise ValueError("invalid PS3 content ID")
    f.seek(offset)
    data = f.read(length)
    packets = {}
    pos = 0
    for _ in range(count):
        tag, n = struct.unpack_from(">II", data, pos)
        pos += 8
        if pos + n > len(data):
            raise ValueError("truncated package metadata")
        packets[tag] = data[pos : pos + n]
        pos += n
    if _u32(packets.get(2, b""), 0) != 4:
        return None
    kind = "update" if _u32(packets.get(3, b""), 0) & 0x10 else "dlc"
    revision = packets.get(8) or packets.get(5) or b"\0\0"
    version = revision[-2:].hex()
    if not re.fullmatch(r"\d{4}", version):
        raise ValueError("invalid package revision")
    return kind, match[1], content, version[:2] + "." + version[2:], content.rsplit("-", 1)[1]


def _stfs(f, size):
    data = f.read(0x511)
    if data[:4] not in (b"CON ", b"LIVE", b"PIRS"):
        return None
    if len(data) < 0x511 or not 0x511 <= _u32(data, 0x340) <= size:
        raise ValueError("invalid STFS header")
    kind = {0xB0000: "update", 2: "dlc"}.get(_u32(data, 0x344))
    if not kind:
        raise ValueError("not an update or DLC")
    title = _u32(data, 0x360)
    content = data[0x32C:0x340]
    if not title or not any(content):
        raise ValueError("missing STFS identity")
    name = data[0x411:0x511].decode("utf-16-be", "replace").split("\0")[0]
    return kind, f"{title:08X}", content.hex().upper(), str(_u32(data, 0x358)), name


def package(path, system):
    if system != "xbox360" and not (system == "ps3" and path.suffix.lower() == ".pkg"):
        return None
    try:
        size = path.stat().st_size
        with path.open("rb") as f:
            fields = (_pkg if system == "ps3" else _stfs)(f, size)
    except (struct.error, UnicodeError, IndexError) as exc:
        raise ValueError("malformed package") from exc
    if not fields:
        return None
    kind, title, content, version, name = fields
    license_path = None
    if system == "ps3":
        for folder in (path.parent, path.parent / "licenses", path.parent / "exdata", path.parent.parent / "licenses", path.parent.parent / "exdata"):
            rap = folder / (content + ".rap")
            if rap.is_file() and not rap.is_symlink() and rap.stat().st_size == 16:
                license_path = str(rap.resolve())
                break
    return dict(
        system_code=system,
        kind=kind,
        title_id=title,
        content_id=content,
        version=version,
        name=name or path.stem,
        size=size,
        path=str(path.resolve()),
        license_path=license_path,
    )
