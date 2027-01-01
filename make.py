#!/usr/bin/env python3
"""Write the redirect pages into _site/: one page per address in paths.txt, and 404.html for every other address.

Each page sends the reader to the same path under NEW, with the ?query and the #anchor."""
import html
import pathlib
import re
import shutil

OLD, NEW = "/cleo-gallery/", "/cleo/"
HOST = "https://notcleo.github.io"
OUT = pathlib.Path(__file__).resolve().parent / "_site"
PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>Cleo</title><meta name="robots" content="noindex">{canonical}
<script>location.replace({target}+location.search+location.hash)</script>{refresh}</head>
<body><p>This site is now at <a href="{to}">{to}</a>.</p></body></html>
"""


def main():
    shutil.rmtree(OUT, ignore_errors=True)
    paths = (OUT.parent / "paths.txt").read_text().split()
    for p in paths:
        to = html.escape(HOST + NEW + re.sub(r"(^|/)index\.html$", r"\1", p))
        f = OUT / p
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(PAGE.format(canonical=f'<link rel="canonical" href="{to}">', to=to, target=f'"{to}"',
                                 refresh=f'\n<noscript><meta http-equiv="refresh" content="0; url={to}"></noscript>'))
    # pictures, videos and anything else: GitHub Pages serves this page, the script keeps the path
    (OUT / "404.html").write_text(PAGE.format(canonical="", to=HOST + NEW, refresh="",
                                              target=f'"{NEW}"+location.pathname.replace(/^\\{OLD[:-1]}\\/?/,"")'))
    print(len(paths), "pages and 404.html")


if __name__ == "__main__":
    main()
