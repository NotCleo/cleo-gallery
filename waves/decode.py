# Decoded rows of the waveform panels: read from the pads of the recording with the protocol's own rules (start bits, CS, START
# conditions, mid-bit edges ...), then checked against the bytes the host sent or got in the same run, and against CRC and parity.
# A decoder returns D: rows = [(label, [(from, to, text)])], times in clocks; "a|b" = long and short text; win = one transaction.
import bisect, re, zlib


class V:
    # one recording: level changes per pad
    def __init__(s, r):
        s.r, s.run, s.end = r, r["run"], r["end"]
        s.memo = {}

    def wave(s, p):
        if p not in s.memo:
            w = s.r["wave"][p.lstrip("!")]
            s.memo[p] = [(t, 1 - x) for t, x in w] if p[0] == "!" else w
        return s.memo[p]

    def at(s, p, t):
        w = s.wave(p)
        return w[max(0, bisect.bisect_right(w, (t, 2)) - 1)][1]

    def edges(s, p, pol="b", a=None, b=None):
        a = s.run + 1 if a is None else a
        return [t for t, x in s.wave(p)[1:] if t >= a and (b is None or t <= b) and (pol == "b" or x == (pol == "r"))]

    def lows(s, p, a=None, lv=0):
        w, a = s.wave(p), s.run + 1 if a is None else a
        return [(t, u) for (t, x), (u, _) in zip(w, w[1:]) if x == lv and t >= a]


