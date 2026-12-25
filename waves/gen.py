#!/usr/bin/env python3
# usage: gen.py [-j N] [entry slug or scenario id ...]     (JSPE = JS-PE checkout, default ../../JS-PE)
# Waveforms of the gallery: ISS recordings (scripts/power_scn.py record, scripts/cycles.py record) -> decode.py finds one transaction
# and its values -> one VCD per panel -> draw.py -> SVG files in waves/img and waves/waves.json. With arguments: only those SVG files.
import csv, json, math, os, pickle, re, sys
from concurrent.futures import ProcessPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
JSPE = os.path.abspath(os.environ.get("JSPE", os.path.join(HERE, "../../JS-PE")))
sys.path[:0] = [HERE, os.path.join(JSPE, "scripts")]
import cycles, power_scn, scn_load, scn_wave                                       # noqa: E402
import decode as X, draw as D                                                       # noqa: E402
import pads as P                                                                    # noqa: E402

TMP, IMG = os.path.join(HERE, "tmp"), os.path.join(HERE, "img")
ROWS = {r["id"]: r for r in scn_load.rows()}
CYC = {}
for r in csv.DictReader(open(os.path.join(JSPE, "docs/scenarios/cycles.csv"))):
    CYC.setdefault(r["id"], []).append(r)
HOST = [("H_RX", "ui3"), ("H_TX", "uo4"), ("H_RDY", "uo5")]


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
    # over the host link where that run passed, else the run behind docs/timing.md (host bytes by backdoor, link idle)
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


def names(sid, v):
    # pads with a role; a pad that moves after RUN and has none is an error
    role = pad_rows(sid)
    moving = [p for p in ALL if p not in ("ui3", "uo4", "uo5") and len(v.edges(p, "b", v.run + 12)) > 1]
    miss = [p for p in moving if p not in role]
    if miss:
        raise SystemExit("%s: pads without a name: %s" % (sid, miss))
    return [(n, p) for p, n in role.items() if p in moving or len(role) <= 4 or sid == "qspi-read"]


def period_ns(sid):
    return power_scn.period_ps(sid) / 1000.0


def vcd(path, per, sig, a, b, v, clk):
    # the panel's signals from clock a to b, ps resolution; clk only where its edges are drawn
    sig = HOST + sig
    var = ["clk", "rst_n", "ena"] + [n for n, _ in sig]
    code = {n: chr(33 + k) for k, n in enumerate(var)}
    ev = [(a, 0, "ena", 1), (a, 0, "rst_n", int(a > -2)), (a, 0, "clk", 0)] + ([(-2, 1, "rst_n", 1)] if a < -2 else [])
    for n, s in sig:
        ev.append((a, 0, n, {"H_RX": 1, "H_TX": 1}.get(n, 0) if a < 0 and n[:2] == "H_" else v.at(s, max(a, 0))))
        ev += [(t, 1, n, x) for t, x in v.wave(s) if a < t <= b]
    for x, y in clk:
        for t in range(int(x), int(y) + 1):
            ev += [(t, 1, "clk", 1), (t + .5, 1, "clk", 0)]
    ev.sort(key=lambda e: e[:2])
    with open(path, "w") as f:
        f.write("$timescale 1 ps $end\n$comment clock_ps %.4f $end\n$scope module cleo $end\n" % (per * 1000))
        for n in var:
            f.write("$var wire 1 %s %s $end\n" % (code[n], n))
        f.write("$upscope $end\n$enddefinitions $end\n")
        last = None
        for t, _, n, x in ev:
            if t != last:
                f.write("#%d\n" % round(t * per * 1000))
                last = t
            f.write("%d%s\n" % (x, code[n]))


def label(sid):
    s = ROWS[sid]
    m = [c for c in CYC.get(sid, []) if int(c["least"]) > 1]
    rate = ""
    if m:
        a, b = int(m[0]["least"]), int(m[0]["most"])
        rate = "%s %s clocks" % (m[0]["measure"], a if a == b else "%d to %d" % (a, b))
    return ", ".join(x for x in (sid, s["options"].replace(" ", " "), rate, s["clock"] + " clock") if x)


MAXW = 12000


