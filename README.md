# Cleo diagram gallery

Numbered flow diagrams of [Cleo](https://github.com/NotCleo/JS-PE), a programmable protocol emulator chip, on one page: https://notcleo.github.io/cleo-gallery/

- `index.html`: the page (no frameworks); it reads `manifest.json`. Light or dark follows the system setting.
- `video/cleo_diagrams.mp4`: every diagram for 5 s, 1920x1080.
- `build.sh [SRC]`: copies the PNGs and their list from JS-PE's `diagrams/` (default `../JS-PE/diagrams`) and rewrites `img/`, `manifest.json` and the video. Needs python3 and ffmpeg with libx264 (`FFMPEG=<path>` to choose one).
- `gallery.json`: section names, plus a description and a source link in JS-PE per diagram. A diagram without an entry gets its first step as description.

View locally: `python3 -m http.server` in this folder, then open http://localhost:8000.
