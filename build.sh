#!/usr/bin/env bash
# Rebuild the gallery: images, manifest.json and video/cleo_diagrams.mp4.
#   ./build.sh [SRC]
# SRC = JS-PE's diagrams/ folder (default ../JS-PE/diagrams: PNGs in build/, list in _registry.json),
#       or an unzipped cleo_diagrams.zip (PNGs in png/, list from DIAGRAMS.md).
# Needs python3 and an ffmpeg with libx264 and drawtext (FFMPEG=/path/to/ffmpeg to choose one).
# Titles, descriptions and source links can be overridden per diagram in gallery.json.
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

def find_png(folder, name, theme):
    for root in (f"{src}/build/png", f"{src}/build", f"{src}/png", src):
        p = f"{root}/{folder}/{name}.{theme}.png"
        if os.path.exists(p):
            return p

def size(p):
    with open(p, "rb") as f:
        return struct.unpack(">II", f.read(24)[16:24])

def exists_in_jspe(path):
    if not os.path.isdir(f"{jspe}/.git") and not os.path.isfile(f"{jspe}/.git"):
        return None
    return subprocess.run(["git", "-C", jspe, "cat-file", "-e", f"origin/main:{path}"], capture_output=True).returncode == 0

reg = registry()
shutil.rmtree("img", ignore_errors=True)
order = [k for k, _ in cfg["sections"]]
sections = {k: dict(key=k, title=t, items=[]) for k, t in cfg["sections"]}
video, warn = [], []
for r in reg:
    key = re.sub(r"^\d+_", "", r["folder"])
    if key not in sections:
        sections[key] = dict(key=key, title=key.replace("_", " ").capitalize(), items=[]); order.append(key)
    o = over.get(r["name"], {})
    light, dark = find_png(r["folder"], r["name"], "light"), find_png(r["folder"], r["name"], "dark")
    if not light:
        warn.append(f"{r['folder']}/{r['name']}: no light PNG, skipped"); continue
    os.makedirs(f"img/{r['folder']}", exist_ok=True)
    out = {}
    for th, p in (("light", light), ("dark", dark or light)):
        out[th] = f"img/{r['folder']}/{r['name']}.{th}.png"
        shutil.copyfile(p, out[th])
    path = o.get("source") or r.get("source")
    if not path:
        m = re.search(r"\b(\w+\.s)\b", r["title"])
        path = f"docs/spec/programs/{m.group(1)}" if m else ""
    if path and exists_in_jspe(path) is False:
        warn.append(f"{r['name']}: source {path} is not on JS-PE main")
    w, h = size(out["light"])
    title = o.get("title") or r["title"]
    sections[key]["items"].append(dict(id=r["name"], title=title, description=o.get("description") or r.get("description") or first_step(r),
                                       light=out["light"], dark=out["dark"], width=w, height=h,
                                       source=cfg["repo"] + path if path else "", source_path=path))
    video.append((out["light"], title))
manifest = dict(count=len(video), sections=[sections[k] for k in order], video="video/cleo_diagrams.mp4")
json.dump(manifest, open("manifest.json", "w"), indent=1, ensure_ascii=False)
os.makedirs("build", exist_ok=True)
with open("build/video.tsv", "w") as f:
    for png, title in video:
        f.write(f"{png}\t{title}\n")
print(f"{len(video)} diagrams: " + ", ".join(f"{s['title']} {len(s['items'])}" for s in manifest["sections"]))
print("\n".join(warn) or "no warnings")
PY

# video: 5 s per diagram, 1920x1080 on the page background, title on top
rm -rf build/seg && mkdir -p build/seg video
i=0
while IFS=$'\t' read -r png title; do
  i=$((i + 1)); n=$(printf %03d $i)
  printf '%s' "$title" > build/seg/$n.txt
  "$FFMPEG" -nostdin -v error -y -loop 1 -framerate 25 -t 5 -i "$png" -f lavfi -i "color=c=0x$BG:s=1920x1080:r=25:d=5" \
    -filter_complex "[0:v]scale=w=1840:h=920:force_original_aspect_ratio=decrease[fg];[1:v][fg]overlay=x=(W-w)/2:y=140+(920-h)/2,drawtext=fontfile='$FONT':textfile=build/seg/$n.txt:expansion=none:fontsize=38:fontcolor=0x$FG:x=(w-text_w)/2:y=62,format=yuv420p" \
    -t 5 -r 25 -c:v libx264 -preset veryfast -crf 28 -tune stillimage build/seg/$n.mp4
  echo "file '$n.mp4'" >> build/seg/list.txt
done < build/video.tsv
"$FFMPEG" -nostdin -v error -y -f concat -safe 0 -i build/seg/list.txt -c copy -movflags +faststart video/cleo_diagrams.mp4
echo "video/cleo_diagrams.mp4: $i diagrams, $(du -k video/cleo_diagrams.mp4 | cut -f1) kB"
