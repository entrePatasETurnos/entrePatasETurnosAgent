"""Build docs/code-guide.pdf from the numbered chapters in this folder.

    uv run --no-project --with markdown --with pygments docs/code-guide/build.py

To add to the guide: write the next ``NN-name.md`` and run this again. Needs Google Chrome (macOS).
"""

from __future__ import annotations

import subprocess  # nosec B404
import tempfile
from pathlib import Path

import markdown
from pygments.formatters import HtmlFormatter

HERE = Path(__file__).resolve().parent
PDF = HERE.parent / "code-guide.pdf"
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
TITLE = "EntrePatasETurnos agent: code guide"
CSS = """
@page { size: A4; margin: 15mm 17mm 16mm; @bottom-center { content: counter(page);
  font: 9pt Helvetica; color: #777; } }
body { font: 10.2pt/1.45 Helvetica, Arial, sans-serif; color: #222; }
h1 { font-size: 21pt; line-height: 1.2; color: #14524a; margin: 0 0 4pt; }
section { break-before: page; }
h2 { font-size: 14.5pt; color: #14524a; margin: 20pt 0 5pt; }
h3 { font-size: 11.5pt; margin: 15pt 0 4pt; }
h1, h2, h3 { break-after: avoid; }
p:has(+ pre), p:has(+ .codehilite), p:has(+ table), p:has(+ ul), p:has(+ ol), p:has(+ .flow),
  p:has(> strong:only-child) { break-after: avoid; }
blockquote { margin: 8pt 0; padding: 1px 12px; border-left: 3px solid #14524a; color: #444; }
p, li { orphans: 3; widows: 3; }
code { font-family: Menlo, monospace; font-size: 86%; background: #f0f3f2; padding: 1px 3px;
  border-radius: 3px; }
pre { font: 8.4pt/1.45 Menlo, monospace; background: #f5f7f6; border: 1px solid #dde4e2;
  border-radius: 5px; padding: 8px 10px; white-space: pre-wrap; break-inside: avoid; }
pre code { font-size: 100%; background: none; padding: 0; }
table { border-collapse: collapse; width: 100%; margin: 8pt 0; font-size: 9.5pt; }
th, td { border: 1px solid #d5dcda; padding: 5px 7px; text-align: left; vertical-align: top; }
th { background: #e6efed; }
tr { break-inside: avoid; }
a { color: #14524a; text-decoration: none; }
.flow { display: flex; align-items: center; margin: 10pt 0; font-size: 9pt; }
.flow b { border: 1.3px solid #14524a; border-radius: 5px; padding: 5px 7px; background: #eef5f3; }
.flow i { flex: 1; text-align: center; font-size: 8pt; color: #555; }
.flow i::after { content: "→"; display: block; font-size: 12pt; line-height: 1;
  font-style: normal; }
.flow.second { width: 65%; }
.flow span { margin-right: 10px; }
"""


def main() -> None:
    chapters, contents = [], []
    for number, path in enumerate(sorted(HERE.glob("[0-9][0-9]-*.md")), start=1):
        first, body = path.read_text(encoding="utf-8").split("\n", 1)
        title = first.removeprefix("# ")
        html = markdown.markdown(
            f"# {number}. {title}\n{body}",
            extensions=["fenced_code", "tables", "codehilite", "sane_lists"],
        )
        chapters.append(f'<section id="c{number}">{html}</section>')
        link = markdown.markdown(title).removeprefix("<p>").removesuffix("</p>")
        contents.append(f'<li><a href="#c{number}">{link}</a></li>')
    colours = HtmlFormatter().get_style_defs(".codehilite")
    page = (
        f'<!doctype html><html lang="en"><meta charset="utf-8"><title>{TITLE}</title>'
        f"<style>{colours}{CSS}.codehilite {{ background: none; }}</style><h1>{TITLE}</h1>"
        "<p>How the code works, in simple English. New changes add chapters at the end.</p>"
        f"<h2>Chapters</h2><ol>{''.join(contents)}</ol>{''.join(chapters)}</html>"
    )
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        source = Path(folder) / "guide.html"
        source.write_text(page, encoding="utf-8")
        subprocess.run(  # noqa: S603  # nosec B603 - a fixed program and our own file
            [
                CHROME,
                "--headless",
                f"--user-data-dir={folder}/profile",
                "--no-pdf-header-footer",
                f"--print-to-pdf={PDF}",
                source.as_uri(),
            ],
            check=True,
            capture_output=True,
            timeout=60,
        )
    print(f"{PDF}: {len(chapters)} chapters")


if __name__ == "__main__":
    main()
