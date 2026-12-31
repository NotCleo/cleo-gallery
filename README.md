# Former address of the Cleo website

The website of [Cleo](https://github.com/NotCleo/JS-PE) is https://notcleo.github.io/cleo/, built from [NotCleo/cleo](https://github.com/NotCleo/cleo).

This repository only keeps the former address working: every page of `https://notcleo.github.io/cleo-gallery/` sends the reader to the same path under `/cleo/`, with its `#anchor`.

- `paths.txt`: the addresses that have a page here. All others go through `404.html`, which needs JavaScript.
- `make.py`: writes the pages into `_site/`. The workflow publishes them on every push to main.

Licence: Apache-2.0, see [LICENSE](LICENSE).
