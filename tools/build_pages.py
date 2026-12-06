"""Build only intentionally public material; enforce conservative Pages budgets."""
import html, os, shutil, sys
from pathlib import Path
from urllib.parse import urlsplit
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from course import LESSONS
from pathway import LEVELS
OUT=ROOT/'pages-dist'; FILE_LIMIT=19000; ASSET_LIMIT=24*1024*1024

def check(root):
    files=[p for p in root.rglob('*') if p.is_file()];largest=max(p.stat().st_size for p in files)
    if len(files)>FILE_LIMIT or largest>ASSET_LIMIT:raise SystemExit('Pages budget exceeded: split large assets or reduce file count.')
    print(f'Pages output: {len(files):,} files; largest {largest:,} bytes. Budgets: {FILE_LIMIT:,} files / 24 MiB per file.')

def build():
    origin=os.getenv('COURSE_ORIGIN','').rstrip('/');u=urlsplit(origin)
    if origin and (u.scheme!='https' or not u.hostname or u.username or u.password or u.path or u.query or u.fragment):raise SystemExit('COURSE_ORIGIN must be an HTTPS origin.')
    if OUT.exists():shutil.rmtree(OUT)
    OUT.mkdir();dest=OUT/'static';dest.mkdir()
    for name in ['observatory.css','platter-study.svg','vendor/astryx/theme.css','vendor/astryx/LICENSE']:
        path=dest/name;path.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(ROOT/'static'/name,path)
    esc=html.escape
    cta=f'<a class="button" href="{esc(origin)}/enroll">Enroll in the course →</a>' if origin else '<a class="button" href="#preview">Read the free preview →</a>'
    index=''.join(f'<section class="paper group"><div class="eyeline">PART {i}</div><h2>{esc(name)}</h2><p>{esc(intro)}</p><ol start="{start}">'+''.join(f'<li>{esc(l["title"])}</li>' for l in LESSONS[start-1:end])+'</ol></section>' for i,(name,start,end,intro) in enumerate(LEVELS,1))
    l=LESSONS[0];page=f'''<!doctype html><html lang="en" data-astryx-theme="neutral"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>TRACEHUB | Digital forensics course</title><link rel="stylesheet" href="/static/vendor/astryx/theme.css"><link rel="stylesheet" href="/static/observatory.css"><header><div class="mast"><a class="brand" href="/">TRACEHUB</a><small>Tracefield School of Digital Forensics</small></div></header><main><section class="console"><div><div class="marker">COURSE CATALOG</div><h1>Digital<br>forensics.</h1><p>20 lessons, three level tests and six practical evidence packets.</p>{cta}</div><figure><img src="/static/platter-study.svg" alt="Exploded view of a hard disk"></figure></section><section class="paper group" id="preview"><div class="eyeline">FREE PREVIEW / LESSON 01</div><h2>{esc(l['title'])}</h2><p>{esc(l['concept'])}</p><p>{esc(l['example'])}</p></section><h2>Course outline</h2>{index}</main></html>'''
    (OUT/'index.html').write_text(page,encoding='utf8');(OUT/'404.html').write_text('<title>Not found</title><p>Page not found. <a href="/">Course catalog</a></p>',encoding='utf8');check(OUT)
if __name__=='__main__':build()
