#!/usr/bin/env bash
# Rebuild the gallery: images, manifest.json and video/cleo_diagrams.mp4.
#   ./build.sh [SRC]
# SRC = JS-PE's diagrams/ folder (default ../JS-PE/diagrams) after its gen/run.py + gen/package.py (PNGs in build/png/, list in _registry.json),
#       or an unzipped cleo_diagrams.zip (PNGs in png/, list from DIAGRAMS.md).
# Stops when a file or section that index.html or gallery.json links to is not on JS-PE main.
# Needs python3 and an ffmpeg with libx264 and drawtext (FFMPEG=/path/to/ffmpeg to choose one).
# gallery.json: sections, per-diagram section, description and source links, excluded diagrams, video highlights.
# Bullets (or the Note steps) and the free-text sources of _registry.json become each diagram's list and links.
# The sections themselves (title, intro, links) are in index.html; gallery.json says which diagram goes into which.
set -euo pipefail
cd "$(dirname "$0")"
SRC=${1:-../JS-PE/diagrams}
FFMPEG=${FFMPEG:-ffmpeg}
JSPE=${JSPE:-../JS-PE}  # local JS-PE clone, only to check that source links exist
FONT=${FONT:-$(fc-match -f '%{file}' 'DejaVu Sans:bold' 2>/dev/null || true)}
BG=F4F3F0; FG=1F1E1D    # page background and text colour of the light theme (index.html)
[ -d "$SRC" ] || { echo "no diagrams folder: $SRC" >&2; exit 1; }
[ -f "$FONT" ] || { echo "no font for the video titles; set FONT=<file.ttf>" >&2; exit 1; }

python3 - "$SRC" "$JSPE" <<'PY'
import glob, json, os, re, shutil, struct, subprocess, sys
src, jspe = sys.argv[1], sys.argv[2]
cfg = json.load(open("gallery.json"))
over = cfg["diagrams"]
docs = cfg.get("doc_names", {})   # JS-PE docs under their new names

def registry():
    for p in (f"{src}/_registry.json", f"{src}/build/_registry.json"):
        if os.path.exists(p):
            return json.load(open(p))
    for p in (f"{src}/DIAGRAMS.md", f"{src}/build/DIAGRAMS.md"):
        if os.path.exists(p):
            return from_md(open(p).read())
    sys.exit(f"no _registry.json or DIAGRAMS.md in {src}")

def from_md(md):
    reg, r = [], None
    for line in md.splitlines():
        if line.startswith("### "):
            r = dict(title=line[4:].strip(), steps=None, first="")
        m = re.search(r'src="(\w+)/([\w.-]+)\.light\.svg"', line)
        if m and r and "folder" not in r:
            r.update(folder=m.group(1), name=m.group(2)); reg.append(r)
        m = re.match(r"\| *\d+ *\|[^|]*\| *(.+?) *\|$", line)
        if m and r and not r["first"]:
            r["first"] = m.group(1)
    return reg

def first_step(r):
    if r.get("first"):
        return r["first"]
    for _, items in r.get("steps") or []:
        for _, _, txt in items:
            return txt
    return ""

def notes(r):
    if r.get("bullets"):
        return list(r["bullets"])
    return [f"{where}: {txt}" for head, items in r.get("steps") or [] if head == "Note" for _, where, txt in items]

def text_sources(text):
    out = []
    for t in re.findall(r"[\w.-]+(?:/[\w.-]*)+|\bMakefile\b|\b\w+\.s\b", text or ""):
        out.append(f"docs/spec/programs/{t}" if "/" not in t and t.endswith(".s") else t)
    return list(dict.fromkeys(out))

def find_png(folder, name, theme):
    for root in (f"{src}/build/png", f"{src}/build", f"{src}/png", src):
        p = f"{root}/{folder}/{name}.{theme}.png"
        if os.path.exists(p):
            return p
        if theme == "light" and os.path.exists(f"{root}/{folder}/{name}.png"):
            return f"{root}/{folder}/{name}.png"

def size(p):
    with open(p, "rb") as f:
        return struct.unpack(">II", f.read(24)[16:24])

def text_fix(t):
    # no em dash on the site, docs under their new names
    t = re.sub(r"\s*\u2014\s*", ", ", t)
    t = re.sub(r"\[([^\]]+)\]\([^)\s]+\)", r"\1", t)   # the page shows plain text, no Markdown links
    for a, b in docs.items():
        t = t.replace(a, b.split("#")[0])
    return t

