# One waveform panel as SVG, drawn from its VCD in the look of the Surfer viewer (dark, green traces, value boxes, grey ruler).
# seg = [(from, to)] clocks of the VCD, drawn one after the other with a red cut mark between them.
import bisect
from html import escape

NW, RULE, ROW, DEC, CUT = 138, 40, 20, 22, 74              # name column, ruler, signal row, decoded row, cut mark (px)
G, BG, NBG, RED = "#56c126", "#1e1e1e", "#272727", "#e5484d"
CSS = (".w text{font:300 13px WaveUI,'Ubuntu Light',Ubuntu,'DejaVu Sans',sans-serif;fill:#d4d4d4}.w .v{font:12px WaveMono,Hack,'DejaVu Sans Mono',Menlo,Consolas,monospace;fill:#eee}"
       ".w .s{font-size:9.5px}.w .r{font-size:11px;fill:#a8a8a8}.w .c{fill:#ff8f8f;font-size:10.5px}")


def read_vcd(path):
    # -> (ps per clock, {name: [(clock, value)]}); values change on whole or half clocks
    names, out, per, t = {}, {}, None, 0
    for l in open(path):
        w = l.split()
        if not w:
            continue
        if w[0] == "$comment":
            per = float(w[2])
        elif w[0] == "$var":
            names[w[3]] = w[4]
            out[w[4]] = []
        elif l[0] == "#":
            t = round(int(l[1:]) / per * 2) / 2
        elif l[0] in "01":
            out[names[w[0][1:]]].append((t, int(l[0])))
    return per, out


def f(x):
    return ("%.2f" % x).rstrip("0").rstrip(".")


def nice(x):
    k = 1
    while True:
        for m in (1, 2, 5):
            if m * k >= x:
                return m * k
        k *= 10