def scale(n, cell):
    # px per clock: 6 or more where that stays under MAXW, else the clock edges at 3 or more, else 40 px per bit
    px = max(6, min(24, 1300 // n), min(24, -(-24 // cell)) if cell else 0)
    if n * px <= MAXW:
        return px
    if n * 6 <= MAXW:
        return MAXW // n
    if n * 3 <= MAXW:
        return MAXW / n
    return max(1400, min(MAXW, 40 * n / cell if cell else 2400)) / n


def zoom(q, v, sig):
    # 2 to 3 bits at 8 px per clock or more; where they are too long, the stretches around the edges
    c = q.cells or []
    k = next((k for k in range(len(c) - 2) if len({str(x[2]) for x in c[k:k + 3]}) > 1 and c[k + 2][1] - c[k][0] < 3.8 * min(x[1] - x[0] for x in c[k:k + 3])), 0)
    at = getattr(q, "zoomat", None)
    if c and at is None:
        c = c[k:k + 3]
        if (c[-1][1] - c[0][0]) * 1.2 * 8 > MAXW:                                  # 3 bits are too wide: 2 with both levels
            j = next((j for j in range(len(q.cells) - 1) if str(q.cells[j][2]) != str(q.cells[j + 1][2])), 0)
            c = q.cells[j:j + 2]
        w = (c[0][1] - c[0][0]) * .1
        a, b = math.floor(max(c[0][0] - w, q.win[0])), math.ceil(min(c[-1][1] + w, q.win[1]))
        b = min(max(b, a + 48), math.ceil(q.win[1]))                               # very short bits: more of them
        if (b - a) * 8 <= MAXW:
            return [(a, b)], max(8, min(24, 1300 // (b - a)))
        at = [c[0][0], c[-1][1]] + sorted(t for _, p in sig for t in v.edges(p, "b", a, b))
    elif at is None:
        at = sorted({t for _, p in sig for t in v.edges(p, "b", *q.win)})[:4]
    out = []
    for t in sorted(set(at))[:14]:
        x, y = math.floor(t) - 30, math.ceil(t) + 34
        if out and x <= out[-1][1] + 20:
            out[-1][1] = y
        else:
            out.append([x, y])
    n = sum(y - x for x, y in out)
    return [tuple(x) for x in out], max(8, min(16, (MAXW - 80 * len(out)) // n))


def draw(name, per, sig, seg, px, v, dec, mhz, uid):
    # one VCD, one SVG; the drawing reads the VCD only
    path = os.path.join(TMP, name + ".vcd")
    vcd(path, per, sig, seg[0][0], seg[-1][1], v, seg if px >= 2.9 else [])
    order = ["clk"] + [n for n, _ in sig] + [n for n, _ in HOST] + ["rst_n", "ena"]
    w, h, rows = D.svg(os.path.join(IMG, name + ".svg"), path, order, dec, seg, px, uid, mhz)
    return dict(file="waves/img/" + name + ".svg", w=w, h=h, rows=rows)


def options(sid):
    return cycles.options(ROWS[sid])


def panel(job):
    kind, sid, e, order = job
    recs, per, mhz = pickle.load(open(os.path.join(TMP, "rec", sid + ".pkl"), "rb")), period_ns(sid), float(ROWS[sid]["clock"].split()[0])
    name = "%s--%s" % (e["slug"], "start-up" if kind == "startup" else sid)
    uid = re.sub(r"[^a-z0-9]", "", name.lower())
    if kind == "startup":
        r = next(r for r in recs if r["link"])
        v = X.V(r)
        run, sig = v.run, names(sid, v)
        hrx, htx, ops = X.boot(v)
        sync = [o for o in ops if o[2] == "SYNC"]
        load = next(o for o in ops if o[2].startswith("WRMEM"))
        a, b = first(v, sig)
        segs = [[-12, sync[0][1] + 8], [sync[1][0] - 20, sync[1][0] + 330], [load[0] - 12, load[0] + 300], [ops[-1][0] - 30, run + 70], [a, min(b, a + 460)]]
        out = [segs[0]]
        for x, y in segs[1:]:
            if x <= out[-1][1] + 40:
                out[-1][1] = max(y, out[-1][1])
            else:
                out.append([x, y])
        ph = [(-12, 0, "reset")] + ops + [(run, max(a, run + 1), "running")] + [(max(a, run + 1), out[-1][1], "first traffic")]
        s = draw(name, per, sig, [tuple(x) for x in out], 6, v, [("phase", ph), ("H_RX decoded", hrx), ("H_TX decoded", htx)], mhz, uid)
        t = "Start-up: %s, %s clock, ISS. Reset, SYNC at 16 clocks per bit, LINK register set, SYNC and program load at 4 clocks per bit, RUN, first traffic. Red lines: time cut out, in clocks"
        return dict(id=sid, title=t % (sid, ROWS[sid]["clock"]), strips=[s])
    r, q = X.decode(recs, options(sid), sid)
    v = X.V(r)
    sig = names(sid, v)
    a, b = q.win
    a, b = max(a, -12), min(b, r["end"] + 200)
    c = sorted(z - y for y, z, _ in q.cells or [])
    cell = c[len(c) // 4] if c else 0
    px = max(scale(b - a, cell), q.minpx if (b - a) * q.minpx <= MAXW else 0)
    seg = [(a, b)]
    dec = [(l if l in ("bits", "nibble", "pulses", "fields", "period", "steps") or l.endswith("decoded") else l + " decoded", it) for l, it in q.rows]
    st = [draw(name, per, sig, seg, px, v, dec, mhz, uid)]
    st[0]["px"] = round(px, 7)
    if px < 6:
        zs, zp = zoom(q, v, sig)
        z = draw(name + "--zoom", per, sig, zs, zp, v, dec, mhz, uid + "z")
        z.update(px=zp, zoom=1, at=[round(zs[0][0] - a), round(zs[-1][1] - a)])
        st.append(z)
    t = e["title"] + ": " + label(sid) + ", ISS" + ("" if r["link"] else ", host bytes by backdoor (host link unused)") + (". " + q.note[0].upper() + q.note[1:] if q.note else "")
    return dict(id=sid, title=t, strips=st, host=bool(q.host) and all(q.host), checks=[n for n, _ in q.chk], win=[a, b], cell=cell)


def first(v, sig):
    # the first traffic: up to 12 edges of the busiest pad
    e = {p: v.edges(p, "b", v.run + 12) for _, p in sig or HOST[:2]}
    b = max(e.values(), key=len)[:12]
    t = min(x[0] for x in e.values() if x)
    m = max(60, (b[-1] - t) // 16)
    return max(v.run - 4, t - m), min(b[-1] + m, v.end)


def cache(sid):
    # the recordings as level changes per pad (tmp/rec)
    out = []
    for rec, link in recording(sid):
        w = {p: rec.wave(p) for p in ALL + ["oe%d" % k for k in range(8)]}
        if link and w["ui3"][0][1] == 0:                                           # the host starts at clock 1, from an idle line
            w["ui3"] = [(0, 1)] + w["ui3"]
        out.append(dict(link=link, run=rec.run, end=rec.end, wave=w, host=[(t + 1, a, b, c) for t, a, b, c in rec.r.get("host") or []], cmds=rec.r.get("cmds") or []))
    pickle.dump(out, open(os.path.join(TMP, "rec", sid + ".pkl"), "wb"))
    return any(r["link"] and r["cmds"] and any(len(X.V(r).edges(p, "b", r["run"] + 12)) > 1 for p in ALL if p not in ("ui3", "uo4", "uo5")) for r in out)


def main():
    a = sys.argv[1:]
    j = int(a.pop(a.index("-j") + 1)) if "-j" in a else 8
    a = [x for x in a if x != "-j"]
    os.makedirs(os.path.join(TMP, "rec"), exist_ok=True)
    os.makedirs(IMG, exist_ok=True)
    es = entries()
    with ProcessPoolExecutor(j) as ex:
        start = dict(zip([i for e in es for i in e["ids"]], ex.map(cache, [i for e in es for i in e["ids"]], chunksize=4)))
        jobs = []
        for e in es:
            s = next((i for i in e["ids"] if start[i]), None)
            jobs += ([("startup", s, e, 0)] if s else []) + [("mode", i, e, 1) for i in e["ids"]]
        done = {}
        for (k, i, e, _), r in zip(jobs, ex.map(panel, [x for x in jobs if not a or x[2]["slug"] in a or x[1] in a], chunksize=4)) if not a else ((x, panel(x)) for x in jobs if x[2]["slug"] in a or x[1] in a):
            done.setdefault(e["slug"], []).append(r)
    if a:
        print(json.dumps([[p["title"], [(s["file"], s["w"], s["h"], s.get("px")) for s in p["strips"]]] for x in done.values() for p in x], indent=0))
        return
    out = []
    for e in es:
        progs = list(dict.fromkeys(p for i in e["ids"] for p in programs(i) if p != "none"))
        out.append(dict(slug=e["slug"], section=e["sec"], title=e["title"], programs=progs, panels=done[e["slug"]]))
    json.dump(out, open(os.path.join(HERE, "waves.json"), "w"), separators=(",", ":"))
    keep = {os.path.basename(s["file"]) for e in out for p in e["panels"] for s in p["strips"]}
    for x in os.listdir(IMG):
        if x not in keep:
            os.remove(os.path.join(IMG, x))
    ps = [p for e in out for p in e["panels"]]
    print("%d panels, %d strips, widest %d px, %d with values equal to host bytes, %.1f MB" % (len(ps), sum(len(p["strips"]) for p in ps), max(s["w"] for p in ps for s in p["strips"]),
                                                                                                 sum(bool(p.get("host")) for p in ps), sum(os.path.getsize(os.path.join(IMG, x)) for x in keep) / 1e6))


if __name__ == "__main__":
    main()
