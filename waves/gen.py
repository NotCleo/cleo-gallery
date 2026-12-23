#!/usr/bin/env python3
# usage: gen.py [-j N] [--reuse] [entry slug ...]     (JSPE = JS-PE checkout, default ../../JS-PE; --reuse: keep the captures in tmp/)
# Waveform images of the gallery: ISS recordings (scripts/power_scn.py record, scripts/cycles.py record) -> one VCD per panel ->
# Surfer on the live display -> one stacked PNG per entry in waves/img and waves/waves.json. Same window and theme for every panel.
import csv, json, os, pickle, re, shutil, statistics, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
JSPE = os.path.abspath(os.environ.get("JSPE", os.path.join(HERE, "../../JS-PE")))
sys.path[:0] = [HERE, os.path.join(JSPE, "scripts")]
import cycles, power_scn, scn_load, scn_wave                                       # noqa: E402
from PIL import Image, ImageDraw, ImageFont                                         # noqa: E402
import pads as P                                                                    # noqa: E402

SURFER = os.environ.get("SURFER", os.path.expanduser("~/.local/bin/surfer"))
TMP, IMG = os.path.join(HERE, "tmp"), os.path.join(HERE, "img")
FONT = subprocess.check_output(["fc-match", "-f", "%{file}", "DejaVu Sans"], text=True)
ROWS = {r["id"]: r for r in scn_load.rows()}
CYC = {}
for r in csv.DictReader(open(os.path.join(JSPE, "docs/scenarios/CYCLES.csv"))):
    CYC.setdefault(r["id"], []).append(r)
HOST = [("H_RX", "ui3"), ("H_TX", "uo4"), ("H_RDY", "uo5")]
MAX_BYTES = 1900000
REUSE = "--reuse" in sys.argv


def programs(sid):
    return [x[:-2] for x in ROWS[sid]["program"].split() if x.endswith(".s")] or ["none"]


def slug(s):
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


def entries():
    out = [dict(sec=s, title=t, progs=p, edges=e, ids=[]) for s, t, p, e in P.ENTRIES]
    out += [dict(sec="Several engines at once", title="Several protocols at once", progs=[], edges=60, ids=[]),
            dict(sec="Several engines at once", title="Fault injection", progs=[], edges=52, ids=[])]
    for i in ROWS:
        if i.startswith(("chip-", "idle-")):
            continue
        k = -2 if i.startswith("multi-") else -1 if i.startswith("fault-") else \
            next(k for k, e in enumerate(out) if programs(i)[0] in e["progs"])
        out[k]["ids"].append(i)
    for e in out:
        e["slug"] = slug(e["title"])
    return out


def pad_rows(sid):
    opt = dict(x.split("=") for x in re.findall(r"\w+=\w+", ROWS[sid]["options"]))
    out = {}
    for p in programs(sid) if programs(sid) != ["none"] else ["eth_rx"]:
        for x in P.PADS[p].split(","):
            if x.strip():
                pad, name = re.sub(r"\{(\w+):(\w+)\}", lambda m: opt.get(m[1], m[2]), x.strip()).split(" ")
                out.setdefault(pad, name)
    out.update(x.strip().split(" ") for x in P.BY_ID.get(sid, "").split(",") if x)
    return out


ALL = ["ui%d" % k for k in range(8)] + ["uo%d" % k for k in range(8)] + ["uio%d" % k for k in range(8)]


def plain_path(sid):
    r = cycles.runs()[sid]
    return cycles.rec_path(r["test"], cycles.digest(scn_load.image(ROWS[sid])), r.get("chip", 0))


def recording(sid):
    # over the host link where that run passed, else the run behind CYCLES.md (host bytes by backdoor, link idle)
    if sid == "eth-rx":
        return [(eth_rx(), True)]
    out = []
    for path, link in ((power_scn.path(power_scn.runs()[sid]), True), (plain_path(sid), False)):
        if os.path.exists(path):
            r = pickle.load(open(path, "rb"))
            if not link or r["ok"]:
                out.append((scn_wave.Rec(r), link))
    return out