def anchor(head):
    return re.sub(r"[^\w\- ]", "", head.strip().lower()).replace(" ", "-")   # as GitHub makes them

def heads(path, memo={}):
    if path not in memo:
        t = subprocess.run(["git", "-C", jspe, "show", f"origin/main:{path}"], capture_output=True, text=True).stdout
        memo[path] = re.findall(r"^#+ (.+)$", re.sub(r"^```.*?^```", "", t, flags=re.M | re.S), re.M)   # not the comments in code
    return memo[path]

def section_of(text, path, want=None):
    # "docs/X.md section 13" in a source text -> the anchor of that heading; want: another section of the same file (gallery.json "doc_section")
    m = re.search(re.escape(path) + r" sections? (\d+(?:\.\d+)*)", text)
    for h in heads(path) if m else []:
        if re.match(re.escape(want or m[1]) + r"\.? ", h):
            return path + "#" + anchor(h)
    if m:
        sys.exit(f"{path} has no section {want or m[1]}")
    return path

def exists_in_jspe(path):
    if not os.path.isdir(f"{jspe}/.git") and not os.path.isfile(f"{jspe}/.git"):
        return None
    return subprocess.run(["git", "-C", jspe, "cat-file", "-e", f"origin/main:{path}"], capture_output=True).returncode == 0

for new in docs.values():
    file, _, sec = new.partition("#")
    if exists_in_jspe(file) is False and file not in cfg.get("planned", []):
        sys.exit(f"doc_names: {file} is not on JS-PE main")
    if sec and heads(file) and sec not in map(anchor, heads(file)):
        sys.exit(f"doc_names: {file} has no section #{sec}")

# links to JS-PE written by hand: in index.html and as sources in gallery.json
page = re.findall(r'github\.com/NotCleo/JS-PE/(?:blob|tree)/main/([^"\s]+)"', open("index.html").read())
for path in page + [p for o in over.values() for p in o.get("sources", [])]:
    file, _, sec = path.partition("#")
    if exists_in_jspe(file.rstrip("/")) is False and file not in cfg.get("planned", []):
        sys.exit(f"link to {file}, which is not on JS-PE main")
    if sec and heads(file) and sec not in map(anchor, heads(file)):
        sys.exit(f"link to {file}#{sec}: no such section")

# pictures of diagrams/ that the generator does not list (gallery.json "extra")
# _parts.json: schematics, wiring guides and SPICE plots (gen/external.py)
parts = json.load(open(f"{src}/_parts.json")) if os.path.exists(f"{src}/_parts.json") else []
reg = [r for r in registry() + parts + cfg.get("extra", []) if r["name"] not in cfg.get("exclude", [])]
shutil.rmtree("img", ignore_errors=True)
order = [k for k, _ in cfg["sections"]]
sections = {k: dict(key=k, title=t, items=[]) for k, t in cfg["sections"]}
video, warn = [], []
for r in reg:
    o = over.get(r["folder"].split("/")[-1] + "/" + r["name"]) or over.get(r["name"], {})   # "spice/eth_tx": two pictures with one name
    key = re.sub(r"^\d+_", "", r["folder"])
    key = o.get("section") or cfg.get("folder_section", {}).get(key, key)
    if key not in sections:
        sections[key] = dict(key=key, title=key.replace("_", " ").capitalize(), items=[]); order.append(key)
    light, dark = find_png(r["folder"], r["name"], "light"), find_png(r["folder"], r["name"], "dark")
    if not light:
        warn.append(f"{r['folder']}/{r['name']}: no light PNG, skipped"); continue
    os.makedirs(f"img/{r['folder']}", exist_ok=True)
    out = {}
    for th, p in (("light", light), ("dark", dark or light)):
        out[th] = f"img/{r['folder']}/{r['name']}.{th}.png"
        shutil.copyfile(p, out[th])
    text = r.get("sources") if isinstance(r.get("sources"), str) else ""
    paths = o.get("sources") or ([r["source"]] if r.get("source") else []) or text_sources(text) or \
        [f"docs/spec/programs/{p}" for p in dict.fromkeys(re.findall(r"\b(\w+\.s)\b", r["title"]))]
    paths = [section_of(text, p, o.get("doc_section", {}).get(p)) if p.endswith(".md") else p for p in dict.fromkeys(paths)]
    paths = list(dict.fromkeys(docs.get(p, p) for p in paths))
    for path in list(paths):
        file, _, sec = path.partition("#")
        if sec and heads(file) and sec not in map(anchor, heads(file)):
            sys.exit(f"{r['name']}: {file} has no section #{sec}")
        if file not in cfg.get("planned", []) and exists_in_jspe(file.rstrip("/")) is False:
            warn.append(f"{r['name']}: source {path} is not on JS-PE main, no link"); paths.remove(path)
    srcs = [dict(path=p, url=cfg["repo"].replace("/blob/", "/tree/") + p if p.endswith("/") else cfg["repo"] + p) for p in paths]
    srcs += [dict(path=f"CI run {n}", url=f"https://github.com/NotCleo/JS-PE/actions/runs/{n}") for n in re.findall(r"\brun (\d{9,})", text)]
    w, h = size(out["light"])
    title = text_fix(o.get("title") or r["title"])
    bullets = [text_fix(b) for b in o.get("bullets") or notes(r)]
    sections[key]["items"].append(dict(id=o.get("id") or r["name"], title=title,
                                       description=text_fix(o.get("description") or r.get("description") or ("" if bullets else first_step(r))),
                                       bullets=bullets, light=out["light"], dark=out["dark"], width=w, height=h, sources=srcs))
    video.append((o.get("id") or r["name"], out["light"], title))
