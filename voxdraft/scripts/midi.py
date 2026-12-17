"""MIDI 읽기/쓰기. 틱은 한 박 480으로 맞춘다."""
import struct

TPQ = 480


class MidiError(ValueError):
    pass


def read(path):
    with open(path, "rb") as f:
        b = f.read(8_000_000)
    if b[:4] != b"MThd" or len(b) < 14:
        raise MidiError("MIDI 파일이 아닙니다")
    _, _, div = struct.unpack(">HHH", b[8:14])
    if div & 0x8000 or not div:
        raise MidiError("지원하지 않는 MIDI 시간 형식입니다")
    sc = lambda t: int(round(t * TPQ / div))
    p, bpm, per, out = 8 + int.from_bytes(b[4:8], "big"), None, 4, []
    try:
        while p + 8 <= len(b):
            tag, n = b[p:p + 4], int.from_bytes(b[p + 4:p + 8], "big")
            p += 8
            end = min(p + n, len(b))
            if tag != b"MTrk":
                p = end
                continue
            t, st, on, notes, ly, name = 0, 0, {}, [], {}, ""

            def vlq():
                nonlocal p
                v = 0
                while True:
                    c = b[p]
                    p += 1
                    v = v << 7 | c & 127
                    if c < 128:
                        return v
            while p < end:
                t += vlq()
                c = b[p]
                if c == 0xFF:
                    k = b[p + 1]
                    p += 2
                    m = vlq()
                    x = b[p:p + m]
                    p += m
                    if k == 0x51 and m == 3 and bpm is None:
                        bpm = 6e7 / max(1, int.from_bytes(x, "big"))
                    elif k == 0x58 and m >= 2:
                        per = x[0] or 4
                    elif k in (1, 3, 5):
                        for enc in ("utf-8", "cp949", "latin-1"):
                            try:
                                s = x.decode(enc)
                                break
                            except UnicodeDecodeError:
                                pass
                        if k == 3:
                            name = s
                        elif s.strip() and (k == 5 or t not in ly):
                            ly[t] = s.strip()
                elif c in (0xF0, 0xF7):
                    p += 1
                    m = vlq()
                    p += m
                else:
                    if c & 128:
                        st = c
                        p += 1
                    h = st >> 4
                    if h < 8:
                        raise MidiError("MIDI 내용이 깨져 있습니다")
                    d1 = b[p]
                    d2 = b[p + 1] if h not in (12, 13) else 0
                    p += 1 if h in (12, 13) else 2
                    if h == 9 and d2:
                        on.setdefault(d1, []).append(t)
                    elif h in (8, 9) and on.get(d1):
                        s = on[d1].pop(0)
                        if t > s:
                            notes.append([s, t, d1])
            p = end
            if notes:
                notes.sort()
                out.append(dict(name=name, notes=[[sc(s), sc(e), k, ly.get(s)] for s, e, k in notes]))
    except IndexError:
        raise MidiError("MIDI 내용이 중간에 끊겨 있습니다")
    return dict(bpm=round(bpm or 120, 2), per=per, tracks=out)


def _v(n):
    o = [n & 127]
    while n > 127:
        n >>= 7
        o.append(n & 127 | 128)
    return bytes(o[::-1])


def write(path, notes, bpm, per=4, name="vocal", start=0):
    """notes: [시작, 끝, 음, 가사]. start 틱을 0으로 옮겨 저장"""
    ev = []
    for a, b, k, ly in notes:
        ev += [(a - start, 1, b"\xff\x05" + _v(len(ly.encode())) + ly.encode()), (a - start, 2, bytes((0x90, k, 100))), (b - start, 0, bytes((0x80, k, 0)))]
    ev.sort(key=lambda e: e[:2])
    nm = name.encode()
    body, t = b"\x00\xff\x03" + _v(len(nm)) + nm, 0
    for a, _, x in ev:
        body += _v(a - t) + x
        t = a
    head = b"\x00\xff\x51\x03" + int(round(6e7 / bpm)).to_bytes(3, "big") + b"\x00\xff\x58\x04" + bytes((per, 2, 24, 8)) + b"\x00\xff\x2f\x00"
    body += b"\x00\xff\x2f\x00"
    with open(path, "wb") as f:
        f.write(b"MThd" + struct.pack(">IHHH", 6, 1, 2, TPQ) + b"MTrk" + struct.pack(">I", len(head)) + head + b"MTrk" + struct.pack(">I", len(body)) + body)
