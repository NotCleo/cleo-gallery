# Cleo diagram gallery

Numbered flow diagrams of [Cleo](https://github.com/NotCleo/JS-PE), a programmable protocol emulator chip, on one page: https://notcleo.github.io/cleo-gallery/

- `index.html`: the page (no frameworks); it reads `manifest.json`. Light or dark follows the system setting.
- `video/cleo_history.mp4`, `video/cleo_history.gif`, `video/history_poster.jpg`: Gource video of JS-PE's commit history (2x speed, 1920x1080) and its 480 px preview GIF; made by hand, not by `build.sh`; embedded at the top of the page.
- `video/cleo_diagrams.mp4`: highlights (the `highlights` list in `gallery.json`), 10 s each, 1920x1080; embedded on the page.
- `build.sh [SRC]`: copies the PNGs and their list from JS-PE's `diagrams/` (default `../JS-PE/diagrams`; that folder lives on JS-PE's `diagrams` branch until it is merged, so point SRC at a checkout of that branch; the branch holds only SVGs, so first run `python3 diagrams/gen/run.py diagrams && python3 diagrams/gen/package.py diagrams` there for `_registry.json` and `build/png/`) and rewrites `img/`, `manifest.json` and the video. Needs python3 and ffmpeg with libx264 (`FFMPEG=<path>` to choose one).
- `gallery.json`: sections (empty ones are hidden), excluded diagrams, video highlights, and per diagram its section, description and source links in JS-PE. A diagram without an entry gets its first step as description.
- `waves/`: the Waveforms section. `gen.py` reads the ISS recordings of a JS-PE checkout (made there by `scripts/power_scn.py record` and `scripts/cycles.py record`), writes one VCD per panel, opens each in Surfer on the live display, captures the window and stacks the panels of a protocol into `waves/img/`; `waves.json` is the list the page reads. `pads.py`: pad names per program and the entries. Needs surfer, xwininfo, ImageMagick's import, and JS-PE's `.venv` with Pillow. `build.sh` does not touch it.

View locally: `python3 -m http.server` in this folder, then open http://localhost:8000.
