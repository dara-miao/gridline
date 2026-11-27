"""Build the static site for GitHub Pages into _site/.

web/index.html is written as page content (it is also published as a Claude
artifact, which adds the document skeleton). This wraps it in a full HTML
document and copies the data files beside it.
"""
from pathlib import Path
import shutil

ROOT = Path(__file__).resolve().parent.parent
SRC, OUT = ROOT / "web", ROOT / "_site"

page = (SRC / "index.html").read_text(encoding="utf-8").replace('<meta charset="utf-8">\n', "", 1)
split = page.index('<div class="wrap">')
head, body = page[:split], page[split:]
doc = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="description" content="Day-ahead grid stress outlook from public data, replayed on Winter Storm Elliott.">
<style>html,body{{margin:0}}:root{{padding-top:env(safe-area-inset-top,0px);padding-bottom:env(safe-area-inset-bottom,0px)}}img{{max-width:100%}}[hidden]{{display:none!important}}</style>
{head}</head>
<body>
{body}</body>
</html>
"""
if OUT.exists():
    shutil.rmtree(OUT)
OUT.mkdir()
(OUT / "index.html").write_text(doc, encoding="utf-8")
for f in ("elliott.json", "states-10m.json"):
    shutil.copy(SRC / f, OUT / f)
(OUT / ".nojekyll").write_text("")
print("built", sorted(p.name for p in OUT.iterdir()))