def svg(path, vcd, order, dec, seg, px, uid, mhz):
    # order = signals from top to bottom, dec = decoded rows [(label, [(from, to, text)])]; returns (width, height, rows for the name column)
    per, sig = read_vcd(vcd)
    ns = per / 1000
    X, x = [], NW
    for a, b in seg:
        X.append((a, b, x))
        x += (b - a) * px + CUT
    W = round(x - CUT + 8)
    rows = [(l, DEC, "d") for l, _ in dec] + [(l, ROW, "s") for l in order]
    H = RULE + sum(h for _, h, _ in rows) + 4
    o = ['<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" viewBox="0 0 %d %d"><style>%s</style>' % (W, H, W, H, CSS),
         '<g class="w"><rect width="%d" height="%d" fill="%s"/>' % (W, H, BG)]
    y = RULE
    for i, (_, h, k) in enumerate(rows):                                           # Surfer tints every second group of three rows
        j = i - len(dec)
        if k == "s" and j // 3 % 2:
            o.append('<rect y="%d" width="%d" height="%d" fill="#2e1e1e"/>' % (y, W, h))
        y += h
    # ruler: time and clock count, both from the start of the panel
    t0 = seg[0][0]
    tc = nice(64 / px)
    tn = nice(96 / px * ns)
    unit, div = ("ns", 1) if (seg[-1][1] - t0) * ns < 2e5 else ("us", 1000) if (seg[-1][1] - t0) * ns < 2e7 else ("ms", 1e6)
    grid, lab = [], []
    for a, b, x in X:
        k = int(-(-(a - t0) // tc))
        while t0 + k * tc <= b:
            q = x + (t0 + k * tc - a) * px
            grid.append("M%s %dV%d" % (f(q), RULE - 5, H))
            if q < x + (b - a) * px - 14:
                lab.append('<text class="r" x="%s" y="32">%d</text>' % (f(q + 3), k * tc))
            k += 1
        k = int(-(-((a - t0) * ns) // tn))
        while t0 + k * tn / ns <= b:
            q = x + (t0 + k * tn / ns - a) * px
            grid.append("M%s 0V6" % f(q))
            if q < x + (b - a) * px - 30:
                lab.append('<text class="r" x="%s" y="15">%s %s</text>' % (f(q + 3), ("%.6g" % (k * tn / div)), unit))
            k += 1
    o.append('<path d="%s" stroke="#4a4a4a" stroke-opacity=".55" fill="none"/>' % "".join(grid))
    o += lab
    y = RULE
    # decoded boxes
    cw = 7.23
    for l, items in dec:
        for a, b, text in items:
            for sa, sb, x in X:
                p, q = max(a, sa), min(b, sb)
                if q <= p:
                    continue
                x0, x1 = x + (p - sa) * px, x + (q - sa) * px
                w = x1 - x0
                s = min(4, w / 4)
                ym, yt, yb = y + DEC / 2, y + 2.5, y + DEC - 2.5
                bad = "error" in text or "wrong" in text or text.startswith(("NACK", "no "))
                full = text.split("|")
                o.append('<path d="M%s %sL%s %sH%sL%s %sL%s %sH%sZ" fill="%s" fill-opacity=".16" stroke="%s"/>' %
                         (f(x0), f(ym), f(x0 + s), f(yt), f(x1 - s), f(x1), f(ym), f(x1 - s), f(yb), f(x0 + s), RED if bad else G, RED if bad else G))
                t, small = next((c for c in full if len(c) * cw + 6 <= w), None), ""
                if t is None:
                    t, small = next((c for c in full if len(c) * 5.8 + 3 <= w), None), " s"
                e = "<title>%s</title>" % escape(full[0])
                if t is None:
                    o[-1] = o[-1][:-2] + ">" + e + "</path>"
                    continue
                n = max(1, int(w // 900))                                          # long boxes repeat their text, so that it stays in view
                for j in range(n):
                    o.append('<text class="v%s" x="%s" y="%s" text-anchor="middle">%s%s</text>' % (small, f(x0 + w * (j + .5) / n), f(ym + 4.2), escape(t), e if t != full[0] else ""))
        y += DEC
    # signals
    for name in order:
        yt, yb = y + 3, y + ROW - 3
        if name == "clk":
            for a, b, x in X:
                w = (b - a) * px
                if px >= 2.9:
                    o.append('<defs><pattern id="%s-%d" x="%s" y="%d" width="%s" height="%d" patternUnits="userSpaceOnUse"><path d="M0 %sV.6H%sV%sH%s" fill="none" stroke="%s"/><rect y="1" width="%s" height="%d" fill="%s" fill-opacity=".2"/></pattern></defs>'
                             '<rect x="%s" y="%d" width="%s" height="%d" fill="url(#%s-%d)"/>' %
                             (uid, round(x), f(x), yt, f(px), yb - yt + 1, f(yb - yt + .5), f(px / 2), f(yb - yt + .5), f(px), G, f(px / 2), yb - yt, G, f(x), yt, f(w), yb - yt + 1, uid, round(x)))
                else:
                    o.append('<rect x="%s" y="%d" width="%s" height="%d" fill="%s" fill-opacity=".55"/>' % (f(x), yt, f(w), yb - yt, G))
                    for j in range(max(1, int(w // 1100))):
                        o.append('<text class="v s" x="%s" y="%s">%g MHz: the edges are too close to draw at this scale, see the edge zoom below</text>' % (f(x + 8 + j * 1100), f(y + 13.4), mhz))
        else:
            w = sig[name]
            ts = [t for t, _ in w]
            line, fill = [], []
            for a, b, x in X:
                i = max(0, bisect.bisect_right(ts, a) - 1)
                lv, p = w[i][1], a
                line.append("M%s %d" % (f(x), yt if lv else yb))
                for t, v in w[i + 1:]:
                    if t > b:
                        break
                    if v == lv:
                        continue
                    q = x + (t - a) * px
                    line.append("H%sV%d" % (f(q), yt if v else yb))
                    if lv:
                        fill.append("M%s %dH%sV%dH%sZ" % (f(x + (p - a) * px), yt, f(q), yb, f(x + (p - a) * px)))
                    lv, p = v, t
                q = x + (b - a) * px
                line.append("H%s" % f(q))
                if lv:
                    fill.append("M%s %dH%sV%dH%sZ" % (f(x + (p - a) * px), yt, f(q), yb, f(x + (p - a) * px)))
            if fill:
                o.append('<path d="%s" fill="%s" fill-opacity=".2"/>' % ("".join(fill), G))
            o.append('<path d="%s" fill="none" stroke="%s" stroke-width="1.3"/>' % ("".join(line), G))
        y += ROW
    # cut marks
    for (a, b, x), (c, _, z) in zip(X, X[1:]):
        x0 = x + (b - a) * px
        o.append('<rect x="%s" width="%d" height="%d" fill="%s"/>' % (f(x0), CUT, H, BG))
        y = RULE
        for _, h, k in rows:
            if k == "s":
                o.append('<path d="M%s %sh%d" stroke="%s"/>' % (f(x0), f(y + h / 2), CUT, RED))
            y += h
        o.append('<text class="c" x="%s" y="15" text-anchor="middle">cut</text><text class="c" x="%s" y="32" text-anchor="middle">%s clk</text>' % (f(x0 + CUT / 2), f(x0 + CUT / 2), "{:,}".format(round(c - b)).replace(",", " ")))
    # name column (the page lays its own fixed one over it)
    o.append('<rect width="%d" height="%d" fill="%s"/><path d="M%d.5 0V%d" stroke="#4a4a4a"/>' % (NW, H, NBG, NW - 1, H))
    o.append('<text x="9" y="15" font-style="italic">Time</text><text x="9" y="32" font-style="italic">Clocks</text>')
    y = RULE
    for i, (l, h, k) in enumerate(rows):
        j = i - len(dec)
        if k == "s" and j // 3 % 2:
            o.append('<rect y="%d" width="%d" height="%d" fill="#2e1e1e"/>' % (y, NW - 1, h))
        o.append('<text x="9" y="%s"%s>%s</text>' % (f(y + h / 2 + 4.5), ' font-style="italic"' if k == "d" else "", escape(l)))
        y += h
    o.append("</g></svg>")
    s = "".join(o)
    with open(path, "w") as g:
        g.write(s)
    return W, H, [[l, k] for l, _, k in rows]
