"""Minimal reader for old binary Visio stencils (.vss, Visio 2003-2010 / v11 format).

Walks the VisioDocument pointer tree, decompresses streams and yields every embedded picture
(EMF, PNG, JPEG, BMP) with the stream it came from. Based on the public libvisio layout.
"""
import struct

import olefile


def decompress(data):
    """Visio's LZ77 variant: flag byte, 8 items; bit set = literal, else 12-bit offset + 4-bit length."""
    buf = bytearray(4096)
    out = bytearray()
    pos = 0
    i, n = 0, len(data)
    while i < n:
        flag = data[i]
        i += 1
        for bit in range(8):
            if i >= n:
                break
            if flag & (1 << bit):
                b = data[i]
                i += 1
                buf[pos & 4095] = b
                out.append(b)
                pos += 1
            else:
                if i + 1 >= n:
                    i = n
                    break
                a1, a2 = data[i], data[i + 1]
                i += 2
                offset = ((a2 & 0xF0) << 4) | a1
                length = (a2 & 0x0F) + 3
                ptr = offset - 4078 if offset > 4078 else offset + 18
                for j in range(length):
                    b = buf[(ptr + j) & 4095]
                    buf[(pos + j) & 4095] = b
                    out.append(b)
                pos += length
    return bytes(out)


class Pointer:
    __slots__ = ("type", "offset", "length", "format")

    def __init__(self, t, off, ln, fmt):
        self.type, self.offset, self.length, self.format = t, off, ln, fmt


def read_stream(doc, ptr):
    raw = doc[ptr.offset:ptr.offset + ptr.length]
    return decompress(raw) if ptr.format & 2 else raw


def child_pointers(data, compressed):
    shift = 4 if compressed else 0
    try:
        off = struct.unpack_from("<I", data, shift)[0]
        p = off + shift - 4
        list_size, count = struct.unpack_from("<II", data, p)
        p += 12
        if count > 10000:
            return []
        ptrs = []
        for _ in range(count):
            t, _addr, o, ln, fmt = struct.unpack_from("<IIIIH", data, p)
            p += 18
            ptrs.append(Pointer(t, o, ln, fmt))
        return ptrs
    except struct.error:
        return []


def walk(path):
    """Yield (pointer type path, decompressed bytes) for every stream in the document."""
    ole = olefile.OleFileIO(path)
    doc = ole.openstream("VisioDocument").read()
    version = doc[0x1A]
    t, _a, o, ln, fmt = struct.unpack_from("<IIIIH", doc, 0x24)
    seen = set()

    def rec(ptr, trail, depth):
        key = (ptr.offset, ptr.length)
        if key in seen or depth > 12 or ptr.offset + ptr.length > len(doc) or ptr.length == 0:
            return
        seen.add(key)
        data = read_stream(doc, ptr)
        yield trail + (ptr.type,), data
        if (ptr.format >> 4) in (4, 5, 0):
            for c in child_pointers(data, bool(ptr.format & 2)):
                if c.type:
                    yield from rec(c, trail + (ptr.type,), depth + 1)

    yield from rec(Pointer(t, o, ln, fmt), (), 0)
    ole.close()
    return version


SIGS = ((b"\x89PNG\r\n\x1a\n", "png"), (b"\xff\xd8\xff", "jpg"), (b" EMF", "emf"), (b"GIF8", "gif"))


def pictures_in(data, trail=()):
    """Yield (trail, kind, bytes) for each picture embedded in one decompressed stream."""
    import io
    from PIL import Image
    for sig, kind in SIGS:
        i = data.find(sig)
        while i != -1:
            if kind == "emf":
                start = i - 40
                if start >= 0 and struct.unpack_from("<I", data, start)[0] == 1:
                    size = struct.unpack_from("<I", data, start + 48)[0]
                    if 100 < size <= len(data) - start:
                        yield trail, kind, data[start:start + size]
            else:
                blob = data[i:]
                try:
                    Image.open(io.BytesIO(blob)).load()
                    yield trail, kind, blob
                except Exception:
                    pass
            i = data.find(sig, i + 4)


def pictures(path):
    """Yield (trail, kind, bytes) for each picture in a stencil."""
    for trail, data in walk(path):
        yield from pictures_in(data, trail)