for sec in sections.values():
    sec["items"].sort(key=lambda it: over.get(it["id"], {}).get("order", 0))  # stable: registry order otherwise
manifest_count = len(video)
hl = cfg.get("highlights") or [v[0] for v in video]
video = sorted((v for v in video if v[0] in hl), key=lambda v: hl.index(v[0]))
warn += [f"highlight {n} not found" for n in hl if n not in {v[0] for v in video}]
manifest = dict(count=manifest_count, sections=[sections[k] for k in order if sections[k]["items"]],
                video=dict(src="video/cleo_diagrams.mp4", poster="video/poster.jpg", diagrams=len(video), seconds=cfg.get("seconds", 10) * len(video)))
json.dump(manifest, open("manifest.json", "w"), indent=1, ensure_ascii=False)
os.makedirs("build", exist_ok=True)
with open("build/video.tsv", "w") as f:
    for _, png, title in video:
        f.write(f"{png}\t{title}\n")
open("build/seconds", "w").write(str(cfg.get("seconds", 10)))
print(f"{manifest_count} diagrams: " + ", ".join(f"{s['title']} {len(s['items'])}" for s in manifest["sections"]) + f"; video {len(video)}")
print("\n".join(warn) or "no warnings")
PY

# video: the highlights, SEC s each, 1920x1080 on the page background, title on top
SEC=$(cat build/seconds)
rm -rf build/seg && mkdir -p build/seg video
i=0
while IFS=$'\t' read -r png title; do
  i=$((i + 1)); n=$(printf %03d $i)
  printf '%s' "$title" > build/seg/$n.txt
  "$FFMPEG" -nostdin -v error -y -loop 1 -framerate 25 -t $SEC -i "$png" -f lavfi -i "color=c=0x$BG:s=1920x1080:r=25:d=$SEC" \
    -filter_complex "[0:v]scale=w=1840:h=920:force_original_aspect_ratio=decrease[fg];[1:v][fg]overlay=x=(W-w)/2:y=140+(920-h)/2,drawtext=fontfile='$FONT':textfile=build/seg/$n.txt:expansion=none:fontsize=38:fontcolor=0x$FG:x=(w-text_w)/2:y=62,format=yuv420p" \
    -t $SEC -r 25 -c:v libx264 -preset veryfast -crf 28 -tune stillimage build/seg/$n.mp4
  echo "file '$n.mp4'" >> build/seg/list.txt
done < build/video.tsv
"$FFMPEG" -nostdin -v error -y -f concat -safe 0 -i build/seg/list.txt -c copy -movflags +faststart video/cleo_diagrams.mp4
"$FFMPEG" -nostdin -v error -y -ss 1 -i video/cleo_diagrams.mp4 -frames:v 1 -vf scale=1280:-2 -q:v 4 video/poster.jpg
echo "video/cleo_diagrams.mp4: $i diagrams, $(du -k video/cleo_diagrams.mp4 | cut -f1) kB"