def eth_rx(memo=[]):
    # the hardwired receiver has no program: one frame on the ISS, as cycles.eth_rx_rows
    if not memo:
        sys.path[:0] = [os.path.join(JSPE, "sw", "tests"), os.path.join(JSPE, "sw"), os.path.join(JSPE, "host")]
        import eth_rx_stim as K, test_eth_rx_iss as T
        c, h, ring = T.bench()
        line = K.Line(seed=0, start=2000.0, max_len=2 * (ring[1] - 1))
        line.frame(K.arp_request())
        pads = []
        for k, (neg, pos) in enumerate(K.pairs(line.wave())):
            c.step(0x08, pos << 2, neg)
            pads.append((k, 8, 0xFB | pos << 2, c.uo, c.uio_out, c.uio_oe))
        assert T.drain(h, ring) == T.want(line.expected)
        memo.append(scn_wave.Rec(dict(pads=pads, t_run=0, end=len(pads), cmds=[], ok=True)))
    return memo[0]


def names(sid, rec):
    # pads with a role; a pad that moves after RUN and has none is an error
    role = pad_rows(sid)
    moving = [p for p in ALL if p not in ("ui3", "uo4", "uo5") and len(rec.edges(p, t0=rec.run + 12)) > 1]
    miss = [p for p in moving if p not in role]
    if miss:
        raise SystemExit("%s: pads without a name: %s" % (sid, miss))
    return [(n, p) for p, n in role.items() if p in moving or len(role) <= 4]


