# Cleo diagram gallery

Numbered flow diagrams of [Cleo](https://github.com/NotCleo/JS-PE), a programmable protocol emulator chip, on one page: https://notcleo.github.io/cleo-gallery/

- `index.html`: the page (no frameworks): the sections with their fixed ids, intros and links to the docs of JS-PE; the pictures come from `manifest.json`, the waveforms from `waves/waves.json` and `waves/signals.json`. Light or dark follows the system setting.
- `anchors.txt`: every id that can be linked to, `https://notcleo.github.io/cleo-gallery/#<id>`. Ids are not renamed: an old one stays as a second id of the same place.
- `video/cleo_history.mp4`, `video/cleo_history.gif`, `video/history_poster.jpg`: Gource video of JS-PE's commit history (2x speed, 1920x1080) and its 480 px preview GIF; made by hand, not by `build.sh`; embedded at the top of the page.
- `video/cleo_diagrams.mp4`: highlights (the `highlights` list in `gallery.json`), 10 s each, 1920x1080; embedded on the page.
- `build.sh [SRC]`: copies the PNGs and their list from JS-PE's `diagrams/` (default `../JS-PE/diagrams`; the repository holds only SVGs, so first run `python3 diagrams/gen/run.py diagrams && python3 diagrams/gen/package.py diagrams` there for `_registry.json` and `build/png/`) and rewrites `img/`, `manifest.json` and the video. Needs python3 and ffmpeg with libx264 (`FFMPEG=<path>` to choose one).
- `gallery.json`: which diagram goes into which section, `doc_names` (JS-PE docs that got a new name), excluded diagrams, video highlights, and per diagram its section, description and source links in JS-PE. A diagram without an entry gets its first step as description.
- `waves/`: the Waveforms section. `gen.py` reads the ISS recordings of a JS-PE checkout (made there by `scripts/power_scn.py record` and `scripts/cycles.py record`); `decode.py` finds one transaction per mode and decodes it from the pads (checked against the bytes the host saw, and CRC or parity); `draw.py` draws each panel as SVG from its own VCD, in Surfer's look; `waves/img/` and `waves.json` are what the page reads. `gen.py <entry or scenario id>` redraws only those files. `pads.py`: pad names per program and the entries. `signals.py` (run it after `gen.py`, and after a change of the sections or the diagrams) writes the signal tables, with pins and directions from the assembled programs, to `signals.json`, and `anchors.txt`. Needs only JS-PE's `.venv`. `waves/fonts/`: Ubuntu Light and Hack with their licences. `build.sh` does not touch it.

View locally: `python3 -m http.server` in this folder, then open http://localhost:8000.