class D:
    def __init__(s):
        s.rows, s.vals, s.chk, s.win, s.zoom, s.note, s.cells, s.minpx = [], [], [], None, None, "", None, 0

    def add(s, label, items):
        s.rows.append((label, items))
        return s

    def bits(s, label, cells):
        # cells = [(from, to, value)]; the first such row also picks the edge zoom
        s.rows.append((label, [(a, b, str(x)) for a, b, x in cells]))
        if s.cells is None:
            s.cells = cells
        return s

    def span(s, a, b, m=None):
        m = max(16, (b - a) // 40) if m is None else m
        s.win = (int(a - m), int(b + m) + 1)
        return s

    def ok(s, name, x):
        s.chk.append((name, bool(x)))
        return s


def hx(v, n=8):
    return "0x%0*X" % (-(-n // 4), v)


def num(o, k, d=0):
    return int(o.get(k, d))


def lsb(bs):
    return sum(b << k for k, b in enumerate(bs))


def msb(bs):
    return lsb(bs[::-1])


def bursts(ts, gap):
    out = []
    for t in ts:
        if out and t - out[-1][-1] <= gap:
            out[-1].append(t)
        else:
            out.append([t])
    return out


F = []


def d(*pats):
    def deco(f):
        for p in pats:
            F.append((re.compile(p + "$"), f))
        return f
    return deco


def find(sid):
    return next((f for p, f in F if p.match(sid)), None)


# ---- UART
def lincrc(x):
    # classic (data) or enhanced (PID and data) checksum
    for d_ in (x[1:-1], x[2:-1]):
        c = 0
        for y in d_:
            c += y
            c = c - 255 if c > 255 else c
        if len(x) > 3 and c ^ 255 == x[-1]:
            return True
    return False


def uart(v, s, bit, n=8, par=0, stop=1, rev=0, a=None, b=None):
    out, busy = [], 0
    for t in v.edges(s, "f", a, b):
        if t < busy or v.at(s, int(t + bit / 2)):
            continue
        k = n + (par > 0)
        x = [v.at(s, int(t + (i + 1.5) * bit)) for i in range(k)]
        good = v.at(s, int(t + (k + 1.5) * bit))
        if not good and not any(x):
            r = next((q for q in v.edges(s, "r", t)), v.end)
            out.append(dict(t=t, end=r, brk=True))
            busy = r
            continue
        end = t + (1 + k + stop) * bit
        d_ = x[:n]
        val = msb(d_) if rev else lsb(d_)
        pk = {0: True, 1: sum(x) % 2 == 0, 2: sum(x) % 2 == 1, 3: x[-1] == 1, 4: x[-1] == 0}[par]
        out.append(dict(t=t, end=end, brk=False, val=val, x=x, good=good, pok=pk, n=n, par=par, bit=bit, stop=stop))
        busy = t + (k + 1.5) * bit
    return out


def uitems(fr, name=None):
    # name(k, value) -> text for the k-th character
    items, cells, k = [], [], 0
    for f in fr:
        if f["brk"]:
            items.append((f["t"], f["end"], "BREAK|BRK"))
            continue
        t, bit, n = f["t"], f["bit"], f["n"]
        items.append((t, t + bit, "START|S"))
        cells.append((t, t + bit, 0))
        items.append((t + bit, t + (n + 1) * bit, (name and name(k, f["val"])) or hx(f["val"], n)))
        cells += [(t + (i + 1) * bit, t + (i + 2) * bit, x) for i, x in enumerate(f["x"])]
        e = t + (n + 1) * bit
        if f["par"]:
            items.append((e, e + bit, ("parity %d|P %d|P" if f["pok"] else "parity error|P!") .replace("%d", str(f["x"][-1]))))
            e += bit
        items.append((e, f["end"], "STOP|P" if not f["par"] else "STOP") if f["good"] else (e, f["end"], "no stop bit|!"))
        cells.append((e, f["end"], f["good"]))
        k += 1
    return items, cells


def udec(D_, v, label, s, fr, name=None, bits=True):
    items, cells = uitems(fr, name)
    D_.add(label, items)
    if bits:
        D_.bits("bits", cells)
    for f in fr:
        if not f["brk"]:
            D_.vals += [f["val"]] if f["n"] <= 8 else [f["val"] & 255, f["val"] >> 8]
            D_.ok("parity", f["pok"])
            D_.ok("stop", f["good"])
    return D_


def ushape(o, baud=1000000, hz=50e6):
    bit = hz / num(o, "BAUD", baud)
    return dict(bit=bit, n=num(o, "DBITS", 8), par=num(o, "PARITY"), stop=2 if num(o, "STOP2") else 1.5 if num(o, "STOP15") else 1, rev=num(o, "MSB"))


def usub(o, pre, **kv):
    q = {k[len(pre) + 3:]: x for k, x in o.items() if k.startswith(pre + ".s:")}
    return ushape(q, **kv)


def one(D_, v, label, s, sh, pick=lambda f, v: 0, n=1, name=None):
    fr = uart(v, s, **sh)
    if not fr:
        return None
    k = pick(fr, v)
    fr = fr[k:k + n]
    udec(D_, v, label, s, fr, name)
    return D_.span(fr[0]["t"], fr[-1]["end"], sh["bit"])


@d("uart-tx-.*")
def _(v, o, sid):
    s = "!uo0" if num(o, "INV") else "uo0"
    pick = lambda f, v: 0                                                            # noqa: E731
    if num(o, "CTS"):
        cts = v.edges("ui2", "f")
        pick = lambda f, v: next(k for k, x in enumerate(f) if x["t"] > cts[0])       # noqa: E731
    r = one(D(), v, "TXD", s, ushape(o), pick)
    if r and num(o, "CTS"):
        r.win = (max(r.win[0] - 100, v.edges("ui2", "f")[0] - 50), r.win[1])
    return r


@d("uart-rx-rts")
def _(v, o, sid):
    fr, (a, b) = uart(v, "ui7", 50), v.lows("uo1", lv=1)[0]
    k = [f for f in fr if f["end"] > a - 300 and f["t"] < b + 700]
    return udec(D(), v, "RXD", "ui7", k).span(k[0]["t"], k[-1]["end"], 50)


@d("uart-rx-.*", "swo-nrz")
def _(v, o, sid):
    return one(D(), v, "SWO" if "swo" in sid else "RXD", "!ui7" if num(o, "INV") else "ui7", ushape(o))


@d("autobaud-.*")
def _(v, o, sid):
    D_ = one(D(), v, "RXD", "ui7", dict(bit=50e6 / int(sid.split("-")[1])), n=2, name=lambda k, x: "sync character 0x%02X" % x if k == 0 else None)
    D_.vals = D_.vals[1:]                                                          # the sync character stays in the chip
    return D_


@d("uart-mon-.*")
def _(v, o, sid):
    D_, bit, sp = D(), 50e6 / 115200, []
    for s, l in (("ui7", "LINE_A"), ("ui6", "LINE_B")):
        fr = uart(v, s, bit)
        fr = sorted(fr, key=lambda f: abs(f["t"] - (sp or fr)[0]["t"]))[:1]
        udec(D_, v, l, s, fr)
        sp += fr
    D_.vals = [[f["val"]] for f in sp]
    return D_.span(min(f["t"] for f in sp), max(f["end"] for f in sp), bit)


def framed(D_, v, s, sh, de=None, gap=3, name=None, start=0, most=99, label="TXD", one=False):
    # characters up to a silence of `gap` bits, or with one=True up to the next break
    fr, out = uart(v, s, **sh), []
    for f in fr[start:]:
        if out and (one and f["brk"] or f["t"] - out[-1]["end"] > gap * sh["bit"]) or len(out) == most:
            break
        out.append(f)
    udec(D_, v, label, s, out, name)
    a, b = out[0]["t"], out[-1]["end"]
    if de:
        w = next((w for w in v.lows(de, lv=1) if w[0] <= a < w[1]), None)
        if w:
            D_.add("DE", [(w[0], w[1], "driver on|on")])
            a, b = min(a, w[0]), max(b, w[1])
    return D_.span(a, b, sh["bit"])


@d("rs485-tx")
def _(v, o, sid):
    return framed(D(), v, "uo0", ushape(o), "uo1")


@d("uart-gap-idle", "uart-brk.*", "multidrop-rx", "uart-maj-.*")
def _(v, o, sid):
    sh = ushape(o)
    name = None
    if sid == "multidrop-rx":
        sh["n"] = 9
        name = lambda k, x: ("address 0x%02X|0x%02X" if x >> 8 else "data 0x%02X|0x%02X") .replace("%02X", "%02X" % (x & 255))   # noqa: E731
    if "maj" in sid:
        return one(D(), v, "RXD", "ui7", sh)
    if sid == "multidrop-rx":                                                      # an address for this station, then its data
        q = uart(v, "ui7", **sh)
        k = next(k for k in range(len(q) - 2) if q[k]["val"] == 0x142 and q[k + 1]["val"] < 256 and q[k + 2]["val"] < 256)
        n = next(j for j in range(k + 1, len(q)) if q[j]["val"] > 255) - k
        r = framed(D(), v, "ui7", sh, gap=5, name=name, label="RXD", start=k, most=n)
        r.vals = r.vals[::2]
        return r
    return framed(D(), v, "ui7", sh, gap=15 if "brk" in sid else 5, name=name, label="RXD")


def words(o):
    return lambda k, x: (o[k] % x if "%" in o[k] else o[k]) if k < len(o) else None


@d("uart-hd-1m", "updi-225k")
def _(v, o, sid):
    if "updi" in sid:
        return framed(D(), v, "uio4", ushape(o), gap=40, label="WIRE", most=6, name=lambda k, x: "sync 0x%02X" % x if x == 0x55 else None)
    return framed(D(), v, "uio4", ushape(o), gap=30, label="WIRE")


@d("sdi12-1200")
def _(v, o, sid):
    sh = ushape(o)
    asc = lambda k, x: "'%s' 0x%02X|'%s'" % (chr(x), x, chr(x)) if 32 <= x < 127 else {13: "CR 0x0D|CR", 10: "LF 0x0A|LF"}.get(x)   # noqa: E731
    return framed(D(), v, "!uio4", sh, gap=60, label="WIRE", name=asc)


@d("irda-.*")
def _(v, o, sid):
    s, bit = ("uo0" if "-tx-" in sid else "!ui7"), 50e6 / num(o, "BAUD")
    r = v.edges(s, "r")
    t = next((b[0] for b in bursts(r, 9.6 * bit) if len(b) > 2 and b[0] + 11 * bit < v.end), r[0])
    x = [0 if any(t + (k - .3) * bit < q < t + (k + .5) * bit for q in r) else 1 for k in range(10)]
    val, D_ = lsb(x[1:9]), D()
    D_.add("IR", [(t, t + bit, "START|S"), (t + bit, t + 9 * bit, hx(val)), (t + 9 * bit, t + 10 * bit, "STOP")])
    D_.bits("bits", [(t + k * bit, t + (k + 1) * bit, b) for k, b in enumerate(x)])
    D_.vals = [val]
    return D_.ok("start, stop", x[0] == 0 and x[9] == 1).span(t, t + 10 * bit, bit)


@d("lin-ctrl", "lin-resp-.*")
def _(v, o, sid):
    s, bit = ("uo0" if sid == "lin-ctrl" else "ui7"), 50e6 / num(o, "BAUD", 19200)
    brk = [w for w in v.lows(s) if w[1] - w[0] > 10.5 * bit]                       # a break also cuts a character that is on the line
    best = None
    for i, (x, y) in enumerate(brk):
        z = brk[i + 1][0] if i + 1 < len(brk) else v.end
        q = [dict(t=x, end=y, brk=True)] + [f for f in uart(v, s, bit, a=y, b=z) if f["end"] <= z + bit]
        if best is None or len(q) > 4 and lincrc([f["val"] for f in q[1:]]) and all(f["good"] for f in q[1:]):
            best = q
            if len(q) > 4 and lincrc([f["val"] for f in q[1:]]):
                break
    n = len(best) - 1
    name = lambda k, x: "sync 0x55" if k == 0 else "identifier 0x%02X (PID 0x%02X)|PID 0x%02X" % (x & 63, x, x) if k == 1 else \
        "checksum 0x%02X" % x if k == n - 1 else "data 0x%02X" % x                 # noqa: E731
    D_ = udec(D(), v, "LIN", s, best, name)
    x = [f["val"] for f in best if not f["brk"]]
    D_.ok("LIN checksum", lincrc(x))
    D_.alts = [x[2:-1]]
    return D_.span(best[0]["t"], best[-1]["end"], bit)


@d("iso7816-.*")
def _(v, o, sid):
    inv, bit = num(o, "INVC"), 50e6 / num(o, "BAUD")
    items, cells, D_ = [], [], D()
    f, t, k = v.edges("uio4", "f"), None, 0
    err = v.lows("oe4", lv=1)
    good = []
    for x in f:
        if t is not None and x < t + 11.8 * bit:
            continue
        t = x
        b = [v.at("uio4", int(t + (i + 1.5) * bit)) for i in range(9)]
        val = msb([1 - q for q in b[:8]]) if inv else lsb(b[:8])
        pok = (sum(1 - q for q in b) if inv else sum(b)) % 2 == 0
        items += [(t, t + bit, "START|S"), (t + bit, t + 9 * bit, hx(val)), (t + 9 * bit, t + 10 * bit, "parity %d|P" % b[8] if pok else "parity error|P!")]
        cells += [(t + i * bit, t + (i + 1) * bit, q) for i, q in enumerate([0] + b)]
        e = [w for w in err if t + 10 * bit <= w[0] < t + 12 * bit]
        items.append((e[0][0], e[0][1], "error signal|err") if e else (t + 10 * bit, t + 12 * bit, "guard time|guard"))
        last = e[0][1] if e else t + 12 * bit
        if pok:
            good.append(val)
        k += 1
        if pok and (k >= 2 or not err):
            break
    D_.add("IO", items).bits("bits", cells)
    D_.vals = good
    return D_.span(items[0][0], last, bit)


@d("dmx512")
def _(v, o, sid):
    sh = usub(o, "uart_frm")
    return framed(D(), v, "uo0", sh, "uo1", gap=10, one=True, name=lambda k, x: "start code 0x%02X" % x if k == 0 else "slot %d: 0x%02X|0x%02X" % (k, x, x))


def crc16(bs, poly=0xA001, c=0xFFFF):
    for x in bs:
        c ^= x
        for _ in range(8):
            c = c >> 1 ^ (poly if c & 1 else 0)
    return c


def modbus(k, n, y):
    # name of character k of an n-character Modbus RTU frame
    return {0: "address 0x%02X|0x%02X", 1: "function 0x%02X|0x%02X", n - 2: "CRC low 0x%02X|0x%02X", n - 1: "CRC high 0x%02X|0x%02X"}.get(k, "0x%02X").replace("%02X", "%02X" % y)


def burst(fr, bit):
    # the first characters without a pause of 5 bits between them
    n = next((k for k in range(1, len(fr)) if fr[k]["t"] - fr[k - 1]["end"] > 5 * bit), len(fr))
    return fr[:n]


@d("modbus-rtu")
def _(v, o, sid):
    sh = ushape(o)
    x = [f["val"] for f in burst([f for f in uart(v, "uo0", **sh) if not f["brk"]], sh["bit"])]
    D_ = framed(D(), v, "uo0", sh, "uo1", gap=5, name=lambda k, y: modbus(k, len(x), y))
    D_.vals = D_.vals[:-2]                                                          # the chip adds the CRC
    return D_.ok("Modbus CRC-16", len(x) > 3 and crc16(x[:-2]) == x[-2] | x[-1] << 8)


@d("uart-gap-modbus")
def _(v, o, sid):
    sh = ushape(o)
    fr = burst(uart(v, "ui7", **sh), sh["bit"])
    x = [f["val"] for f in fr]
    D_ = udec(D(), v, "RXD", "ui7", fr, name=lambda k, y: modbus(k, len(x), y))
    return D_.ok("Modbus CRC-16", len(x) > 3 and crc16(x[:-2]) == x[-2] | x[-1] << 8).span(fr[0]["t"], fr[-1]["end"], sh["bit"])


@d("profibus")
def _(v, o, sid):
    # SD2 telegram of the master and the answer of the slave: SD LE LEr SD DA SA FC data FCS ED
    sh = usub(o, "uart_frm")
    D_, tx, rx = D(), burst(uart(v, "uo0", **sh), sh["bit"]), None
    rx = burst([f for f in uart(v, "ui7", **sh) if f["t"] > tx[-1]["end"]], sh["bit"])
    for label, pin, fr in (("TXD", "uo0", tx), ("RXD", "ui7", rx)):
        n = len(fr)
        nm = {0: "start SD2", 1: "length", 2: "length again", 3: "start SD2", 4: "to station", 5: "from station", 6: "function", n - 2: "checksum", n - 1: "end"}
        udec(D_, v, label, pin, fr, name=lambda k, y: "%s 0x%02X|0x%02X" % (nm.get(k, "data"), y, y))
        x = [f["val"] for f in fr]
        D_.ok("FCS, length and end", n > 8 and x[0] == x[3] == 0x68 and x[1] == x[2] == n - 6 and sum(x[4:-2]) & 255 == x[-2] and x[-1] == 0x16)
    D_.vals = [[f["val"] for f in tx], [f["val"] for f in rx]]
    D_.cells = uitems(tx[4:6])[1]
    return D_.span(tx[0]["t"], rx[-1]["end"], sh["bit"])


@d("midi")
def _(v, o, sid):
    name = lambda k, x: {8: "note off", 9: "note on", 11: "control change", 12: "program change"}.get(x >> 4, "status") + ", channel %d: 0x%02X|0x%02X" % ((x & 15) + 1, x, x) if x > 127 else "data 0x%02X" % x   # noqa: E731
    return framed(D(), v, "uo0", dict(bit=1600), name=name)


@d("sbus")
def _(v, o, sid):
    return framed(D(), v, "!uo0", dict(bit=500, par=1, stop=2), gap=10, name=lambda k, x: "header 0x%02X|0x%02X" % (x, x) if k == 0 else None)


# ---- SPI
def sclk(v, sck, pol, win, a=None):
    # sampling edges of a clock inside each window, each with its bit cell (launching edge to launching edge)
    s, l = v.edges(sck, pol), v.edges(sck, "f" if pol == "r" else "r")
    out = []
    for a, b in win:
        x = [t for t in s if a < t <= b]
        c = []
        for i, t in enumerate(x):
            p = [q for q in l[bisect.bisect_left(l, x[i - 1] if i else a):bisect.bisect_left(l, t)]]
            n = [q for q in l[bisect.bisect_right(l, t):bisect.bisect_right(l, x[i + 1] if i + 1 < len(x) else b)]]
            c.append((t, p[-1] if p else a, n[0] if n else b))
        out.append((a, b, c))
    return out


def rd(v, p, t):
    return v.at(p, t - 1)                                                          # the level just before the sampling edge


def group(v, p, c, wl, rev=False, name=None):
    items, vals = [], []
    for k in range(0, len(c), wl):
        g = c[k:k + wl]
        b = [rd(v, p, t) for t, _, _ in g]
        val = lsb(b) if rev else msb(b)
        txt = (name and name(k // wl, val)) or hx(val, wl) if len(g) == wl else "%d bits" % len(g)
        items.append((g[0][1], g[-1][2], txt))
        if len(g) == wl:
            vals.append(val)
    return items, vals


def bcell(v, p, c):
    return [(a, b, rd(v, p, t)) for t, a, b in c]


def bysplit(vals, wl):
    return vals if wl <= 8 else [y for x in vals for y in ((x & 255, x >> 8) if wl <= 16 else [x >> s & 255 for s in range(0, wl, 8)])]


def spix(v, cs, sck="uio3", pol="r", wl=8, rev=False, lines=(("MOSI", "uio1"), ("MISO", "uio2")), pick=None, name=None, D_=None):
    fr = [f for f in sclk(v, sck, pol, v.lows(cs)) if len(f[2]) >= wl]
    if not fr:
        return None
    a, b, c = next((f for f in fr if pick(f)), fr[0]) if pick else fr[0]
    D_ = D_ or D()
    for l, p in lines:
        items, vals = group(v, p, c, wl, rev, name and name.get(l))
        D_.add(l, items).bits("bits", bcell(v, p, c))
        D_.vals.append(bysplit(vals, wl))
    D_.frame = (a, b, c)
    return D_.span(a, b, 24)


def pol_of(mode):
    return "r" if mode in (0, 3) else "f"


@d("spi-ctrl-.*", "max7219")
def _(v, o, sid):
    mode = num(o, "CPOL") * 2 + num(o, "CPHA")
    wl = num(o, "WL", 8)
    name = None
    if sid == "max7219":
        name = {"MOSI": lambda k, x: "register 0x%X = 0x%02X|0x%04X" % (x >> 8 & 15, x & 255, x)}
    return spix(v, "!uio0" if num(o, "CSHI") else "uio0", pol=pol_of(mode), wl=wl, rev=bool(num(o, "LSB")), name=name)


@d("spi-tgt-.*", "fault-spi-tgt")
def _(v, o, sid):
    m = re.search(r"mode(\d)", sid)
    cs = "!uio0" if num(o, "CSHI") else "uio0"
    cmd = {"MOSI": lambda k, x: None if k else ("command 0x%02X: %s register %d" % (x, "write" if x >> 7 else "read", x & 127))}
    q = spix(v, cs, pol=pol_of(int(m[1]) if m else 0))
    if q:
        q.alts = [q.vals[1][1:]]                                                   # the first byte goes out before the register number is known
    return q


@d("spi-mon-.*")
def _(v, o, sid):
    m = re.search(r"mode(\d)", sid)
    return spix(v, "uio0", pol=pol_of(int(m[1]) if m else 0))


@d("spi-chain")
def _(v, o, sid):
    return spix(v, "uio0", lines=(("DIN", "uio1"), ("DOUT", "uio2")))


@d("spi-word-.*")
def _(v, o, sid):
    D_ = spix(v, "uio0", wl=num(o, "BITS"))
    if D_ and num(o, "BITS") == 24:                                               # the host gets 12-bit words, low byte first
        w = [x[0] | x[1] << 8 | x[2] << 16 for x in D_.vals]
        D_.vals = [[x >> 12 & 255, x >> 20, x & 255, x >> 8 & 15] for x in w]
    return D_


@d("spi-hd-.*")
def _(v, o, sid):
    # words written while the chip drives IO0, TA clocks of turnaround, words read
    pol, ta = pol_of(num(o, "CPOL") * 2 + num(o, "CPHA")), num(o, "TA")
    fr = [f for f in sclk(v, "uio3", pol, v.lows("uio0"))]
    for a, b, c in fr:
        w = [x for x in c if v.at("oe1", x[0] - 1)]
        r = [x for x in c if not v.at("oe1", x[0] - 1)]
        if w and len(r) >= 8 and len(w) % 8 == 0:
            break
    D_ = D()
    i1, v1 = group(v, "uio1", w, 8, name=lambda k, x: "write 0x%02X|0x%02X" % (x, x))
    t = [(r[0][1], r[ta - 1][2], "turnaround|TA")] if ta else []
    i2, v2 = group(v, "uio1", r[ta:], 8, name=lambda k, x: "read 0x%02X|0x%02X" % (x, x))
    D_.add("IO0", i1 + t + i2).bits("bits", bcell(v, "uio1", c))
    D_.vals = [v1, v2]
    return D_.span(a, b, 24)


def lanes(v, c, ps):
    # several bits per clock, ps = pads of the most significant bit first
    n, items, vals = 8 // len(ps), [], []
    for k in range(0, len(c) - n + 1, n):
        g = c[k:k + n]
        x = msb([rd(v, p, t) for t, _, _ in g for p in ps])
        items.append((g[0][1], g[-1][2], hx(x)))
        vals.append(x)
    return items, vals


FLASH = {0x9F: "read ID", 0x06: "write enable", 0x04: "write disable", 0x02: "page program", 0x03: "read", 0x05: "read status", 0x20: "sector erase",
         0x3B: "dual output read", 0x6B: "quad output read", 0x35: "read status 2", 0x31: "write status 2", 0x50: "volatile write enable", 0x0B: "fast read",
         0xAB: "wake", 0xB9: "power down", 0xD8: "block erase", 0xC7: "chip erase", 0xA2: "dual input program", 0xBB: "dual I/O read", 0x5A: "read SFDP"}


@d("spi-dual-read", "qspi-read", "spi-flash", "spi-flash-dual")
def _(v, o, sid):
    di, do = "uio1", "uio2"
    wide = {"spi-dual-read": 0x3B, "qspi-read": 0x6B, "spi-flash-dual": 0x3B}.get(sid)
    pick = None
    for a, b, c in sclk(v, "uio3", "r", v.lows("uio0")):
        op = msb([rd(v, di, t) for t, _, _ in c[:8]])
        if len(c) >= 40 and (op == wide if wide else op in (0x02, 0x03, 0x9F)):
            pick = (a, b, c, op)
            break
    if not pick:
        return None
    a, b, c, op = pick
    c, D_ = c[:120], D()
    name = lambda k, x: "command 0x%02X: %s|0x%02X" % (x, FLASH.get(x, "?"), x) if k == 0 else "address 0x%02X|0x%02X" % (x, x) if k < 4 else None   # noqa: E731
    if wide:
        i1, v1 = group(v, di, c[:32], 8, name=name)
        dm = (c[32][1], c[39][2], "8 dummy clocks|dummy")
        ps = QPADS if sid == "qspi-read" else ("uio2", "uio1")
        i2, v2 = lanes(v, c[40:], ps)
        D_.add("IO0..IO%d" % (len(ps) - 1), i1 + [dm] + i2).bits("IO0", bcell(v, di, c)).bits("IO1", bcell(v, do, c[40:]))
        n8 = (len(c) - 40) // 8 * 8
        D_.vals = [v1] + [group(v, p, c[40:40 + n8], 8)[1] for p in ps]
    else:
        hdr = 1 if op == 0x9F else 4
        i1, v1 = group(v, di, c if op == 2 else c[:8 * hdr], 8, name=name)
        D_.add("MOSI", i1).bits("bits", bcell(v, di, c))
        if op != 2:
            i2, v2 = group(v, do, c[8 * hdr:], 8)
            D_.add("MISO", i2).bits("bits", bcell(v, do, c[8 * hdr:]))
            D_.vals = [v1, v2]
        else:
            D_.vals = [v1]
    return D_.span(a, min(b, c[-1][2]), 24)


QPADS = ("uio5", "uio4", "uio2", "uio1")


@d("spi-3wt", "spi-3wt-nsm")
def _(v, o, sid):
    # byte 1 = R/W and register, then data; NSM: 8 control bits, one wait clock, 16-bit registers on DO
    fr = [f for f in sclk(v, "uio3", "r", v.lows("uio0")) if len(f[2]) >= 16]
    D_ = D()
    if num(o, "NSM"):
        a, b, c = next(f for f in fr if len(f[2]) >= 17)
        i1, v1 = group(v, "uio1", c[:8], 8, name=lambda k, x: "control 0x%02X" % x)
        i2, v2 = group(v, "uio2", c[9:], 8)
        D_.add("DI", i1).bits("bits", bcell(v, "uio1", c[:8])).add("DO", [(c[8][1], c[8][2], "wait|w")] + i2).bits("bits", bcell(v, "uio2", c[9:]))
    else:
        a, b, c = next((f for f in fr if any(v.at("oe1", t) for t in range(int(f[0]), int(f[1]), 5))), fr[0])
        i1, v1 = group(v, "uio1", c, 8, name=lambda k, x: "0x%02X: %s register %d|0x%02X" % (x, "read" if x >> 7 else "write", x & 127, x) if k == 0 else None)
        v2 = []
        D_.add("SDIO", i1).bits("bits", bcell(v, "uio1", c))
    D_.vals = [v1, v2]
    return D_.span(a, b, 24)


@d("microwire-93c46", "microwire-tgt", "microwire-nsm")
def _(v, o, sid):
    D_ = D()
    if "nsm" in sid:
        a, b, c = next(f for f in sclk(v, "uio3", "r", v.lows("uio0")) if len(f[2]) >= 17)
        i1, v1 = group(v, "uio1", c[:8], 8, name=lambda k, x: "control 0x%02X" % x)
        i2, v2 = group(v, "uio2", c[9:9 + 16 * ((len(c) - 9) // 16)], 16)
        D_.add("DI", i1).bits("bits", bcell(v, "uio1", c[:8])).add("DO", [(c[8][1], c[8][2], "wait|w")] + i2).bits("bits", bcell(v, "uio2", c[9:]))
        D_.vals = [v1, bysplit(v2, 16)]
        return D_.span(a, b, 24)
    fr = []
    for a, b, c in sclk(v, "uio3", "r", v.lows("!uio0")):
        k = next((k for k, x in enumerate(c) if rd(v, "uio1", x[0])), None)
        if k is not None and len(c) - k >= 9:
            fr.append((a, b, c[k:], msb([rd(v, "uio1", x[0]) for x in c[k + 1:k + 3]])))
    a, b, c, op = next((f for f in fr if f[3] in (1, 2) and len(f[2]) >= 25), fr[0])
    ad = msb([rd(v, "uio1", x[0]) for x in c[3:9]])
    it = [(c[0][1], c[0][2], "start|S"), (c[1][1], c[2][2], "opcode %d%d: %s|%d%d" % (op >> 1, op & 1, {0: "extended", 1: "WRITE", 2: "READ", 3: "ERASE"}[op], op >> 1, op & 1)),
          (c[3][1], c[8][2], "address 0x%02X" % ad)]
    if op == 1:
        i2, v2 = group(v, "uio1", c[9:25], 16)
        D_.add("DI", it + i2).bits("bits", bcell(v, "uio1", c[:25]))
    elif op == 2:
        D_.add("DI", it).bits("bits", bcell(v, "uio1", c[:9]))
        fall = v.edges("uio3", "f")
        e = [(fall[bisect.bisect_right(fall, t)], t, c[j + 1][0] if j + 1 < len(c) else t + (t - c[j - 1][0])) for j, (t, _, _) in enumerate(c)]
        e = e[9:9 + 16 * ((len(c) - 9) // 16)]
        i2, v2 = group(v, "uio2", e, 16)
        D_.add("DO", i2).bits("bits", bcell(v, "uio2", e))
    else:
        D_.add("DI", it).bits("bits", bcell(v, "uio1", c))
        v2 = []
    D_.vals = [bysplit(v2, 16)]
    return D_.span(a, b, 24)


@d("ti-ssi-.*")
def _(v, o, sid):
    # frame sync high for one clock, then WL bits: launched on the rise, latched on the fall
    wl = num(o, "WL", 8)
    fs, fall, rise = v.edges("uio0", "r"), v.edges("uio3", "f"), v.edges("uio3", "r")
    D_, c = D(), []
    x = [t for t in fall if t > fs[0]][1:wl + 1]                                  # the first fall latches the frame sync
    for t in x:
        a = [q for q in rise if q < t][-1]
        n = [q for q in rise if q > t]
        c.append((t, a, min(n[0] if n else t + (t - a), t + 2 * (t - a))))
    for l, p in (("TXD" if "ctrl" in sid else "RXD", "uio1"), ("RXD" if "ctrl" in sid else "TXD", "uio2")):
        if v.edges(p):
            it, val = group(v, p, c, wl)
            D_.add(l, it).bits("bits", bcell(v, p, c))
            D_.vals.append(bysplit(val, wl))
    return D_.add("FS", [(fs[0], v.edges("uio0", "f", fs[0])[0], "frame sync|FS")]).span(fs[0], c[-1][2], 24)


@d("sd-spi")
def _(v, o, sid):
    for a, b, c in sclk(v, "uio3", "r", v.lows("uio0")):
        k = next((k for k in range(0, len(c) - 47, 8) if msb([rd(v, "uio1", x[0]) for x in c[k:k + 2]]) == 1), None)
        if k is not None:
            break
    D_ = D()
    c = c[k:k + 8 * 10] if len(c) > 80 else c[k:]
    name = lambda k, x: "CMD%d 0x%02X" % (x & 63, x) if k == 0 else "argument 0x%02X|0x%02X" % (x, x) if k < 5 else "CRC-7 0x%02X" % x if k == 5 else None   # noqa: E731
    i1, v1 = group(v, "uio1", c, 8, name=name)
    i2, v2 = group(v, "uio2", c, 8, name=lambda k, x: "R1 0x%02X" % x if x < 0x80 else None)
    D_.add("MOSI", i1).bits("bits", bcell(v, "uio1", c)).add("MISO", i2).bits("bits", bcell(v, "uio2", c))
    r = 0
    for y in v1[:5]:
        for i in range(8):
            r = ((r << 1) & 127) ^ (9 if (r >> 6 ^ y >> (7 - i)) & 1 else 0)
    D_.ok("CRC-7", v1[5] == r << 1 | 1)
    D_.vals = [v1[:5]]
    return D_.span(a if c[0][1] - a < 400 else c[0][1], c[-1][2], 24)


# ---- I2C
def i2c(v, scl="uio6", sda="uio5"):
    r, f = v.edges(scl, "r"), v.edges(scl, "f")
    ev = [(t, 1, "f") for t in f] + [(t, 0, "r") for t in r]
    ev += [(t, 2, "S" if not v.at(sda, t) else "P") for t in v.edges(sda) if v.at(scl, t) and t not in r and t not in f and v.at(scl, t - 1)]
    out, cur, up, prev = [], None, None, None
    for t, _, k in sorted(ev):
        if k == "S":
            if cur is None:
                cur = dict(a=t, items=[], cells=[], bits=[], by=[], sr=[])
            else:
                cur["sr"].append(len(cur["by"]))
                if cur["bits"]:
                    cur["items"].append((cur["bits"][0][0], t, "%d bits" % len(cur["bits"])))
            cur["items"].append((t, None, "START|S" if not cur["cells"] else "repeated START|Sr"))
            cur["bits"], cur["first"], up = [], True, None
        elif cur is None:
            continue
        elif k == "P":
            if cur["bits"]:
                cur["items"].append((cur["bits"][0][0], t, "%d bits" % len(cur["bits"])))
            cur["items"].append((t, t + 40, "STOP|P"))
            cur["b"] = t
            out.append(cur)
            cur = up = None
        elif k == "r":
            up = t
        elif k == "f":
            if cur["items"][-1][1] is None:
                cur["items"][-1] = cur["items"][-1][:1] + (t,) + cur["items"][-1][2:]
                prev, up = t, None
                continue
            if up is None:
                continue
            x = (prev, t, v.at(sda, up + 1))
            prev, up = t, None
            cur["bits"].append(x)
            cur["cells"].append(x)
            if len(cur["bits"]) == 9:
                b, val = cur["bits"], msb([q[2] for q in cur["bits"][:8]])
                cur["by"].append((val, b[8][2], cur["first"]))
                cur["items"] += [(b[0][0], b[7][1], (val, cur["first"])), (b[8][0], b[8][1], "NACK|N" if b[8][2] else "ACK|A")]
                cur["bits"], cur["first"] = [], False
    return out


def i2cd(D_, x, label="SDA", pec=False, names=None):
    it, ten, k = [], False, 0
    for a, b, t in x["items"]:
        if isinstance(t, tuple):
            val, first = t
            if first and val >> 3 == 0b11110:
                t, ten = "10-bit address, high part 0x%02X %s|0x%02X" % (val, "R" if val & 1 else "W", val), not val & 1
            elif first and val == 0:
                t = "general call 0x00|0x00"
            elif first and val == 1:
                t = "START byte 0x01|0x01"
            elif first:
                t = "address 0x%02X %s|0x%02X %s" % (val >> 1, "R" if val & 1 else "W", val >> 1, "R" if val & 1 else "W")
            elif ten:
                t, ten = "address, low part 0x%02X|0x%02X" % (val, val), False
            else:
                t = "0x%02X" % val
            k += 1
            if pec and k == len(x["by"]):
                t = "PEC 0x%02X" % val
        it.append((a, b, t))
    D_.add(label, it).bits("bits", x["cells"])
    if D_.cells == x["cells"] and x["cells"]:
        D_.z0 = x["items"][0][0]
    D_.vals.append([y[0] for y in x["by"]])
    return D_


def crc8(bs):
    c = 0
    for x in bs:
        c ^= x
        for _ in range(8):
            c = (c << 1 ^ (7 if c & 128 else 0)) & 255
    return c


def held(D_, v, x, scl="uio6"):
    lo = [w for w in v.lows(scl) if x["a"] < w[0] < x["b"]]
    m = sorted(b - a for a, b in lo)[len(lo) // 2]
    big = [(a, b, "low held %d clocks%s|held" % (b - a, " by the chip" if v.at("oe6", a + int(m * 1.3)) else " by the partner")) for a, b in lo if b - a > 1.8 * m]
    if big:
        D_.rows.insert(0, ("SCL", big))
    return D_


@d("i2c-ctrl-recov")
def _(v, o, sid):
    f, r = v.edges("uio6", "f"), v.edges("uio6", "r")
    p = [t for t in v.edges("uio5", "r") if v.at("uio6", t) and t not in r][-1]
    it = [(a, b, "recovery clock %d|%d" % (k + 1, k + 1)) for k, (a, b) in enumerate(zip(f, f[1:] + [p]))]
    D_ = D().add("SCL", it).add("SDA", [(p, p + 40, "STOP: bus free|STOP")])
    D_.zoom = (f[0], min(f[0] + 1, p))
    return D_.span(f[0], p + 40, 40)


@d("i2c-.*", "smbus-pec-.*", "fault-i2c-tgt")
def _(v, o, sid):
    tr = i2c(v)
    full = [x for x in tr if len(x["by"]) >= 2] or tr
    if sid == "i2c-tgt-gc":
        full = [x for x in tr if x["by"] and x["by"][0][0] == 0 and len(x["by"]) > 1] or full
    if not full:
        return None
    x, pec = full[0], "pec" in sid
    if sid == "fault-i2c-tgt":                                                     # the transfer with the injected stretch
        x = max(full, key=lambda x: max(b - a for a, b in v.lows("uio6") if x["a"] < a < x["b"]))
    D_ = i2cd(D(), x, pec=pec)
    if pec:
        D_.ok("PEC", crc8([y[0] for y in x["by"][:-1]]) == x["by"][-1][0])
    n = [i for i, y in enumerate(x["by"]) if y[2]] + [len(x["by"])]                # the data bytes after each address
    D_.alts = [[y[0] for y in x["by"][i + 1:j]] for i, j in zip(n, n[1:])]
    return held(D_, v, x).span(x["a"], x["b"] + 40, 40)


# ---- bridges
@d("bridge-uart-spi-.*")
def _(v, o, sid):
    u = num(o, "UBIT")
    fr = uart(v, "ui7", u)[:1]
    D_ = D()
    D0 = udec(D_, v, "RXD", "ui7", fr)
    a, b, c = next(f for f in sclk(v, "uio3", "r", v.lows("uio0")) if f[0] > fr[0]["t"] + 8 * u)
    it, val = group(v, "uio1", c, 8)
    D_.add("MOSI", it).bits("bits", bcell(v, "uio1", c))
    D_.ok("SPI byte = UART byte", val == [fr[0]["val"]])
    D_.vals = []
    return D_.span(fr[0]["t"], b, min(u, 60))


@d("bridge-i2c-uart-.*")
def _(v, o, sid):
    u = num(o, "UBIT")
    tr = i2c(v)
    fr = uart(v, "uo0", u)
    x = next(x for x in tr if any(x["a"] < f["t"] < x["b"] + 20 * u for f in fr))
    D_ = i2cd(D(), x)
    q = [f for f in fr if x["a"] < f["t"] < x["b"] + 30 * u and f["t"] < min([y["a"] for y in tr if y["a"] > x["a"]] + [v.end])]
    udec(D_, v, "TXD", "uo0", q)
    by, sent = [y[0] for y in x["by"]], [f["val"] for f in q]
    D_.ok("UART bytes = I2C data bytes", all(s in by for s in sent) and sent)
    D_.vals = []
    return D_.span(x["a"], max(x["b"] + 40, q[-1]["end"] if q else 0), 40)


# ---- lines without a clock: runs of equal level -> bits
def runs(v, s, bit, a, b):
    # [(from, to, level)] one entry per bit, every edge resynchronises
    e = [a] + [t for t in v.edges(s, "b", a + 1, b)] + [b]
    out = []
    for x, y in zip(e, e[1:]):
        n = max(1, round((y - x) / bit))
        out += [(x + (y - x) * k / n, x + (y - x) * (k + 1) / n, v.at(s, x)) for k in range(n)]
    return out


def cells(b, i, n):
    return b[i][0], b[i + n - 1][1]


def usbpk(v, bit=32.0):
    # packets of the DP / DM pair: idle J (DM high) -> K, NRZI, stuffing removed, end = both low
    ed = sorted(set(v.edges("uio4") + v.edges("uio5")))
    st = lambda t: (v.at("uio4", t), v.at("uio5", t))                               # noqa: E731
    out, i = [], 0
    while i < len(ed):
        t = ed[i]
        if st(t) != (1, 0) or st(t - 2) != (0, 1):
            i += 1
            continue
        b, last, ones, j = [], t, 0, i
        pos, end = t, None
        while True:
            q = ed[j + 1] if j + 1 < len(ed) else None
            while q and q - pos < 8:                                               # both lines of one change
                j += 1
                q = ed[j + 1] if j + 1 < len(ed) else None
            if q is None or q - pos > 9 * bit:
                break
            n = max(1, round((q - pos) / bit))
            w = (q - pos) / n
            for k in range(n):                                                     # a change of level = 0, none = 1
                val = 0 if k == 0 else 1
                b.append((pos + k * w, pos + (k + 1) * w, val, ones == 6))
                ones = ones + 1 if val else 0
            j += 1
            pos = q
            z = st(q + 3)
            if z == (0, 0):
                end = next((x for x in ed if x > q + 8 and st(x + 2) != (0, 0)), q + 2 * bit)
                break
            if z == (1, 1):
                break
        if end and len(b) >= 16:
            out.append((t, b, pos, end))
            i = bisect.bisect_left(ed, end)
        else:
            i = j + 1
    return out


PID = {1: "OUT", 9: "IN", 5: "SOF", 13: "SETUP", 3: "DATA0", 11: "DATA1", 2: "ACK", 10: "NAK", 14: "STALL"}


def usbi(p):
    # one packet -> items, bit cells, PID, payload bytes, CRC right
    t, b, e0, e1 = p
    raw = [x[:3] for x in b]
    b = [x for x in b if not x[3]]
    it = [(b[0][0], b[7][1], "SYNC")]
    x = [q[2] for q in b]
    pid = lsb(x[8:12])
    it.append((*cells(b, 8, 8), "PID %s 0x%02X|%s" % (PID.get(pid, "?"), lsb(x[8:16]), PID.get(pid, "?"))))
    pay, good = [], lsb(x[12:16]) == pid ^ 15
    if pid & 3 == 1 and len(b) >= 32:
        c = 31
        for q in x[16:27]:
            c = c >> 1 ^ (0x14 if (c ^ q) & 1 else 0)
        good &= (c ^ 31) == lsb(x[27:32])
        if pid == 5:
            it.append((*cells(b, 16, 11), "frame %d" % lsb(x[16:27])))
        else:
            it += [(*cells(b, 16, 7), "address 0x%02X|0x%02X" % ((lsb(x[16:23]),) * 2)), (*cells(b, 23, 4), "endpoint %d|EP%d" % ((lsb(x[23:27]),) * 2))]
        it.append((*cells(b, 27, 5), "CRC-5 0x%02X|CRC-5" % lsb(x[27:32])))
    elif pid & 3 == 3 and len(b) >= 32:
        n = (len(b) - 32) // 8
        pay = [lsb(x[16 + 8 * k:24 + 8 * k]) for k in range(n)]
        it += [(*cells(b, 16 + 8 * k, 8), hx(y)) for k, y in enumerate(pay)]
        cr = lsb(x[16 + 8 * n:32 + 8 * n])
        good &= crc16(pay) ^ 0xFFFF == cr
        it.append((*cells(b, 16 + 8 * n, 16), "CRC-16 0x%04X" % cr))
    it.append((e0, e1, "EOP"))
    return it, raw, pid, pay, good


@d("usb-.*")
def _(v, o, sid):
    pk = [(p, usbi(p)) for p in usbpk(v)]
    want = {"in": (9,), "out": (1,), "setup": (13,)}.get(sid.split("-")[-1], (9, 1, 13))
    ks = [k for k, (_, q) in enumerate(pk[:-2]) if q[2] in want and pk[k + 1][1][2] & 3 == 3 and pk[k + 2][1][2] in (2, 10, 14)]
    if not ks:
        p, q = next((p, q) for p, q in pk if q[2] == 13)
        low = [w for w in v.lows("uio5") if w[1] <= p[0] and w[1] - w[0] > 1000][-1]
        D_ = D().add("USB", [(low[0], low[1], "bus reset, both lines low")] + q[0]).bits("bits", q[1])
        return D_.ok("PID and CRC-5", q[4]).span(low[0], p[3], 48)
    k = next((k for k in ks if pk[k + 1][1][3]), ks[0])
    D_, tx = D(), pk[k:k + 3]
    D_.add("USB", sum((q[0] for _, q in tx), [])).bits("bits", sum((q[1] for _, q in tx), []))
    D_.vals = [tx[1][1][3]]
    D_.usb = [q[2] for _, q in tx]
    return D_.ok("PID and CRC of the 3 packets", all(q[4] for _, q in tx)).span(tx[0][0][0], tx[2][0][3], 48)


# ---- Manchester family
def near(e, t, tol):
    k = bisect.bisect_left(e, t)
    c = [x for x in e[max(0, k - 1):k + 1] if abs(x - t) <= tol]
    return min(c, key=lambda x: abs(x - t)) if c else None


def mids(v, s, t, bit, tol=.3, most=10 ** 9):
    # mid-bit edges, one per bit, from the first one at t
    e, out = v.edges(s), [t]
    while len(out) < most:
        t = near(e, t + bit, tol * bit)
        if t is None:
            break
        out.append(t)
    return out


def man(v, s, t, bit, one="r", **kw):
    # Manchester bits as cells; one = the mid-bit edge of a 1
    return [(m - bit / 2, m + bit / 2, int(v.at(s, m) == (one == "r"))) for m in mids(v, s, t, bit, **kw)]


def bytesof(b, i, n, order=lsb, name=None):
    out, vals = [], []
    for k in range(n):
        x = order([c[2] for c in b[i + 8 * k:i + 8 * k + 8]])
        out.append((*cells(b, i + 8 * k, 8), (name and name(k, x)) or hx(x)))
        vals.append(x)
    return out, vals


def enet(v, s, bit, a, most):
    # 10BASE-T: 1 = low then high in the second half; preamble 1010.., SFD 10101011, bytes LSB first
    e = v.edges(s, "b", a)
    b = man(v, s, e[0], bit, most=80)                                             # aligned on the first edge = mid-bit of the first 1?
    for t in e[:3]:
        b = man(v, s, t, bit, most=90)
        x = [q[2] for q in b]
        k = next((k for k in range(1, len(x)) if x[k] == x[k - 1] == 1), None)
        if k is not None and k >= 20 and all(x[i] != x[i - 1] for i in range(1, k)):
            b = man(v, s, t, bit, most=k + 1 + 8 * most)
            return b, k + 1
    raise ValueError("no preamble")


def mac(vs):
    return ":".join("%02X" % x for x in vs)


def efields(b, k, n):
    # items after the SFD at bit k: destination, source, type, first bytes
    x = [lsb([c[2] for c in b[k + 8 * i:k + 8 * i + 8]]) for i in range(n)]
    it = [(b[max(0, k - 64)][0], b[k - 9][1], "preamble"), (*cells(b, k - 8, 8), "SFD 0xD5|SFD")]
    for i in range(n):
        f = "destination" if i < 6 else "source" if i < 12 else "type" if i < 14 else "data"
        it.append((*cells(b, k + 8 * i, 8), "%s 0x%02X|0x%02X" % (f, x[i], x[i])))
    return it, x


@d("eth-tx-.*", "arp-udp-tx", "eth-rx")
def _(v, o, sid):
    hz = num(o, "CLK_HZ", 20000000) if sid != "eth-rx" else 40000000
    s, bit = ("uio2" if sid == "eth-rx" else "uio0"), hz / 10e6
    e = v.edges(s)
    bs = [b for b in bursts(e, 20 * bit) if len(b) > 100]
    for b0 in bs:
        b, k = enet(v, s, bit, b0[0], 22)
        if len(b) >= k + 8 * 22:
            break
    it, x = efields(b, k, 22)
    D_ = D().add("frame", it).bits("bits", b)
    D_.vals, D_.minpx = [x], 8 if bit > 2 else 12
    D_.note = "preamble, SFD and the first 22 bytes"
    return D_.span(b[max(0, k - 64)][0], b[k + 175][1], 12)


@d("eth-nlp")
def _(v, o, sid):
    a, b = v.lows("uio0", lv=1)[0]
    D_ = D().add("TXP", [(a, b, "normal link pulse, %d clocks|NLP" % (b - a))])
    return D_.span(a, b, 60)


def flp(v, s):
    r = v.edges(s, "r")
    b = next(b for b in bursts(r, 9000) if len(b) >= 17)
    gap = min(y - x for x, y in zip(b, b[1:]))
    tp = gap if any(abs(y - x - 2 * gap) < gap / 3 for x, y in zip(b, b[1:])) else gap
    pos = [round((t - b[0]) / tp) for t in b]
    word = sum(1 << k for k in range(16) if 2 * k + 1 in pos)
    it = [(b[0] + 2 * k * tp - tp / 2, b[0] + 2 * k * tp + tp / 2, "clock %d|C" % (k + 1)) for k in range(17)]
    it += [(b[0] + (2 * k + 1) * tp - tp / 2, b[0] + (2 * k + 1) * tp + tp / 2, "D%d = %d|%d" % (k, word >> k & 1, word >> k & 1)) for k in range(16)]
    D_ = D().add("word", [(b[0] - tp / 2, b[0] + 32.5 * tp, "fast link pulse burst, link code word 0x%04X (D0 first)" % word)]).add("pulses", sorted(it))
    D_.vals = [[word & 255, word >> 8]]
    D_.zoomat = [t for t in b[:4]]
    return D_.ok("17 clock pulses", all(2 * k in pos for k in range(17))).span(b[0] - tp / 2, b[-1] + tp / 2, 500)


@d("eth-flp")
def _(v, o, sid):
    return flp(v, "uio0")


@d("eth-lp-rx")
def _(v, o, sid):
    return flp(v, "uio2")


@d("mii-tx")
def _(v, o, sid):
    a, b = v.lows("uio6", lv=1)[0]
    r, D_ = [t for t in v.edges("uio7", "r") if a < t], D()
    per = r[1] - r[0]
    n = [(t - per / 2, t + per / 2, sum(v.at("uio%d" % k, t - 1) << k for k in range(4))) for t in r if t < b]
    k = next(k for k in range(1, len(n)) if n[k][2] == 13 and n[k - 1][2] == 5)
    by = [(n[i][0], n[i + 1][1], n[i][2] | n[i + 1][2] << 4) for i in range(k + 1, len(n) - 1, 2)][:22]
    it = [(n[0][0], n[k - 2][1], "preamble"), (n[k - 1][0], n[k][1], "SFD 0xD5|SFD")]
    for i, (x, y, val) in enumerate(by):
        it.append((x, y, "%s 0x%02X|0x%02X" % ("destination" if i < 6 else "source" if i < 12 else "type" if i < 14 else "data", val, val)))
    D_.add("frame", it).bits("nibble", [(x, y, "%X" % z) for x, y, z in n if y <= it[-1][1] + 1])
    D_.cells = [(x, y, z & 1) for x, y, z in n]
    D_.vals = [[z for _, _, z in by]]
    D_.note = "preamble, SFD and the first %d bytes" % len(by)
    return D_.span(a, it[-1][1], per)


def link(v, a=None):
    # the host link itself: 8N1, 4 clocks per bit; -> [(frame, byte)]
    return uart(v, "ui3", 4, a=a), uart(v, "uo4", 4, a=a)


def boot(v):
    # the host link from reset to the first traffic: -> (characters on H_RX, on H_TX, [(from, to, name of the operation)])
    # 16 clocks per bit after reset, 4 after the write to LINK
    i, q = uart(v, "ui3", 16, a=0), uart(v, "uo4", 16, a=0)
    reg = {1: "LINK"}
    sw = next(i[k + 4]["end"] for k in range(len(i) - 4) if [f["val"] for f in i[k:k + 3]] == [0x1B, 0x72, 1])
    lv = i[[f["end"] for f in i].index(sw) - 1]["val"]
    if lv != 2:
        raise SystemExit("LINK = %d" % lv)
    i = [f for f in i if f["end"] <= sw] + uart(v, "ui3", 4, a=sw)
    q = [f for f in q if f["t"] < sw] + uart(v, "uo4", 4, a=sw)
    ops, k, inrow = [], 0, []
    while k < len(i) - 1 and i[k]["t"] < v.run + 10:
        x = i[k + 1]["val"]
        if i[k]["val"] != 0x1B and ops[-1][2].startswith("SEL"):                   # data for the selected engine
            inrow.append((i[k]["t"], i[k]["end"], "data 0x%02X|0x%02X" % (i[k]["val"], i[k]["val"])))
            k += 1
            continue
        if i[k]["val"] != 0x1B:
            raise SystemExit("host link: 0x%02X where ESC was expected at clock %d" % (i[k]["val"], i[k]["t"]))
        n = {0x70: 3, 0x71: 3, 0x72: 3, 0x73: 1}.get(x, 2 if x & 0xF0 == 0x60 else 0)
        g = [f["val"] for f in i[k + 2:k + 2 + n]]
        if x == 0x70:
            n += 2 * (g[2] + 1)
            name = "WRMEM: write %d words from address %d" % (g[2] + 1, g[0] | g[1] << 8)
        elif x == 0x72:
            name = "WRREG: register %s = 0x%04X" % (reg.get(g[0], "0x%02X" % g[0]), g[1] | g[2] << 8)
        elif x == 0x71:
            name = "RDMEM: read %d words from address %d" % (g[2] + 1, g[0] | g[1] << 8)
        elif x == 0x73:
            name = "RDREG: read register 0x%02X" % g[0]
        elif x == 0x74:
            name = "SYNC"
        elif x & 0xF0 == 0x60:
            name = "EXEC engine %d: 0x%04X" % (x & 15, g[0] | g[1] << 8)
        else:
            m = " ".join(str(e) for e in range(4) if x >> e & 1)
            name = "SEL engine %d" % x if x < 4 else "literal 0x1B" if x == 0x1B else {0x20: "STOP engine %s", 0x30: "RUN engine %s", 0x50: "RST engine %s"}[x & 0xF0] % m
        ops.append((i[k]["t"], i[k + 1 + n]["end"], name))
        inrow += [(i[k]["t"], i[k]["end"], "ESC 0x1B|ESC"), (i[k + 1]["t"], i[k + 1]["end"], "0x%02X %s|0x%02X" % (x, name.split(":")[0], x))]
        inrow += [(f["t"], f["end"], "0x%02X" % f["val"]) for f in i[k + 2:k + 2 + n]]
        k += 2 + n
    inrow += [(f["t"], f["end"], "0x%02X" % f["val"]) for f in i[k:] if not f["brk"]]
    return inrow, [(f["t"], f["end"], "0x%02X" % f["val"]) for f in q if not f["brk"]], ops


@d("crc32")
def _(v, o, sid):
    # ESC, engine number, length (2 bytes), the message; the reply comes as ESC, engine number, 4 bytes
    i, q = link(v, 1)
    k = max([k for k, f in enumerate(i[:-1]) if f["t"] < v.run + 10 and not f["brk"] and f["val"] == 0x1B and i[k + 1].get("val") == 0x31] + [-1])
    i = i[k + 2:]                                                                  # after ESC RUN
    if k < 0 or len(i) < 8 or not q:
        return None
    x = [f["val"] for f in i]
    n, k, msg = x[2] | x[3] << 8, 4, []
    while len(msg) < n and k < len(x):
        k += x[k] == 0x1B
        msg.append(x[k])
        k += 1
    q = [f for f in q if f["t"] > i[k - 1]["t"]]
    y, j = [f["val"] for f in q], 2
    rep = []
    while len(rep) < 4:
        j += y[j] == 0x1B
        rep.append(y[j])
        j += 1
    D_ = D()
    nm = {0: "ESC 0x1B|ESC", 1: "engine 0", 2: "length low: %d|n" % x[2], 3: "length high: %d|n" % x[3]}
    udec(D_, v, "H_RX", "ui3", i[:k], lambda a, z: nm.get(a, "message byte 0x%02X|0x%02X" % (z, z)), bits=False)
    udec(D_, v, "H_TX", "uo4", q[:j], lambda a, z: {0: "ESC 0x1B|ESC", 1: "engine 0"}.get(a, "CRC-32 byte 0x%02X|0x%02X" % (z, z)), bits=False)
    D_.cells, D_.vals = uitems(i[4:5])[1], []
    c = zlib.crc32(bytes(msg))
    D_.ok("CRC-32", rep in [list((c ^ m).to_bytes(4, e)) for m in (0, 0xFFFFFFFF) for e in ("little", "big")])
    D_.note = "message of %d bytes and its CRC-32" % n
    return D_.span(i[0]["t"], q[j - 1]["end"], 24)


def mdiof(v, r, mdio="uio5"):
    # 64 clocks: preamble, start, opcode, PHY, register, turnaround, data
    x = [v.at(mdio, t - 1) for t in r]
    per = r[1] - r[0]
    c = [(t - per / 2, t + per / 2, y) for t, y in zip(r, x)]
    st, op, phy, reg, data = msb(x[32:34]), msb(x[34:36]), msb(x[36:41]), msb(x[41:46]), msb(x[48:64])
    opn = {(1, 1): "write", (1, 2): "read", (0, 0): "address", (0, 1): "write", (0, 3): "read", (0, 2): "read, then next address"}.get((st, op), "?")
    it = [(*cells(c, 0, 32), "preamble, 32 ones|preamble"), (*cells(c, 32, 2), "start %d%d|ST" % (st >> 1, st & 1)), (*cells(c, 34, 2), "%s %d%d|%s" % (opn, op >> 1, op & 1, opn[0].upper())),
          (*cells(c, 36, 5), "PHY 0x%02X" % phy if st else "port 0x%02X" % phy), (*cells(c, 41, 5), "register 0x%02X|0x%02X" % (reg, reg) if st else "device 0x%02X|0x%02X" % (reg, reg)),
          (*cells(c, 46, 2), "turnaround|TA"), (*cells(c, 48, 16), ("data 0x%04X" if st or op else "address 0x%04X") % data)]
    return it, c, data, all(x[:32])


@d("mdio-.*")
def _(v, o, sid):
    r, D_ = v.edges("uio4", "r"), D()
    n = 128 if "c45" in sid else 64
    for k in range(0, len(r) - n + 1, 64):
        a = mdiof(v, r[k:k + 64])
        b = mdiof(v, r[k + 64:k + 128]) if n == 128 else None
        if a[3] and (not b or b[3]):
            break
    D_.add("MDIO", a[0] + (b[0] if b else [])).bits("bits", a[1] + (b[1] if b else []))
    D_.vals = [[a[2] & 255, a[2] >> 8]] + ([[b[2] & 255, b[2] >> 8]] if b else [])
    D_.z0 = r[k + 32]
    return D_.span(D_.cells[0][0], D_.cells[-1][1], 24)


# ---- CAN
def crcn(bits, w, poly, c=0):
    for b in bits:
        c = (c << 1 & (1 << w) - 1) ^ (poly if (c >> (w - 1) ^ b) & 1 else 0)
    return c


def canf(v, s, bit, a, fast=None):
    # one classic frame from its SOF: (items, raw cells, id, data, crc right, acknowledged)
    raw, last, n, i = runs(v, s, bit, a, min(a + 160 * bit, v.end)), 1, 0, 0
    b, stuffed = [], []
    for c in raw:
        if n == 5 and len(b) < 10 ** 6:
            stuffed.append(c)
            if c[2] == last:
                break
            last, n = c[2], 1
            continue
        n = n + 1 if c[2] == last else 1
        last = c[2]
        b.append(c)
    x = [c[2] for c in b]
    it = [(*cells(b, 0, 1), "SOF|S")]
    ident = msb(x[1:12])
    if x[13]:
        ident = ident << 18 | msb(x[14:32])
        it += [(*cells(b, 1, 11), "identifier 28..18"), (*cells(b, 12, 1), "SRR|r"), (*cells(b, 13, 1), "IDE|I"), (*cells(b, 14, 18), "identifier 17..0, ID 0x%08X" % ident), (*cells(b, 32, 1), "RTR|R")]
        k, rtr = 33, x[32]
    else:
        it += [(*cells(b, 1, 11), "identifier 0x%03X" % ident), (*cells(b, 12, 1), "RTR|R"), (*cells(b, 13, 1), "IDE|I")]
        k, rtr = 14, x[12]
    fd = x[k] if not x[13] else x[k]
    if fd:
        return dict(fd=True, it=it + [(*cells(b, k, 1), "FDF|F")], b=b, k=k, id=ident, raw=raw)
    it.append((*cells(b, k, 2 if x[13] else 1), "r"))
    k += 2 if x[13] else 1
    dlc = msb(x[k:k + 4])
    it.append((*cells(b, k, 4), "DLC %d" % dlc))
    k += 4
    nb = 0 if rtr else min(dlc, 8)
    data = [msb(x[k + 8 * j:k + 8 * j + 8]) for j in range(nb)]
    it += [(*cells(b, k + 8 * j, 8), hx(y)) for j, y in enumerate(data)]
    k += 8 * nb
    if len(x) < k + 15:
        return None
    crc = msb(x[k:k + 15])
    good = crcn(x[:k], 15, 0x4599) == crc
    it.append((*cells(b, k, 15), "CRC-15 0x%04X" % crc))
    t = b[k + 14][1]                                                              # a stuff bit may follow the last CRC bit
    n, lv = 0, None
    seen = [c for c in raw if c[1] <= t + 1]
    for c in seen[::-1]:
        if lv is None or c[2] == lv:
            n, lv = n + 1, c[2]
        else:
            break
    tail = [c for c in raw if c[0] >= t - 1][1 if n >= 5 else 0:]
    t = tail[0][0]
    ack = tail[1][2] == 0
    it += [(t, t + bit, "CRC delimiter|d"), (t + bit, t + 2 * bit, "ACK|A" if ack else "no ACK|N"), (t + 2 * bit, t + 3 * bit, "ACK delimiter|d"), (t + 3 * bit, t + 10 * bit, "end of frame|EOF")]
    return dict(fd=False, it=it, raw=[c for c in raw if c[0] < t + 9.9 * bit], id=ident, data=data, good=good, ack=ack, a=a, b=t + 10 * bit)


def sofs(v, s, bit):
    e = v.edges(s)
    return [t for k, t in enumerate(e) if not v.at(s, t) and (k == 0 or t - e[k - 1] > 9.5 * bit)]


@d("can-fd-listen")
def _(v, o, sid):
    # FD frame sent by the partner with the BRS bit set and all bits at the nominal rate
    bit, s = 100, "uio4"
    a = sofs(v, s, bit)[0]
    f = canf(v, s, bit, a)
    b, k = f["b"], f["k"]
    x = [c[2] for c in b]
    dlc = msb(x[k + 4:k + 8])
    n = (0, 1, 2, 3, 4, 5, 6, 7, 8, 12, 16, 20, 24, 32, 48, 64)[dlc]
    it, val = bytesof(b, k + 8, n, msb)
    raw = [c for c in f["raw"] if c[0] > b[k + 7 + 8 * n][1] - 1]                    # fixed stuff bits from here: one before every 4 bits
    w = 17 if n <= 16 else 21
    q = [c for j, c in enumerate(raw) if j % 5][:4 + w]
    y = [c[2] for c in q]
    z = [c for c in raw if c[0] >= q[-1][1] - 1]
    items = f["it"] + [(*cells(b, k + 1, 1), "res|r"), (*cells(b, k + 2, 1), "BRS|B"), (*cells(b, k + 3, 1), "ESI|E"), (*cells(b, k + 4, 4), "DLC %d" % dlc)] + it
    items += [(q[0][0], q[3][1], "stuff count"), (q[4][0], q[-1][1], "CRC-%d 0x%05X" % (w, msb(y[4:]))), (*cells(z, 0, 1), "CRC delimiter|d"),
              (*cells(z, 1, 1), "no ACK|N" if z[1][2] else "ACK|A"), (*cells(z, 2, 1), "ACK delimiter|d"), (z[3][0], z[3][0] + 7 * bit, "end of frame|EOF")]
    body = [c[2] for c in f["raw"] if c[1] <= b[k + 7 + 8 * n][1] + 1]
    D_ = D().add("CAN FD", items).bits("bits", [c for c in f["raw"] if c[1] <= z[3][0] + 7 * bit + 1])
    D_.vals = [val]
    c = crcn(body + y[:4], w, 0x1685B & (1 << w) - 1 if w == 17 else 0x102899, 1 << w - 1)
    c0 = crcn(body + y[:4], w, 0x1685B & (1 << w) - 1 if w == 17 else 0x102899, 0)
    return D_.ok("CRC-17", msb(y[4:]) in (c, c0)).span(a, z[3][0] + 7 * bit, bit)


@d("can-.*", "fault-can")
def _(v, o, sid):
    bit, s = num(o, "BIT", 100), "ui6" if num(o, "XCVR") else "uio4"
    for a in sofs(v, s, bit):
        f = canf(v, s, bit, a)
        if f and not f["fd"] and f["data"] and (not f["good"] if sid == "fault-can" else f["good"] and f["ack"]):
            break
    else:
        return None
    D_ = D().add("CAN", f["it"]).bits("bits", f["raw"])
    D_.vals = [f["data"]]
    if sid == "fault-can":                                                         # a data or CRC bit is flipped: the partner answers with an error frame
        k = next(j for j, q in enumerate(f["it"]) if q[2].startswith("CRC-15"))
        t = f["it"][k][1]
        e = next(z for z in v.edges(s, "r", t + 2 * bit) if z - max(x for x in v.edges(s, "f") if x < z) >= 5.5 * bit)
        D_.rows = [("CAN", f["it"][:k] + [(*f["it"][k][:2], f["it"][k][2] + ", wrong (injected fault)"), (t, t + bit, "delimiter|d"), (max(x for x in v.edges(s, "f") if x < e), e, "error flag")]), ("bits", [(a, b, str(y)) for a, b, y in f["raw"] if b <= t + bit + 1])]
        return D_.ok("fault seen", not f["good"]).span(f["a"], e, bit)
    return D_.ok("CRC-15", f["good"]).ok("ACK", f["ack"]).span(f["a"], f["b"], bit)


# ---- debug ports
TAP = {"TLR": ("RTI", "TLR"), "RTI": ("RTI", "SelDR"), "SelDR": ("CapDR", "SelIR"), "CapDR": ("ShDR", "Ex1DR"), "ShDR": ("ShDR", "Ex1DR"), "Ex1DR": ("PauDR", "UpdDR"),
       "PauDR": ("PauDR", "Ex2DR"), "Ex2DR": ("ShDR", "UpdDR"), "UpdDR": ("RTI", "SelDR"), "SelIR": ("CapIR", "TLR"), "CapIR": ("ShIR", "Ex1IR"), "ShIR": ("ShIR", "Ex1IR"),
       "Ex1IR": ("PauIR", "UpdIR"), "PauIR": ("PauIR", "Ex2IR"), "Ex2IR": ("ShIR", "UpdIR"), "UpdIR": ("RTI", "SelDR")}
TAPN = {"TLR": "Test-Logic-Reset", "RTI": "Run-Test/Idle", "Sel": "Select-", "Cap": "Capture-", "Sh": "Shift-", "Ex1": "Exit1-", "Pau": "Pause-", "Ex2": "Exit2-", "Upd": "Update-"}


@d("jtag-.*")
def _(v, o, sid):
    r = v.edges("uio3", "r")
    f = v.edges("uio3", "f")
    st, seq, ones = None, [], 0
    for t in r:
        m = v.at("uio0", t - 1)
        ones = ones + 1 if m else 0
        st = "TLR" if ones >= 5 else st                                            # five clocks with TMS high reset the TAP
        a = next((x for x in f[::-1] if x < t), t - 4)
        seq.append((t, a, next((x for x in f if x > t), t + 4), st, m))
        st = TAP[st][m] if st else None
    # the state a clock edge finds the TAP in; first scan of at least 4 bits, from its Select to its Update
    k0 = next(k for k in range(1, len(seq)) if seq[k][3] in ("ShDR", "ShIR") and all(q[3] == seq[k][3] for q in seq[k:k + 4]))
    ir = seq[k0][3]
    k1 = next(k for k in range(k0, len(seq)) if seq[k][3] != ir)
    a0 = max(0, k0 - 3 - (ir == "ShIR"))
    b0 = min(len(seq) - 1, k1 + 1)
    w = seq[a0:b0 + 1]
    items, cur = [], None
    full = lambda s: next(n + s[len(p):] if p in ("Sel", "Cap", "Sh", "Ex1", "Pau", "Ex2", "Upd") else n for p, n in TAPN.items() if s.startswith(p))   # noqa: E731
    for t, a, b, s, m in w:
        if cur and cur[2] == s:
            cur[1] = b
        else:
            cur = [a, b, s]
            items.append(cur)
    D_ = D().add("TAP state", [(a, b, "%s|%s" % (full(s), s)) for a, b, s in items])
    sh = seq[k0:k1]
    for l, p in (("TDI", "uio1"), ("TDO", "uio2")):
        x = [v.at(p, t - 1) for t, *_ in sh]
        D_.add(l, [(sh[0][1], sh[-1][2], "%d bits, first bit = bit 0: 0x%X" % (len(sh), lsb(x)))])
        D_.bits("bits", [(q[1], q[2], y) for q, y in zip(sh, x)])
        D_.vals.append([lsb(x[j:j + 8]) for j in range(0, len(x) - 8, 8)])
    D_.z0 = sh[0][1]
    return D_.span(w[0][1], w[-1][2], 24)


@d("swd-.*")
def _(v, o, sid, ck="uio3", io="uio1"):
    r, f = v.edges(ck, "r"), v.edges(ck, "f")
    x = [v.at(io, t - 1) for t in r]
    cell = lambda k: (r[k] - (r[k] - r[k - 1]) / 2, r[k] + (r[k + 1] - r[k]) / 2 if k + 1 < len(r) and r[k + 1] - r[k] < 400 else r[k] + 8)   # noqa: E731
    k, ones, best, ready = 0, 0, None, False
    while k < len(x) - 44:
        ones = ones + 1 if x[k] else 0
        ready = ready or ones >= 40
        q = x[k:k + 8]
        if ready and x[k] and not x[k - 1] and q[6] == 0 and q[7] == 1 and sum(q[1:5]) % 2 == q[5]:
            ack = lsb(x[k + 9:k + 12])
            rn = q[2]
            if ack == 1:
                d0 = k + 12 + (0 if rn else 1)
                data, par = lsb(x[d0:d0 + 32]), x[d0 + 32]
                if bin(data).count("1") % 2 == par:
                    best = best or (k, d0, data, rn)
                    if (rn, ) == (1, ) or True:
                        break
        k += 1
    if not best:
        return None
    k, d0, data, rn = best
    r = r + [2 * r[-1] - r[-2]]
    span = lambda a, n: (cell(a)[0], cell(a + n - 1)[1])                           # noqa: E731
    ad = (x[k + 3] | x[k + 4] << 1) << 2
    reg = {(0, 1, 0): "DPIDR", (0, 0, 0): "ABORT", (0, 1, 4): "CTRL/STAT", (0, 0, 4): "CTRL/STAT", (0, 1, 12): "RDBUFF", (0, 0, 8): "SELECT"}.get((x[k + 1], rn, ad), "0x%X" % ad)
    it = [(*span(k, 1), "START|S"), (*span(k + 1, 1), "AP|A" if x[k + 1] else "DP|D"), (*span(k + 2, 1), "read|R" if rn else "write|W"), (*span(k + 3, 2), "A[3:2] = %d|A%d" % (ad >> 2, ad >> 2)),
          (*span(k + 5, 1), "parity|P"), (*span(k + 6, 1), "stop|0"), (*span(k + 7, 1), "park|1"), (*span(k + 8, 1), "turnaround|T"), (*span(k + 9, 3), "ACK OK|OK")]
    if not rn:
        it.append((*span(k + 12, 1), "turnaround|T"))
    it += [(*span(d0, 32), "%s %s 0x%08X (LSB first)" % (reg, "read" if rn else "write", data)), (*span(d0 + 32, 1), "parity|P")]
    D_ = D().add("SWDIO", it).bits("bits", [(*cell(j), x[j]) for j in range(k, d0 + 33)])
    D_.vals = [[data >> s & 255 for s in (0, 8, 16, 24)]]
    D_.ok("request and data parity", True)
    return D_.span(cell(k)[0], cell(d0 + 32)[1], 24)


@d("swo-man.*")
def _(v, o, sid):
    # start bit 1, then bytes LSB first; 1 = high then low (POL = 1: the other way round), idle low
    e, bit, pol = v.edges("ui7"), 50, num(o, "POL")
    b0 = bursts(e, 2.2 * bit)[0]
    t = b0[1] if not pol else b0[0]
    b = man(v, "ui7", t, bit, "r" if pol else "f")
    n = (len(b) - 1) // 8
    it, val = bytesof(b, 1, n)
    D_ = D().add("SWO", [(*cells(b, 0, 1), "START|S")] + it).bits("bits", b[:1 + 8 * n])
    D_.vals = [val]
    return D_.span(b[0][0], b[8 * n][1], bit)


@d("swim-.*")
def _(v, o, sid):
    hs = num(o, "HS")
    lo = [w for w in v.lows("uio4") if w[1] - w[0] < 300]
    lim = 6.25 * (5 if hs else 11)
    b = [(a, None, int(z - a < lim)) for a, z in lo]
    per = 6.25 * (10 if hs else 22)
    b = [(a, b[k + 1][0] if k + 1 < len(b) and b[k + 1][0] - a < 1.7 * per else a + per, x) for k, (a, _, x) in enumerate(b)]
    # frames follow each other: header, 3 or 8 bits, even parity, ACK; the first one after a pause is the 3-bit command
    x = [c[2] for c in b]
    for k0 in [0] + [k for k in range(1, len(b)) if b[k][0] - b[k - 1][0] > 6 * per]:
        q, k, good = [], k0, True
        while k + 6 <= len(b) and len(q) < 20:
            n = 3 if not q else 8
            if k + n + 3 > len(b) or (q and b[k][0] - b[k - 1][0] > 40 * per):
                break
            val, par = msb(x[k + 1:k + 1 + n]), x[k + 1 + n]
            good &= sum(x[k + 1:k + 1 + n]) % 2 == par
            q.append((k, n, val, par, x[k + 2 + n]))
            k += n + 3
        if q and good:
            break
    it = []
    for j, (k, n, val, par, ack) in enumerate(q):
        it += [(*cells(b, k, 1), ("target" if x[k] else "host") + " header|H"), (*cells(b, k + 1, n), "command %s|%d" % ({0: "SRST", 1: "ROTF", 2: "WOTF"}.get(val, "?") + " (%d)" % val, val) if n == 3 else hx(val)),
               (*cells(b, k + 1 + n, 1), "parity|P"), (*cells(b, k + 2 + n, 1), "ACK|A" if ack else "NACK|N")]
    D_ = D().add("SWIM", it).bits("bits", b[q[0][0]:q[-1][0] + q[-1][1] + 3])
    D_.vals = [[w[2] for w in q if not x[w[0]]], [w[2] for w in q if x[w[0]]]]
    return D_.ok("parity", good).span(it[0][0], it[-1][1], per)


@d("ps2-.*")
def _(v, o, sid, clk="uio6", dat="uio5"):
    # device to host: 11 clocks, data stable at the clock fall; host to device: data changes after the fall, read at the rise, then ACK
    f, r = v.edges(clk, "f"), v.edges(clk, "r")
    per = sorted(b - a for a, b in zip(f, f[1:]))[len(f) // 2 - 1]
    todev = sid == "ps2-host"
    for i in range(len(f) - 10):
        b = f[i:i + 11]
        if max(y - x for x, y in zip(b, b[1:])) > 1.3 * per:
            continue
        lv = [v.at(dat, t + 1) for t in b] if not todev else [v.at(dat, r[bisect.bisect_right(r, t)] - 1) for t in b]
        x = lv if not todev else [0] + lv
        if x[0] == 0 and sum(x[1:10]) % 2 == 1 and x[10] == 1 and (not todev or (x[11] == 0 and v.at(dat, b[0] - 1) == 0)):
            break
    else:
        return None
    c = [(t - per / 2, t + per / 2, y) for t, y in zip(b, x)] if not todev else [(b[0] - per, b[0], 0)] + [(t, t + per, y) for t, y in zip(b, lv)]
    val = lsb(x[1:9])
    it = [(*cells(c, 0, 1), "START|S"), (*cells(c, 1, 8), "0x%02X, LSB first|0x%02X" % (val, val)), (*cells(c, 9, 1), "parity|P"), (*cells(c, 10, 1), "STOP")]
    if todev:
        it.append((*cells(c, 11, 1), "ACK by the device|ACK"))
    D_ = D().add("DATA", it).bits("bits", c)
    D_.vals = [[val]]
    D_.ok("start 0, odd parity, stop 1", True)
    return D_.span(c[0][0], c[-1][1], per / 2)


@d("manch-.*")
def _(v, o, sid):
    # 1 = low then high (inv: the other way round), MSB first; 0x55 0x55 = preamble, 0xD5 = delimiter
    s = "uo3" if len(v.edges("uo3")) > 4 else "ui4"
    e, bit = v.edges(s), 50
    for t in e[:3]:
        b = man(v, s, t, bit, "f" if "inv" in sid else "r")
        x = "".join(str(c[2]) for c in b)
        k = x.find("11010101")
        if k >= 0 and (k >= 8 or len(b) > 20) and set(x[:k][i:i + 2] for i in range(0, k - 1, 1)) <= {"01", "10"}:
            break
    k0 = k % 8
    n = (len(b) - k0) // 8
    it, val = bytesof(b, k0, n, msb, lambda i, y: "preamble 0x55|0x55" if y == 0x55 and i * 8 + k0 < k else "delimiter 0xD5|0xD5" if i * 8 + k0 == k else None)
    D_ = D().add("line", it).bits("bits", b[k0:k0 + 8 * n])
    D_.vals = [val[(k - k0) // 8 + 1:]]
    return D_.span(b[k0][0], b[k0 + 8 * n - 1][1], bit)


def dmbits(v, s, t0, bit, one):
    # differential Manchester: the mid-bit edge is always there; an edge at the bit's start = 0 (ONE = 0) or 1 (ONE = 1)
    e = v.edges(s)
    return [(m - bit / 2, m + bit / 2, int((near(e, m - bit / 2, bit / 5) is not None) == bool(one))) for m in mids(v, s, t0, bit, tol=.2)]


@d("dman-.*")
def _(v, o, sid):
    s, bit, one = "uo6" if "-tx-" in sid else "ui6", 50, num(o, "ONE")
    for b0 in bursts(v.edges(s), 1.6 * bit):
        for t in b0[:2]:
            b = dmbits(v, s, t, bit, one)
            if (len(b) - 1) % 8 == 0 and len(b) >= 9 and b[0][2] == 1 - 0 * one or len(b) >= 9 and (len(b) - 1) % 8 == 0:
                n = (len(b) - 1) // 8
                it, val = bytesof(b, 1, n)
                D_ = D().add("LINE", [(*cells(b, 0, 1), "START|S")] + it).bits("bits", b)
                D_.vals = [val]
                return D_.span(b[0][0], b[-1][1], bit)


@d("psi5-.*")
def _(v, o, sid):
    # two start bits 0, 10 data bits LSB first, even parity; 0 = low then high, 1 = high then low
    bit, s = 50e6 / num(o, "BAUD", 125000), "uo6" if "-tx-" in sid else "ui6"
    e = v.edges(s)
    for q in bursts(e, 1.02 * bit):                                                # a frame with data other than 0
        b = man(v, s, q[0], bit, "f", most=13)
        if len(b) == 13 and any(c[2] for c in b[2:12]):
            break
    val = lsb([c[2] for c in b[2:12]])
    D_ = D().add("DATA", [(*cells(b, 0, 2), "start bits 00|S"), (*cells(b, 2, 10), "10 data bits, LSB first: 0x%03X" % val), (*cells(b, 12, 1), "parity|P")]).bits("bits", b)
    D_.vals = [[val & 255, (val >> 8 | b[12][2] << 2)]]
    a = b[0][0]
    if num(o, "SYNC"):
        y = [t for t in v.lows("ui6", lv=1) if t[0] < a][-1]
        D_.add("SYNC", [(y[0], y[1], "sync pulse|sync")])
        a = y[0]
    return D_.ok("start bits, even parity", b[0][2] == b[1][2] == 0 and sum(c[2] for c in b[2:13]) % 2 == 0).span(a, b[-1][1], bit)


# ---- pulse lengths
def us(t, hz=50e6):
    x = t / hz * 1e6
    return "%.3g us" % x if x < 1000 else "%.4g ms" % (x / 1000)


@d("meter-.*", "freq")
def _(v, o, sid):
    e = v.edges("ui0")
    n = 13 if sid == "freq" else 7
    e = e[:n + 1]
    it = [(a, b, "%s %d clocks|%d" % ("high" if v.at("ui0", a) else "low", b - a, b - a)) for a, b in zip(e, e[1:])]
    D_ = D().add("IN", it)
    if sid == "meter-pre0":                                                        # host record: low phase, then the high phase after it
        j = next(j for j in range(3) if not v.at("ui0", e[j]))
        D_.forms = [[(e[j + 1] - e[j] + m) >> n & 255 for n in (0, 8)] for m in (0, -1, 1)]
    if sid == "freq":
        r = v.edges("ui0", "r")[:7]
        D_.add("period", [(a, b, "%d clocks = %.4g kHz" % (b - a, 5e4 / (b - a))) for a, b in zip(r, r[1:])])
    return D_.span(e[0], e[-1])


@d("nec-rx", "ir-rx-nec")
def _(v, o, sid):
    s = "!ui0" if sid == "nec-rx" else "!ui6"
    m = v.lows(s, lv=1)
    f = [t for t, _ in m] + [m[-1][1]]
    b = [(m[k][0], f[k + 1], int(m[k + 1][0] - m[k][1] > 50000)) for k in range(1, 33)]
    it, val = bytesof(b, 0, 4, name=lambda k, x: "%s 0x%02X" % (("address", "address inverted", "command", "command inverted")[k], x))
    D_ = D().add("NEC", [(m[0][0], m[0][1], "leader mark 9 ms|leader"), (m[0][1], m[1][0], "space 4.5 ms|space")] + it + [(m[33][0], m[33][1], "stop")]).bits("bits", b)
    D_.vals = [val]
    return D_.ok("command and its inverse", val[2] ^ val[3] == 255).span(m[0][0], m[33][1])


@d("ir-tx-.*")
def _(v, o, sid):
    c = 50e6 / num(o, "CARRIER")
    b = bursts(v.edges("uo6", "r"), 1.6 * c)
    D_, it, k = D(), [], []
    for i, x in enumerate(b[:12]):
        if i and x[0] - b[i - 1][-1] > 2.5e6 / 5 * 3:
            break
        z = x[-1] + c
        it.append((x[0], z, "mark %d carrier pulses|%d" % (len(x), len(x))))
        k.append(len(x))
        if i + 1 < len(b):
            it.append((z, b[i + 1][0], "space %.4g us|space" % ((b[i + 1][0] - z) / 50)))
    if it[-1][2].startswith("space"):
        it.pop()
    D_.add("IR", it)
    D_.zoomat = b[0][:3]
    D_.vals = [[k[0] & 255, k[0] >> 8]]
    return D_.span(it[0][0], it[-1][1])


@d("ir-rx-rc5", "ir-rx-rc6", "ir-rx-sony")
def _(v, o, sid):
    s, D_ = "!ui6", D()
    m = v.lows(s, lv=1)
    if sid.endswith("sony"):
        b = [(m[k][1], m[k + 1][1], int(m[k + 1][1] - m[k + 1][0] > 45000)) for k in range(12)]
        cmd, ad = lsb([c[2] for c in b[:7]]), lsb([c[2] for c in b[7:12]])
        D_.add("SIRC", [(m[0][0], m[0][1], "start mark 2.4 ms|start"), (*cells(b, 0, 7), "command 0x%02X" % cmd), (*cells(b, 7, 5), "address 0x%02X" % ad)]).bits("bits", b)
        D_.ir = (ad, cmd)
        return D_.span(m[0][0], b[-1][1])
    if sid.endswith("rc5"):
        bit = 50 * 1778
        b = man(v, s, m[0][0], bit, "r", most=14)                                 # 1 = space then mark
        x = [c[2] for c in b]
        D_.add("RC5", [(*cells(b, 0, 2), "start bits 11|S"), (*cells(b, 2, 1), "toggle %d|T" % x[2]), (*cells(b, 3, 5), "address 0x%02X" % msb(x[3:8])), (*cells(b, 8, 6), "command 0x%02X" % msb(x[8:14]))])
        D_.ir = (msb(x[3:8]), msb(x[8:14]))
        return D_.bits("bits", b).span(b[0][0], b[-1][1])
    u = 50 * 444.44
    t0 = m[1][0]                                                                  # leader 6 + 2 units, then start 1, mode, trailer (double), 16 bits
    w = [2] * 4 + [4] + [2] * 16
    b, t = [], t0
    for n in w:
        b.append((t, t + n * u, v.at(s, int(t + n * u / 4))))                     # 1 = mark then space
        t += n * u
    x = [c[2] for c in b]
    D_.add("RC6", [(m[0][0], m[0][1], "leader mark|leader"), (m[0][1], t0, "space"), (*cells(b, 0, 1), "start|S"), (*cells(b, 1, 3), "mode %d|m" % msb(x[1:4])), (*cells(b, 4, 1), "toggle %d|T" % x[4]),
                   (*cells(b, 5, 8), "address 0x%02X" % msb(x[5:13])), (*cells(b, 13, 8), "command 0x%02X" % msb(x[13:21]))])
    D_.ir = (msb(x[5:13]), msb(x[13:21]))
    return D_.bits("bits", b).span(m[0][0], b[-1][1])


@d("ws2812", "sk6812")
def _(v, o, sid):
    w = v.lows("uo2", lv=1)
    q = 32 if sid == "sk6812" else 24
    bit = min(b[0] - a[0] for a, b in zip(w, w[1:]))
    g = bursts([a for a, _ in w], 1.6 * bit)[0]
    w = w[:len(g)]
    mid = (min(b - a for a, b in w) + max(b - a for a, b in w)) / 2
    b = [(a, w[k + 1][0] if k + 1 < len(w) else a + bit, int(z - a > mid)) for k, (a, z) in enumerate(w)]
    it, val = bytesof(b, 0, len(b) // 8, msb, lambda k, x: "LED %d %s 0x%02X|0x%02X" % (k // (q // 8) + 1, ("green", "red", "blue", "white")[k % (q // 8)], x, x))
    D_ = D().add("DOUT", it).bits("bits", b)
    D_.vals = [val]
    return D_.span(b[0][0], b[-1][1], 100)


@d("apa102")
def _(v, o, sid):
    r, f = v.edges("uo6", "r"), v.edges("uo6", "f")
    c = [(f[k - 1] if k else r[0] - 6, f[k], v.at("uo7", r[k] - 1)) for k in range(32 * 4)]
    it, val = bytesof(c, 4 * 8, 12, msb, lambda k, x: "LED %d %s 0x%02X|0x%02X" % (k // 4 + 1, ("brightness", "blue", "green", "red")[k % 4], x, x))
    D_ = D().add("DI", [(*cells(c, 0, 32), "start frame, 32 zeros")] + it).bits("bits", c)
    D_.vals = [[val[k ^ 1] for k in range(12)]]
    D_.z0 = c[32][0]
    D_.note = "start frame and the first 3 of 300 LEDs"
    return D_.ok("start frame", not any(x[2] for x in c[:32])).span(c[0][0], c[-1][1], 24)


@d("dshot.*")
def _(v, o, sid):
    bit = 50e6 / (num(o, "RATE") * 1000)
    w = v.lows("uo6", lv=1)
    for k in range(0, len(w) - 15, 16):                                           # the first frame with a throttle value
        b = [(a, a + bit, int(z - a > bit * .56)) for a, z in w[k:k + 16]]
        x = msb([c[2] for c in b])
        if x >> 5:
            break
    D_ = D().add("ESC", [(*cells(b, 0, 11), "throttle %d" % (x >> 5)), (*cells(b, 11, 1), "telemetry %d|T" % (x >> 4 & 1)), (*cells(b, 12, 4), "CRC 0x%X" % (x & 15))]).bits("bits", b)
    y = x >> 4
    D_.vals = [[x & 0xF0, x >> 8]]
    return D_.ok("DShot CRC", (y ^ y >> 4 ^ y >> 8) & 15 == x & 15).span(b[0][0], b[-1][1], bit)


@d("pwm-50k", "servo", "ppm")
def _(v, o, sid):
    w, D_ = v.lows("uo6", lv=1), D()
    r = [a for a, _ in w]
    if sid == "ppm":
        ch = [(a, b) for a, b in zip(r, r[1:])]
        k0 = next((k + 1 for k, (a, b) in enumerate(ch) if b - a > 150000), 0) if len(r) > 10 else 0
        it = []
        for a, b in ch[k0 if len(ch) - k0 >= 8 else 0:]:
            it.append((a, b, "channel %d: %d us" % (len(it) + 1, (b - a) // 50) if b - a < 150000 else "sync gap %s" % us(b - a)))
            if b - a >= 150000:
                break
        D_.add("PPM", it)
        D_.ppm = [(b - a) // 50 for a, b, _ in it]
        return D_.span(it[0][0], it[-1][1])
    k = next((k for k in range(len(w) - 1) if w[k][1] - w[k][0] > 0), 0)
    a, z, n = w[k][0], w[k][1], r[k + 1]
    D_.add("PWM", [(a, z, "high %s (%d clocks)|high" % (us(z - a), z - a)), (z, n, "low %s (%d clocks)|low" % (us(n - z), n - z))])
    D_.add("period", [(a, n, "%s = %d clocks" % (us(n - a), n - a))])
    return D_.span(a, n)


@d("quad-dec", "quad-gen")
def _(v, o, sid):
    a, b = ("ui5", "ui6") if sid == "quad-dec" else ("uo6", "uo7")
    e = sorted(set(v.edges(a) + v.edges(b)))[:12]
    it, n = [], 0
    code = lambda t: v.at(a, t) * 2 + (v.at(a, t) ^ v.at(b, t))                     # noqa: E731
    for k, t in enumerate(e):
        n += {3: 1, 1: -1}.get((code(t) - code(t - 1)) % 4, 0)
        it.append((t, e[k + 1] if k + 1 < len(e) else t + (t - e[k - 1]), "A=%d B=%d, count %+d|%+d" % (v.at(a, t), v.at(b, t), n, n)))
    return D().add("steps", it).span(e[0], it[-1][1])


@d("stepdir-.*")
def _(v, o, sid):
    w = v.lows("uo6", lv=1)
    dr = [t for t in v.edges("uo7") if t > w[0][0]]
    w = [x for x in w if not dr or x[0] < dr[0]]
    per = w[1][0] - w[0][0]
    D_ = D().add("move", [(a, w[k + 1][0] if k + 1 < len(w) else a + per, "step %d, %s|%d" % (k + 1, "forward" if v.at("uo7", a) else "reverse", k + 1)) for k, (a, _) in enumerate(w)])
    return D_.span(w[0][0], w[-1][0] + per)


@d("hcsr04", "hcsr04-dev")
def _(v, o, sid):
    t, e = ("uo6", "ui6") if sid == "hcsr04" else ("ui5", "uo7")
    a = v.lows(t, lv=1)[0]
    b = next(w for w in v.lows(e, lv=1) if w[0] > a[0])
    D_ = D().add("TRIG", [(a[0], a[1], "trigger %s|T" % us(a[1] - a[0]))]).add("ECHO", [(b[0], b[1], "echo %s = %.1f cm at 58 us per cm" % (us(b[1] - b[0]), (b[1] - b[0]) / 50 / 58))])
    D_.echo = (b[1] - b[0]) / 50
    return D_.span(a[0], b[1])


# ---- sensors
@d("onewire-.*")
def _(v, o, sid):
    p, k = ("uio7" if "dev" in sid else "uio4"), .1 if sid == "onewire-od" else 1
    lo = v.lows(p)
    i0 = next(i for i, (a, b) in enumerate(lo) if (67 if k < 1 else 400) * 50 < b - a < (90 if k < 1 else 1000) * 50)
    rest = lo[i0 + 1:]
    it = [(lo[i0][0], lo[i0][1], "reset"), (rest[0][0], rest[0][1], "presence")]
    sl = []
    for a, b in rest[1:]:
        if b - a > 200 * 50 * k:
            break
        sl.append((a, b))
    per = 75 * 50 * k
    b = [(a, min(sl[j + 1][0], a + 2 * per) if j + 1 < len(sl) else a + per, int(z - a < 15 * 50 * k)) for j, (a, z) in enumerate(sl)]
    n = min(len(b) // 8, 11)
    rom = {0xCC: "skip ROM", 0x33: "read ROM", 0x44: "convert", 0xBE: "read scratchpad", 0x55: "match ROM", 0xF0: "search ROM", 0x3C: "overdrive skip", 0x4E: "write scratchpad"}
    seen = []

    def name(j, x):
        first = j == 0 or (j == 1 and seen[0] in (0xCC, 0x3C)) or (j == 9 and seen[0] == 0x55)
        seen.append(x)
        return "command 0x%02X: %s|0x%02X" % (x, rom[x], x) if first and x in rom else None
    i2, val = bytesof(b, 0, n, name=name)
    D_ = D().add("DQ", it + i2).bits("bits", b[:8 * n])
    D_.vals = [val[1:9] if val[:1] == [0x33] else val]
    return D_.span(it[0][0], i2[-1][1] if i2 else it[1][1])


@d("dht22", "dht22-dev")
def _(v, o, sid):
    p = "uio7" if "dev" in sid else "uio4"
    lo = v.lows(p)
    i = next(i for i, (a, b) in enumerate(lo) if b - a > 700 * 50)
    st, an, q = lo[i], lo[i + 1], lo[i + 2:i + 43]
    b = [(q[k][0], q[k + 1][0], int(q[k + 1][0] - q[k][1] > 50 * 50)) for k in range(40)]
    x = [msb([c[2] for c in b[8 * j:8 * j + 8]]) for j in range(5)]
    t = (x[2] & 127) << 8 | x[3]
    D_ = D().add("DATA", [(st[0], st[1], "start, host low|start"), (an[0], q[0][0], "answer"), (*cells(b, 0, 16), "humidity 0x%02X%02X" % (x[0], x[1]) + (" = %.1f %%" % ((x[0] << 8 | x[1]) / 10) if x[0] < 4 else "")),
                          (*cells(b, 16, 16), "temperature 0x%02X%02X = %.1f C" % (x[2], x[3], (-t if x[2] >> 7 else t) / 10)), (*cells(b, 32, 8), "checksum 0x%02X" % x[4])]).bits("bits", b)
    D_.vals = [x]
    return D_.ok("checksum", sum(x[:4]) & 255 == x[4]).span(st[0], q[40][1])


@d("hx711", "hx711-dev")
def _(v, o, sid):
    c, p = ("uo6", "ui6") if sid == "hx711" else ("ui5", "uo7")
    b0 = next(b for b in bursts(v.edges(c, "r"), 400 if sid == "hx711" else 2000) if len(b) >= 25)
    f = v.edges(c, "f")
    b = [(t, b0[k + 1] if k + 1 < len(b0) else t + (t - b0[k - 1]), v.at(p, f[bisect.bisect_right(f, t)] - 1)) for k, t in enumerate(b0)]
    x = msb([q[2] for q in b[:24]])
    D_ = D().add("DOUT", [(*cells(b, 0, 24), "24 bits, MSB first: 0x%06X = %d" % (x, x - (x >> 23 << 24))), (*cells(b, 24, len(b) - 24), "%d gain clock%s|gain" % (len(b) - 24, "s" * (len(b) > 25)))]).bits("bits", b)
    D_.vals = [[x >> 16, x >> 8 & 255, x & 255]]
    return D_.span(b[0][0], b[-1][1])


@d("ssi-enc-ctrl", "ssi-enc-dev")
def _(v, o, sid):
    c, p = ("uo6", "ui6") if sid.endswith("ctrl") else ("ui5", "uo7")
    r, f = v.edges(c, "r"), v.edges(c, "f")
    q = [b for b in bursts(r, 6 * min(y - x for x, y in zip(r, r[1:]))) if len(b) > 4]
    b0 = next((b for b in q if 2 < sum(v.at(p, t - 1) for t in b[1:]) < len(b) - 3), q[0])
    f0 = [t for t in f if t < b0[0]][-1]
    b = []
    for k, t in enumerate(b0[:-1]):                                               # each rise puts the next bit out, read before the next rise
        b.append((t, b0[k + 1], v.at(p, b0[k + 1] - 1)))
    x = [q[2] for q in b]
    D_ = D().add("SLO", [(f0, b0[0], "latch"), (*cells(b, 0, len(b)), "%d bits, MSB first: 0x%X" % (len(b), msb(x)))]).bits("bits", b)
    if sid.endswith("ctrl"):
        D_.vals = [[msb(x) >> 8, msb(x) & 255]] if len(b) <= 16 else []
    else:
        D_.vals = [[msb((x + [0] * 8)[j:j + 8]) for j in range(0, len(x), 8)]]
    return D_.span(f0, b0[-1])


def sentcrc(n):
    c = 5
    tab = [0, 13, 7, 10, 14, 3, 9, 4, 1, 12, 6, 11, 15, 2, 8, 5]
    for x in list(n) + [0]:
        c = tab[c] ^ x
    return c


@d("sent-.*")
def _(v, o, sid):
    tick = 50 * num(o, "TICK_NS") / 1000
    f = v.edges("uo6" if "-tx-" in sid else "ui6", "f")
    n = [round((b - a) / tick) for a, b in zip(f, f[1:])]
    for k in range(len(n)):
        if n[k] != 56:
            continue
        m = next((j for j in range(k + 1, len(n)) if not 12 <= n[j] <= 27), len(n)) - k - 1
        x = [y - 12 for y in n[k + 1:k + 1 + min(m, 8)]]
        while len(x) > 4 and sentcrc(x[1:-1]) != x[-1]:
            x.pop()
        if len(x) >= 4 and sentcrc(x[1:-1]) == x[-1]:
            break
    m = len(x)
    it = [(f[k], f[k + 1], "sync, 56 ticks|sync")]
    b = []
    for j, y in enumerate(x):
        a, z = f[k + 1 + j], f[k + 2 + j]
        it.append((a, z, "%s: %d ticks = 0x%X|0x%X" % ("status" if j == 0 else "CRC" if j == m - 1 else "nibble %d" % j, y + 12, y, y)))
        b.append((a, z, "%X" % y))
    D_ = D().add("SENT", it)
    D_.zoomat = f[k:k + 3]
    D_.vals = [x[:-1]]
    return D_.ok("CRC-4", sentcrc(x[1:-1]) == x[-1]).span(it[0][0], it[-1][1])


@d("wiegand-.*")
def _(v, o, sid):
    a, b = ("uo6", "uo7") if "tx" in sid else ("ui5", "ui6")
    e = sorted([(t, 0) for t in v.edges(a, "f")] + [(t, 1) for t in v.edges(b, "f")])[:26]
    per = e[1][0] - e[0][0]
    c = [(t - per * .1, t + per * .9, x) for t, x in e]
    x = [y for _, y in e]
    D_ = D().add("frame", [(*cells(c, 0, 1), "parity|P"), (*cells(c, 1, 8), "facility %d (0x%02X)" % (msb(x[1:9]), msb(x[1:9]))), (*cells(c, 9, 16), "card %d (0x%04X)" % ((msb(x[9:25]),) * 2)), (*cells(c, 25, 1), "parity|P")]).bits("bits", c)
    w = msb(x) << 6
    D_.vals = [[w >> 24, w >> 16 & 255, w >> 8 & 255]]
    return D_.ok("even and odd parity", sum(x[:13]) % 2 == 0 and sum(x[13:]) % 2 == 1).span(c[0][0], c[-1][1])


# ---- other buses
@d("dali", "dali-gear")
def _(v, o, sid):
    te = 50 * 416.667
    s = "ui6" if sid == "dali" else "ui5"
    bs = [b for b in bursts(v.edges(s), 2.6 * te) if len(b) > 4]
    ow = "uo7" if sid == "dali-gear" else None
    D_, it, bc = D(), [], []
    x = man(v, s, bs[0][0] + te, 2 * te, "r", tol=.2, most=17)
    x[0] = (bs[0][0], x[0][1], x[0][2])
    y = [c[2] for c in x]
    it = [(*cells(x, 0, 1), "START|S"), (*cells(x, 1, 8), "address 0x%02X" % msb(y[1:9])), (*cells(x, 9, 8), "command 0x%02X" % msb(y[9:17]))]
    fw = [msb(y[9:17]), msb(y[1:9])]
    bc = x
    q = s
    if ow and v.edges(ow):
        q, bs = ow, [bs[0]] + [b for b in bursts(v.edges(ow), 2.6 * te) if len(b) > 4]
    if len(bs) > 1:
        z = man(v, q, bs[1][0] + te, 2 * te, "r", tol=.2, most=9)
        y = [c[2] for c in z]
        if len(z) == 9 and bs[1][0] - bs[0][-1] < 30 * te:
            it += [(*cells(z, 0, 1), "START|S"), (*cells(z, 1, 8), "answer 0x%02X" % msb(y[1:9]))]
            bc = x + z
            D_.vals.append([msb(y[1:9])])
    D_.vals.append(fw)
    return D_.add("DALI", it).bits("bits", bc).span(bc[0][0], bc[-1][1] + 2 * te, 2 * te)


@d("cec-.*")
def _(v, o, sid):
    p = "uio4" if "init" in sid else "uio7"
    lo = v.lows(p)
    i = next(i for i, (a, b) in enumerate(lo) if b - a > 3.3 * 50000)
    b = [(lo[k][0], min(lo[k + 1][0] if k + 1 < len(lo) else 1e12, lo[k][0] + 2.6 * 50000), int(lo[k][1] - lo[k][0] < 1.05 * 50000)) for k in range(i + 1, len(lo))]
    it, bc, val, k = [(lo[i][0], b[0][0], "start bit|start")], [], [], 0
    while k + 10 <= len(b):
        x = [c[2] for c in b[k:k + 10]]
        y = msb(x[:8])
        it += [(*cells(b, k, 8), "header 0x%02X: from %d to %d" % (y, y >> 4, y & 15) if k == 0 else ("opcode 0x%02X" if k == 10 else "0x%02X") % y), (*cells(b, k + 8, 1), "EOM %d|E" % x[8]), (*cells(b, k + 9, 1), "ACK|A" if not x[9] else "no ACK|N")]
        val.append(y)
        k += 10
        if x[8]:
            break
    D_ = D().add("CEC", it).bits("bits", b[:k])
    D_.vals = [val]
    return D_.span(lo[i][0], b[k - 1][1])


def crcj(bs):
    c = 255
    for x in bs:
        c ^= x
        for _ in range(8):
            c = (c << 1 ^ (0x1D if c & 128 else 0)) & 255
    return c ^ 255


@d("j1850-.*")
def _(v, o, sid):
    vpw, s = "vpw" in sid, "ui6"
    e = v.edges(s)
    g = next(b for b in bursts(e, (240 if vpw else 40) * 50) if len(b) > 16)
    c, x = [], []
    if vpw:
        for a, b in zip(g[1:], g[2:]):
            long = b - a > 96 * 50
            c.append((a, b, int(long) if not v.at(s, a) else int(not long)))
        sof = (g[0], g[1])
    else:
        r = [t for t in g if v.at(s, t)]
        for k, t in enumerate(r[1:], 1):
            z = next(q for q in g if q > t)
            c.append((t, t + 24 * 50, int(z - t < 12 * 50)))
        sof = (r[0], r[1])
    n = len(c) // 8
    it, val = bytesof(c, 0, n, msb, lambda k, y: "CRC-8 0x%02X" % y if k == n - 1 else None)
    D_ = D().add("J1850", [(*sof, "start of frame|SOF")] + it).bits("bits", c[:8 * n])
    D_.vals = [val]
    return D_.ok("CRC-8", crcj(val[:-1]) == val[-1]).span(sof[0], c[8 * n - 1][1])


@d("i2s-.*")
def _(v, o, sid):
    r, f = v.edges("uo6", "r"), v.edges("uo6", "f")
    ws = v.edges("uo7")
    D_ = D()
    first = next((t for t in v.edges("uo3") if t > ws[1]), 0)
    w0 = [t for t in v.edges("uo7", "f") if t <= first][-1]                        # WS low = left word, one bit early
    i = bisect.bisect_right(r, w0) + 1
    c = []
    for t in r[i:i + 32]:
        a = f[bisect.bisect_left(f, t) - 1]
        k = bisect.bisect_right(f, t)
        c.append((t, a, f[k] if k < len(f) else t + (t - a)))
    for l, p in (("SD", "uo3"),) + ((("SDIN", "ui6"),) if num(o, "DUPLEX") else ()):
        b = [(a, z, v.at(p, t - 1)) for t, a, z in c]
        x = [msb([q[2] for q in b[:16]]), msb([q[2] for q in b[16:]])]
        D_.add(l, [(*cells(b, 0, 16), "left 0x%04X" % x[0]), (*cells(b, 16, 16), "right 0x%04X" % x[1])]).bits("bits", b)
        D_.vals.append(bysplit(x, 16))
    return D_.span(w0, c[-1][2], 24)


@d("tdm")
def _(v, o, sid):
    r, f = v.edges("uo6", "r"), v.edges("uo6", "f")
    first = v.edges("uo3")[0]
    fs = [t for t in v.edges("uo7", "r") if t <= first + 200][-1]
    i = bisect.bisect_right(r, fs) + 1
    b = [(f[bisect.bisect_left(f, t) - 1], f[bisect.bisect_right(f, t)], v.at("uo3", t - 1)) for t in r[i:i + 128]]
    x = [msb([q[2] for q in b[16 * k:16 * k + 16]]) for k in range(8)]
    D_ = D().add("SD", [(*cells(b, 16 * k, 16), "slot %d: 0x%04X" % (k + 1, y)) for k, y in enumerate(x)]).bits("bits", b)
    D_.vals = [bysplit(x, 16)]
    return D_.span(fs, b[-1][1], 48)


def bmc(v, s, t, bit, most=10 ** 9):
    # biphase mark: an edge at every bit start, one more in the middle of a 1
    e, out = v.edges(s), []
    while len(out) < most:
        n = near(e, t + bit, bit * .22)
        m = near(e, t + bit / 2, bit * .2)
        if n is None:
            if m is not None or len(out) + 1 == most:
                out.append((t, t + bit, int(m is not None)))
            break
        out.append((t, n, int(m is not None)))
        t = n
    return out


@d("spdif-.*")
def _(v, o, sid):
    ui, s = 50e6 / (128 * num(o, "FS", 48000)), "uo6" if "-tx-" in sid else "ui6"
    e = v.edges(s)
    L = [round((b - a) / ui) for a, b in zip(e, e[1:])]
    pre = {(3, 1, 1, 3): "B", (3, 3, 1, 1): "M", (3, 2, 1, 2): "W"}
    st = [k for k in range(len(L) - 4) if tuple(L[k:k + 4]) in pre]
    D_, it, bc = D(), [], []
    k = next((j for j, k in enumerate(st[:-1]) if pre[tuple(L[k:k + 4])] == "B" and pre[tuple(L[st[j + 1]:st[j + 1] + 4])] == "W"), None)
    if k is None:
        k = next(j for j, q in enumerate(st[:-1]) if pre[tuple(L[q:q + 4])] == "M")
    for ch, q in enumerate(st[k:k + 2]):
        p = pre[tuple(L[q:q + 4])]
        b = bmc(v, s, e[q + 4], 2 * ui, 28)
        x = [c[2] for c in b]
        it += [(e[q], e[q + 4], "preamble %s|%s" % (p, p)), (*cells(b, 0, 24), "%s sample 0x%06X, LSB first" % (("left", "right")[ch], lsb(x[:24]))),
               (*cells(b, 24, 1), "V"), (*cells(b, 25, 1), "U"), (*cells(b, 26, 1), "C"), (*cells(b, 27, 1), "P")]
        bc += b
        D_.ok("subframe parity", sum(x) % 2 == 0)
        D_.vals.append([lsb(x[8:16]), lsb(x[16:24])])
    q = [lsb([c[2] for c in bc[28 * j:28 * j + 28]]) for j in (0, 1)]
    D_.forms = [[(y << m) >> n & 255 for n in (0, 8, 16, 24)][:c] for y in q[:1] for m in range(5) for c in (3, 4)] + [[(q[0] >> m) >> n & 255 for n in (0, 8, 16)] for m in range(5)]
    return D_.add("S/PDIF", it).bits("bits", bc).span(it[0][0], it[-1][1], 24)


@d("tm1637")
def _(v, o, sid):
    tr = i2c(v, "uo6", "uio4")
    x = next((x for x in tr if len(x["by"]) >= 3), tr[0])
    k, it, val = 0, [], []
    for a, b, t in x["items"]:
        if isinstance(t, tuple):
            y = lsb([c[2] for c in x["cells"][9 * k:9 * k + 8]])
            t = "command 0x%02X" % y if k == 0 else hx(y)
            val.append(y)
            k += 1
        it.append((a, b, t))
    D_ = D().add("DIO", it).bits("bits", x["cells"])
    D_.vals = [val]
    return D_.span(x["a"], x["b"] + 40, 200)


@d("irig-.*")
def _(v, o, sid):
    s = "uo6" if "tx" in sid else "ui6"
    w = v.lows(s, lv=1)
    it = []
    for k, (a, b) in enumerate(w):
        n = round((b - a) / 50000)
        it.append((a, w[k + 1][0] if k + 1 < len(w) else min(a + 500000, v.end), "%d ms: %s" % (n, {8: "marker", 5: "1", 2: "0"}.get(n, "?"))))
    D_ = D().add("IRIG", it)
    D_.vals = [[round((b - a) / 50000) for a, b in w]]
    D_.zoomat = [w[0][0], w[0][1]]
    return D_.span(it[0][0], it[-1][1])


@d("ltc-.*")
def _(v, o, sid):
    bit = 50e6 / 80 / num(o, "FPS") * (1.001 if num(o, "NTSC") else 1)
    s = "uo6" if "-tx-" in sid else "ui6"
    e = v.edges(s)
    sync = [0, 0, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 0, 1]
    for t in e[:3]:
        b = bmc(v, s, t, bit)
        x = [c[2] for c in b]
        k = next((k for k in range(len(x) - 79) if x[k + 64:k + 80] == sync), None)
        if k is not None:
            break
    b, x = b[k:k + 80], x[k:k + 80]
    g = lambda a, n: lsb(x[a:a + n])                                                # noqa: E731
    hh, mm, ss, ff = g(56, 2) * 10 + g(48, 4), g(40, 3) * 10 + g(32, 4), g(24, 3) * 10 + g(16, 4), g(8, 2) * 10 + g(0, 4)
    it = []
    for i, (n, u, tn) in enumerate((("frames", ff, 2), ("seconds", ss, 3), ("minutes", mm, 3), ("hours", hh, 2))):
        a = 16 * i
        it += [(*cells(b, a, 4), "%s, units %d|%d" % (n, u % 10, u % 10)), (*cells(b, a + 4, 4), "user"), (*cells(b, a + 8, tn), "tens %d|%d" % (u // 10, u // 10)),
               (*cells(b, a + 8 + tn, 4 - tn), ("drop %d, colour %d|flags" % (x[10], x[11])) if i == 0 else "flag|f"), (*cells(b, a + 12, 4), "user")]
    it.append((*cells(b, 64, 16), "sync word"))
    D_ = D().add("timecode", [(b[0][0], b[79][1], "%02d:%02d:%02d%s%02d" % (hh, mm, ss, ";" if x[10] else ":", ff))]).add("fields", it).bits("bits", b)
    D_.vals = [[g(8 * j, 8) for j in range(10)]]
    D_.alts = [D_.vals[0][:8]]
    return D_.span(b[0][0], b[79][1])


@d("spw-.*")
def _(v, o, sid):
    dp, sp = ("uo6", "uo7") if "-tx-" in sid else ("ui6", "ui5")
    e = sorted(v.edges(dp) + v.edges(sp))
    g = next(b for b in bursts(e, 60) if len(b) > 20)
    bit = min(b - a for a, b in zip(g, g[1:]) if b - a > 1) if "25m" not in sid else 2
    if "10m" in sid:
        bit = 5
    b = []
    for k, t in enumerate(g):
        b.append((t, g[k + 1] if k + 1 < len(g) else t + bit, v.at(dp, t)))
    if "-tx-" in sid:                                                             # D moves one clock after S: bits on their own grid
        n = round((g[-1] - g[0]) / bit) + 1
        b = [(g[0] + k * bit, g[0] + (k + 1) * bit, v.at(dp, int(g[0] + k * bit + 1 + (bit > 2)))) for k in range(n)]
    # characters: parity, control flag, 8 data bits or 2 control bits; found from an ESC + FCT (Null)
    x = [c[2] for c in b]

    def walk(k):
        out = []
        while k + 4 <= len(x):
            n = 4 if x[k + 1] else 10
            if k + n > len(x):
                break
            out.append((k, n, x[k + 1], lsb(x[k + 2:k + n]), x[k]))
            k += n
        ok = all((sum(x[a[0] + 2:a[0] + a[1]]) + c[4] + c[2]) % 2 == 1 for a, c in zip(out, out[1:]))
        return out, ok
    best = None
    for k in range(-1, 10):
        if k < 0:
            continue
        w, ok = walk(k)
        if ok and len(w) > 3 and (best is None or k < best[0]):
            best = (k, w)
            break
    if best is None:                                                              # bit 0 of the first character is not on the line
        x.insert(0, 0)
        b.insert(0, (b[0][0] - bit, b[0][0], 0))
        w, ok = walk(0)
        best = (0, w)
    ctl = {0: "FCT", 2: "EOP", 1: "EEP", 3: "ESC"}
    it, val, j = [], [], 0
    w = best[1][:26]
    while j < len(w):
        k, n, c, y, _ = w[j]
        if c and y == 3 and j + 1 < len(w) and w[j + 1][2] and w[j + 1][3] == 0:
            it.append((*cells(b, k, 8), "NULL (ESC, FCT)|NULL"))
            j += 2
            continue
        it.append((*cells(b, k, n), ctl[{0: 0, 1: 1, 2: 2, 3: 3}[y]] if c else hx(y)))
        if not c:
            val.append(y)
        j += 1
    last = w[-1][0] + w[-1][1]
    D_ = D().add("D/S", it).bits("bits", b[w[0][0]:last])
    D_.vals, D_.minpx = [val], 10 if bit < 4 else 0
    D_.forms = [[lsb((x[m:] + [0] * 8)[j:j + 8]) for j in range(0, 64, 8)] for m in range(12)] + [val]
    D_.ok("character parity", walk(best[0])[1])
    if len(best[1]) > len(w):
        D_.note = "first %d characters of the burst" % len(w)
    return D_.span(b[w[0][0]][0], b[last - 1][1], 24)


@d("lpc")
def _(v, o, sid):
    r = v.edges("uio4", "r")
    lf = v.lows("uio5")
    a, z = lf[0]
    per = r[1] - r[0]
    c = [t for t in r if t > a]
    n = [sum(v.at("uio%d" % k, t - 1) << k for k in range(4)) for t in c]
    cell = lambda k, m=1: (c[k] - per * .9, c[k + m - 1] + per * .1)                # noqa: E731
    wr = n[1] >> 1 & 1
    it = [(*cell(0), "START|S"), (*cell(1), "I/O write|W" if wr else "I/O read|R"), (*cell(2, 4), "address 0x%X%X%X%X" % tuple(n[2:6]))]
    k = 6
    D_ = D()
    if wr:
        d_ = n[6] | n[7] << 4
        it.append((*cell(6, 2), "data 0x%02X" % d_))
        k = 8
    it.append((*cell(k, 2), "turnaround|TAR"))
    k += 2
    m = k
    while n[k] in (5, 6, 15) and k < m + 40:
        k += 1
    if k > m:
        it.append((*cell(m, k - m), "%d wait|wait" % (k - m)))
    it.append((*cell(k), "SYNC %s|SYNC" % {0: "ready", 10: "error"}.get(n[k], hex(n[k]))))
    k += 1
    if not wr:
        d_ = n[k] | n[k + 1] << 4
        it.append((*cell(k, 2), "data 0x%02X" % d_))
        k += 2
    it.append((*cell(k, 2), "turnaround|TAR"))
    D_.vals = [[(d_ & 15) << 4 | d_ >> 4]]
    D_.zoomat = None
    return D_.add("LAD", it).bits("nibble", [(*cell(j), "%X" % n[j]) for j in range(k + 2)]).span(a, cell(k + 1)[1], per)


@d("em4100.*")
def _(v, o, sid):
    bit, s = 25600, "uo6"
    e = v.edges(s)
    one = "f" if num(o, "INV") else "r"
    for t in e[:3]:
        b = man(v, s, t, bit, one, tol=.2)
        x = [c[2] for c in b]
        k = next((k for k in range(len(x) - 63) if all(x[k:k + 9]) and x[k + 63] == 0 and all(sum(x[k + 9 + 5 * r:k + 14 + 5 * r]) % 2 == 0 for r in range(10))), None)
        if k is not None:
            break
    b, x = b[k:k + 64], x[k:k + 64]
    q = [msb(x[9 + 5 * r:13 + 5 * r]) for r in range(10)]
    it = [(*cells(b, 0, 9), "header, nine 1s")]
    for r in range(10):
        it += [(*cells(b, 9 + 5 * r, 4), "0x%X" % q[r]), (*cells(b, 13 + 5 * r, 1), "P")]
    it += [(*cells(b, 59, 4), "column parity"), (*cells(b, 63, 1), "stop 0|0")]
    D_ = D().add("ID", [(*cells(b, 9, 50), "0x" + "".join("%X" % y for y in q))]).add("frame", it).bits("bits", b)
    D_.vals = [[q[2 * j] << 4 | q[2 * j + 1] for j in range(5)]]
    return D_.ok("row and column parity", all(sum(x[9 + 5 * r + j] for r in range(11 if j < 4 else 10)) % 2 == 0 for j in range(4))).span(b[0][0], b[63][1])


@d("qi")
def _(v, o, sid):
    g = next(b for b in bursts(v.edges("uo6"), 45000) if len(b) > 30)
    b = bmc(v, "uo6", g[0], 25000)
    x = [c[2] for c in b]
    k = x.index(0)
    it, val, k0 = [(b[0][0], b[k - 1][1], "preamble, %d ones" % k)], [], k
    n = (len(b) - k) // 11
    for j in range(n):
        q = x[k:k + 11]
        y = lsb(q[1:9])
        val.append(y)
        it += [(*cells(b, k, 1), "start|S"), (*cells(b, k + 1, 8), "%s 0x%02X" % ("header" if j == 0 else "checksum" if j == n - 1 else "message", y)), (*cells(b, k + 9, 1), "parity|P"), (*cells(b, k + 10, 1), "stop")]
        k += 11
    c = 0
    for y in val[:-1]:
        c ^= y
    D_ = D().add("Qi", it).bits("bits", b[:k])
    D_.vals = [val]
    return D_.ok("checksum", c == val[-1]).span(b[0][0], b[k - 1][1])


@d("maple")
def _(v, o, sid):
    a, z = v.lows("oe6", lv=1)[0]
    A, B = v.edges("uio6", "b", a, z), v.edges("uio7", "b", a, z)
    fa, fb = [t for t in A if not v.at("uio6", t)], [t for t in B if not v.at("uio7", t)]
    st_end = next(t for t in A if v.at("uio6", t) and t > fa[0] + 20)
    n4 = [t for t in fb if fa[0] < t < st_end]
    ck = sorted([(t, "uio7") for t in fa if t > st_end] + [(t, "uio6") for t in fb if t > st_end])
    # the lines take turns as clock; the first falling edge after the start pattern is SDCKA's
    b, turn = [], "uio7"
    for t, dp in ck:
        if dp == turn:
            b.append((t, v.at(dp, t - 1)))
            turn = "uio6" if turn == "uio7" else "uio7"
    n = len(b) // 8 * 8
    c = [(t - 25, b[k + 1][0] - 25 if k + 1 < n else t + 25, y) for k, (t, y) in enumerate(b[:n])]
    it, val = bytesof(c, 0, n // 8, msb)
    nm = ["words", "from", "to", "command"]
    it = [(p, q, "%s 0x%s" % (nm[k], t[2:]) if k < 4 else ("checksum " + t if k == len(it) - 1 else t)) for k, (p, q, t) in enumerate(it)]
    x = 0
    for y in val:
        x ^= y
    D_ = D().add("frame", [(fa[0], st_end, "start pattern, %d pulses|start" % len(n4))] + it + [(c[-1][1], z, "end pattern|end")]).bits("bits", c)
    D_.vals = [val[:-1]]
    return D_.ok("XOR checksum", x == 0).span(a, z, 50)


# ---- several engines: the parts' own decoders, one window
def join(parts, note=""):
    parts = [p for p in parts if p]
    D_ = D()
    for l, p in parts:
        D_.rows += [(l + " " + a if a != "bits" else a, i) for a, i in p.rows]
        D_.vals += p.vals if p.vals and isinstance(p.vals[0], list) else [p.vals]
        D_.chk += [(l + " " + a, b) for a, b in p.chk]
        D_.cells = D_.cells or p.cells
    D_.win = (min(p.win[0] for _, p in parts), max(p.win[1] for _, p in parts))
    return D_


@d("multi-uart-echo")
def _(v, o, sid):
    D_ = D()
    a, b = uart(v, "ui1", 50)[:1], uart(v, "uo0", 50)[:1]
    udec(D_, v, "RXD", "ui1", a)
    udec(D_, v, "TXD", "uo0", b)
    D_.vals = [[a[0]["val"]]]
    return D_.ok("echo = received", a[0]["val"] == b[0]["val"]).span(a[0]["t"], b[0]["end"], 50)


@d("multi-uart-spi", "multi-uart-mon", "multi-can-uart", "multi-can2b-uart", "multi-listen-uart", "multi-c2-full")
def _(v, o, sid):
    p = []
    if "can" in sid or "listen" in sid:
        c = find("can-listen")(v, {}, sid)
        p.append(("", c))
        lo, hi = c.win
    elif "spi" in sid or "c2" in sid:
        c = spix(v, "uio0")
        p.append(("", c))
        lo, hi = c.win
        if "c2" in sid:
            q = i2cd(D(), i2c(v)[0])
            x = i2c(v)[0]
            q.span(x["a"], x["b"] + 40, 40)
            p.insert(0, ("", q))
            lo, hi = q.win
    else:
        lo, hi = 0, 0
    for l, s in ([("TXD", "uo0"), ("RXD", "ui7")] if "mon" not in sid else [("TXD", "uo0"), ("LINE_B", "ui6")]):
        fr = uart(v, s, 50)
        k = [f for f in fr if lo <= f["t"] and f["end"] <= hi][:40] or fr[:1]
        p.append(("", udec(D(), v, l, s, k).span(k[0]["t"], k[-1]["end"], 50)))
    return join(p)


@d("multi-spi-pair-mon")
def _(v, o, sid):
    return spix(v, "uio0")


@d("multi-i2c-mon", "multi-i2c-pair")
def _(v, o, sid):
    return find("i2c-ctrl-400k")(v, {}, "i2c-ctrl-400k")


@d("multi-meter-freq")
def _(v, o, sid):
    return find("freq")(v, {}, "freq")


@d("multi-jtag-pair")
def _(v, o, sid):
    return find("jtag-tap")(v, {}, sid)


@d("multi-swd-pair")
def _(v, o, sid):
    return find("swd-host")(v, {}, sid)


@d("multi-ps2-pair")
def _(v, o, sid):
    return find("ps2-dev")(v, {}, sid)


@d("multi-mdio-pair")
def _(v, o, sid):
    return find("mdio-ctrl-c22")(v, {}, "c45")


@d("multi-lp-crc")
def _(v, o, sid):
    return flp(v, "uio0")


@d("fault-uart-tx")
def _(v, o, sid):
    # a character with the injected fault next to a good one, as the line reads
    out = uart(v, "uo0", 50)[:2]
    items, c = uitems(out)
    return D().add("TXD", items).bits("bits", c).span(out[0]["t"], out[-1]["end"], 50)


# ---- choice of the recording and check against the host's bytes
def hoststreams(recs):
    # every byte stream the host saw: FIFO bytes of the plain run, raw bytes of both link lines (ESC pairs joined), also every second one
    out = []
    for r in recs:
        by = {}
        for t, w, e, x in r["host"]:
            if not x & 0x100:
                by.setdefault((w, e), []).append(x & 255)
        out += list(by.values())
        if r["link"]:
            for fr in link(V(r), 1):
                b, k, cur, s = [f["val"] for f in fr if not f["brk"]], 0, 0, {}
                raw = []
                while k < len(b):
                    x = b[k]
                    if x == 0x1B and k + 1 < len(b):
                        k += 2
                        if b[k - 1] < 4:
                            cur = b[k - 1]
                        if b[k - 1] != 0x1B:
                            continue
                    else:
                        k += 1
                    s.setdefault(cur, []).append(x)
                    raw.append(x)
                out += list(s.values()) + [raw]
    return out + [s[i::2] for s in out for i in (0, 1)]


def within(vs, streams):
    # as sent, high byte first in each pair, or 24 / 32-bit words in the other order
    if not vs:
        return True
    n = len(vs)
    forms = [vs, vs[::-1]] + ([[y for k in range(0, n, 2) for y in vs[k:k + 2][::-1]]] if n % 2 == 0 else []) + [[y for k in range(0, n, m) for y in vs[k:k + m][::-1]] for m in (3, 4) if n % m == 0] + ([vs[2:] + vs[:2]] if n == 4 else [])
    return any(s[i:i + n] == f for f in forms for s in streams for i in range(len(s) - n + 1))


def decode(recs, o, sid):
    # -> (recording, D, how the values were checked)
    c = []
    for r in recs:
        try:
            q = find(sid)(V(r), o, sid)
        except Exception as x:                                                     # a cut-off recording: the other one is used
            c.append((9, 0, r, None, repr(x)))
            continue
        if q is None:
            c.append((9, 0, r, None, "nothing found"))
            continue
        end = max(b for _, it in q.rows for _, b, _ in it)
        bad = sum(not ok for _, ok in q.chk) + (end > r["end"] + 60)
        c.append((min(bad, 5), sum(len(i) for _, i in q.rows), r, q, ""))
    good = [x for x in c if x[3]]
    if not good:
        raise SystemExit("%s: %s" % (sid, [x[4] for x in c]))
    best = min(good, key=lambda x: x[0])
    if len(good) == 2 and good[0][0] == good[1][0]:
        a, b = good
        best = b if b[1] > a[1] and a[2]["end"] - a[2]["run"] < .97 * (b[2]["end"] - b[2]["run"]) or sid.startswith("spi-word-") else a
    q = best[3]
    vals = q.vals if q.vals and isinstance(q.vals[0], list) else [q.vals]
    vals = [[y for x in vs for y in ([x] if x < 256 else [x & 255, x >> 8])] for vs in vals]
    st = hoststreams(recs)
    q.host = [within(vs, st) for vs in vals if vs]
    if hasattr(q, "alts") and not all(q.host):
        q.host = [within(vs, st) for vs in q.alts if vs]
    if hasattr(q, "forms"):
        q.host = [any(within(f, st) for f in q.forms)]
    q.bad = [n for n, ok in q.chk if not ok]
    return best[2], q