def window(sid, rec, sig, edges):
    t0 = rec.run + 12
    e = {p: rec.edges(p, t0=t0) for _, p in sig or HOST[:2]}
    busy = max(e.values(), key=len, default=[])
    if not busy:
        return None
    first = min(x[0] for x in e.values() if x)
    b = busy[:edges]
    end = b[-1]
    gaps = [y - x for x, y in zip(b, b[1:])]
    if gaps:                                          # at most 3 bursts
        lim, n = 12 * max(statistics.median(gaps), 1), 0
        for x, y in zip(b, b[1:]):
            n += y - x > lim
            if n == 3:
                end = x
                break
    pad = max(60, (end - first) // 16)
    return max(rec.run - 4, first - pad), min(end + pad, rec.end), 10 ** 9 if len(busy) >= edges or end < busy[-1] else len(busy)


def period_ns(sid):
    return power_scn.period_ps(sid) / 1000.0


def vcd(path, per, sig, segs, rec, notes=None):
    # segs = [(from, to)] clocks after reset, drawn one after the other; a cut of 4 % of the width between them, drawn as undefined
    total = sum(b - a for a, b in segs)
    cut = max(8, total // 22) if len(segs) > 1 else 0
    span = total + cut * (len(segs) - 1)
    unit, div = ("ns", 1.0) if span * per < 1e6 else ("us", 1000.0)
    var = (["phase"] if notes else []) + ["clk", "rst_n", "ena"] + [n for n, _ in HOST] + [n for n, _ in sig]
    code = {n: chr(33 + k) for k, n in enumerate(var)}
    fast = span > 20000
    ev = []

    def put(x, n, v):
        ev.append((round(x * per / div), len(ev), n, v))
    x = 0
    for k, (a, b) in enumerate(segs):
        off = x - a
        for n, s in HOST + sig:
            w = rec.wave(s)
            put(x, n, rec.at(s, a) if a >= 0 else {"H_RX": 1, "H_TX": 1}.get(n, 0) if a < 0 and n[:2] == "H_" else rec.at(s, 0))
            for t, v in w:
                if a < t < b:
                    put(t + off, n, v)
        put(x, "ena", 1)
        put(x, "rst_n", int(a > -2))
        if a < -2:
            put(-2 + off, "rst_n", 1)
        if fast:
            put(x, "clk", "s%g_MHz_(edges_too_close_to_draw)" % round(1000 / per, 3))
        else:
            for t in range(b - a):
                put(x + t, "clk", 1)
                put(x + t + 0.5, "clk", 0)
        for t, s in (notes or []):
            if a <= t < b:
                put(t + off, "phase", "s" + s.replace(" ", "\u00a0"))
        x += b - a
        if k + 1 < len(segs):
            for n in var:
                if n != "phase" and not (fast and n == "clk"):
                    put(x, n, "x")
            put(x, "phase", "scut_%d" % (segs[k + 1][0] - b))
            x += cut
    ev.sort(key=lambda v: (v[0], v[1]))
    with open(path, "w") as f:
        f.write("$timescale 1 %s $end\n$scope module cleo $end\n" % unit)
        for n in var:
            f.write("$var %s 1 %s %s $end\n" % ("string" if n == "phase" or (n == "clk" and fast) else "wire", code[n], n))
        f.write("$upscope $end\n$enddefinitions $end\n")
        last = None
        for t, _, n, v in ev:
            if t != last:
                f.write("#%d\n" % t)
                last = t
            f.write(("%s %s\n" if isinstance(v, str) and v[0] == "s" else "%s%s\n") % (v, code[n]))
        f.write("#%d\n" % round(span * per / div))
    with open(path[:-4] + ".sucl", "w") as f:
        f.write("".join("variable_add cleo.%s\n" % n for n in var) + "zoom_fit\n")
    return len(var)


def shoot(path, cwd, rows):
    # one Surfer window per panel, captured by its id, then ended (only the process started here)
    env = {k: v for k, v in os.environ.items() if k != "WAYLAND_DISPLAY"}
    base, png = os.path.basename(path), path[:-4] + ".png"
    if REUSE and os.path.exists(png):
        return Image.open(png).convert("RGB")
    for wait in (1.6, 3.5, 7):
        with open(path[:-4] + ".log", "w") as log:
            p = subprocess.Popen([SURFER, "-c", path[:-4] + ".sucl", path], cwd=cwd, env=env, stdout=log, stderr=log)
        try:
            wid, t0 = None, time.time()
            while not wid and time.time() - t0 < 12:
                time.sleep(0.2)
                tree = subprocess.run(["xwininfo", "-root", "-tree"], capture_output=True, text=True).stdout
                m = [x.split()[0] for x in tree.splitlines() if "org.surfer" in x and base in x]
                wid = m[0] if m else None
            time.sleep(wait)
            ok = wid and subprocess.run(["import", "-window", wid, png], capture_output=True).returncode == 0
        finally:
            p.terminate()
            p.wait()
        if ok:
            im = Image.open(png).convert("RGB")
            green = sum(1 for q in im.resize((im.width // 3, im.height // 3)).getdata() if q[1] > 120 and q[1] > q[0] + 40)
            if green > 60:
                return im
    raise SystemExit("no picture of " + path)


def crop(im, rows, axis):
    # the empty area under the last row (row pitch 23 at the window's own scale)
    k = im.width / 1500.0
    return im.crop((0, 0, im.width, min(im.height, round(k * (rows * 23 + (30 if axis else 7))))))


def label(sid):
    s = ROWS[sid]
    m = [c for c in CYC.get(sid, []) if int(c["least"]) > 1]
    rate = ""
    if m:
        a, b = int(m[0]["least"]), int(m[0]["most"])
        rate = "%s %s clocks" % (m[0]["measure"], a if a == b else "%d to %d" % (a, b))
    return ", ".join(x for x in (sid, s["options"].replace(" ", " "), rate, s["clock"] + " clock") if x)


def panel(job):
    kind, sid, e, order = job
    recs, per = recording(sid), period_ns(sid)
    name = "%s__%03d_%s" % (e["slug"], order, sid)
    path = os.path.join(TMP, name + ".vcd")
    if kind == "startup":
        rec = next(r for r, link in recs if link)
        cmds, run = [t for t, _ in rec.r["cmds"]], rec.run
        sig = names(sid, rec)
        w = window(sid, rec, sig, 12)
        notes = [(-12, "reset"), (0, "link idle"), (cmds[0] - 40, "SYNC"), (cmds[1] - 40, "load")]
        notes.append((run, "RUN"))
        a, b, c = (-12, 60), (cmds[0] - 60, min(cmds[0] + 700, run - 300)), (run - 260, run + 90)
        segs = [a, b, c]
        if w:
            segs.append((w[0], min(w[1], w[0] + 700)))
            notes.append((w[0] + 1, "first traffic"))
        out = [list(segs[0])]
        for x, y in segs[1:]:
            if x <= out[-1][1] + 40:
                out[-1][1] = max(y, out[-1][1])
            else:
                out.append([x, y])
        n = vcd(path, per, sig, [tuple(x) for x in out], rec, sorted((t, s) for t, s in notes))
        txt = "Start-up and load over the host link at 4 clocks per bit (%s), %s clock, ISS. Red lines: time cut out, in clocks" % (sid, ROWS[sid]["clock"])
        return crop(shoot(path, os.path.join(HERE, "startup"), n), n, False), txt, sid, True
    best = None
    for rec, link in recs:
        sig = names(sid, rec)
        w = window(sid, rec, sig, e["edges"])
        if w and (best is None or w[2] > best[3][2]):
            best = (rec, link, sig, w)
    if best is None:
        raise SystemExit(sid + ": no traffic found")
    rec, link, sig, w = best
    n = vcd(path, per, sig, [w[:2]], rec)
    return crop(shoot(path, HERE, n), n, True), e["title"] + ": " + label(sid) + ", ISS" + ("" if link else ", host bytes by backdoor (host link unused)"), sid, link


def stack(e, done):
    big, small = ImageFont.truetype(FONT, 15), None
    images, cur, size = [], [], 0
    parts = []
    for im, txt, sid, link in done:
        out = Image.new("RGB", (im.width, im.height + 27), "#0d3b5c")
        ImageDraw.Draw(out).text((9, 4), txt, fill="white", font=big)
        out.paste(im, (0, 27))
        parts.append((out, sid))
    for old in os.listdir(IMG):
        if re.fullmatch(re.escape(e["slug"]) + r"(-\d)?\.png", old):
            os.remove(os.path.join(IMG, old))

    def save(ps, path):
        im = Image.new("RGB", (ps[0][0].width, sum(p.height + 6 for p, _ in ps)), "#ffffff")
        y = 0
        for p, _ in ps:
            im.paste(p, (0, y))
            y += p.height + 6
        im.quantize(96, method=Image.Quantize.MAXCOVERAGE, dither=Image.Dither.NONE).save(path, optimize=True)
        return os.path.getsize(path), im.size
    n = max(1, -(-len(parts) // 14))                 # at most 14 panels in one image
    while True:
        k = -(-len(parts) // n)
        chunks = [parts[i:i + k] for i in range(0, len(parts), k)]
        paths = [os.path.join(IMG, e["slug"] + ("-%d" % (i + 1) if len(chunks) > 1 else "") + ".png") for i in range(len(chunks))]
        res = [save(c, p) for c, p in zip(chunks, paths)]
        if max(s for s, _ in res) < MAX_BYTES:
            break
        for p in paths:
            os.remove(p)
        n += 1
    return [dict(file="waves/img/" + os.path.basename(p), w=s[1][0], h=s[1][1], modes=[i for _, i in c]) for p, s, c in zip(paths, res, chunks)]


def main():
    a = sys.argv[1:]
    j = int(a.pop(a.index("-j") + 1)) if "-j" in a else 3
    a = [x for x in a if x not in ("-j", "--reuse")]
    os.makedirs(TMP, exist_ok=True)
    os.makedirs(IMG, exist_ok=True)
    meta = os.path.join(HERE, "waves.json")
    old = {x["slug"]: x for x in json.load(open(meta))} if os.path.exists(meta) else {}
    es = entries()
    for e in es:
        if a and e["slug"] not in a:
            continue
        first = next((i for i in e["ids"] if any(link and r.r["cmds"] and window(i, r, names(i, r), 4) for r, link in recording(i))), None)
        jobs = ([("startup", first, e, 0)] if first else []) + [("mode", i, e, k + 1) for k, i in enumerate(e["ids"])]
        with ThreadPoolExecutor(j) as ex:
            done = list(ex.map(panel, jobs))
        im = stack(e, done)
        progs = list(dict.fromkeys(p for i in e["ids"] for p in programs(i) if p != "none"))
        old[e["slug"]] = dict(slug=e["slug"], section=e["sec"], title=e["title"], programs=progs, images=im, startup=first,
                              modes=[dict(id=i, text=label(i), programs=programs(i)) for i in e["ids"]])
        print("%-40s %3d panels %s" % (e["slug"], len(done), [(x["file"][10:], os.path.getsize(os.path.join(IMG, x["file"][10:])) // 1024) for x in im]), flush=True)
        json.dump([old[x["slug"]] for x in es if x["slug"] in old], open(meta, "w"), indent=1)


main()
