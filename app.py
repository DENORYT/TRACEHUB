import io, json, os, random, re, secrets, sqlite3, time
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit
from flask import Flask, abort, flash, redirect, render_template, request, session, url_for
from pypdf import PdfReader
from werkzeug.exceptions import HTTPException
from course import LESSONS, READINGS, TRACKS
from cases import CASES
import notebook
from pathway import LEVELS, GUIDES, TESTS
import recall
import practicum
import auth
import billing

ROOT=Path(os.environ.get('TRACEFIELD_DATA',Path(__file__).parent/'instance'));ROOT.mkdir(exist_ok=True,parents=True)
secret=ROOT/'session.secret'
if not secret.exists():secret.write_bytes(secrets.token_bytes(32))
PRODUCTION=os.environ.get('TRACEFIELD_ENV','local')=='production'
PUBLIC_URL=os.environ.get('TRACEFIELD_PUBLIC_URL','').rstrip('/')
if PRODUCTION:
    parsed=urlsplit(PUBLIC_URL)
    if parsed.scheme!='https' or not parsed.hostname or parsed.username or parsed.password or parsed.path or parsed.query or parsed.fragment:
        raise RuntimeError('Set TRACEFIELD_PUBLIC_URL to the public HTTPS origin.')
    if len(os.environ.get('TRACEFIELD_SECRET_KEY',''))<32:raise RuntimeError('Configure a persistent random TRACEFIELD_SECRET_KEY of at least 32 characters.')
app=Flask(__name__);app.secret_key=os.environ.get('TRACEFIELD_SECRET_KEY') or secret.read_bytes();app.config.update(MAX_CONTENT_LENGTH=8*1024**2,SESSION_COOKIE_SAMESITE='Lax',SESSION_COOKIE_SECURE=PRODUCTION,SESSION_COOKIE_HTTPONLY=True,SESSION_COOKIE_NAME='tracefield',TRUSTED_HOSTS=[urlsplit(PUBLIC_URL).hostname] if PRODUCTION else ['localhost','127.0.0.1'])
keys={}
@contextmanager
def db():
    c=sqlite3.connect(ROOT/'study.db',timeout=15);c.row_factory=sqlite3.Row;c.execute('PRAGMA foreign_keys=ON')
    try:
        with c:yield c
    finally:c.close()
with db() as c:c.executescript('''PRAGMA journal_mode=WAL;CREATE TABLE IF NOT EXISTS completions(u TEXT,item TEXT,PRIMARY KEY(u,item));CREATE TABLE IF NOT EXISTS sources(id INTEGER PRIMARY KEY,u TEXT,title TEXT,sections TEXT);CREATE TABLE IF NOT EXISTS answers(id INTEGER PRIMARY KEY,u TEXT,question TEXT,answer TEXT,refs TEXT);CREATE INDEX IF NOT EXISTS sources_owner ON sources(u,id);CREATE INDEX IF NOT EXISTS answers_owner ON answers(u,id);''')

review_count=recall.install(app,db)
practicum.install(app,db)

@app.before_request
def guard():
    if request.endpoint in ('billing.webhook','health','static'):return
    if 'id' not in session:session['id']=secrets.token_hex(18);session['csrf']=secrets.token_hex(22)
    if request.method=='POST':
        origin=request.headers.get('Origin')
        if origin is not None and origin!=(PUBLIC_URL if PRODUCTION else request.host_url.rstrip('/')):
            abort(403,'The browser did not identify this form as coming from Tracefield. Reopen the form from the navigation bar and submit it there.')
        if request.form.get('csrf')!=session['csrf']:
            abort(403,'This form belongs to a different or expired session. Open a fresh form in this browser and submit again.')
auth.install(app,db)
billing.install(app,db,auth.user)

@app.before_request
def course_access():
    end=request.endpoint or ''
    if not end or end in ('home','atlas','library','health','static') or end.startswith(('billing.','auth.')):return
    if end=='study' and request.view_args.get('i')==1:return
    member=auth.user()
    if not member or not billing.enrolled(db,member['id']):return redirect('/enroll',303)

@app.get('/healthz')
def health():
    with db() as c:c.execute('SELECT COUNT(*) FROM sqlite_schema').fetchone()
    return {'status':'ok'}

@app.after_request
def protect(r):
    r.headers.update({'Cache-Control':'no-store','X-Frame-Options':'DENY','Referrer-Policy':'same-origin','X-Content-Type-Options':'nosniff','Content-Security-Policy':"default-src 'self'; style-src 'self'; script-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self' https://checkout.stripe.com"})
    if PRODUCTION:r.headers['Strict-Transport-Security']='max-age=31536000'
    return r
@app.errorhandler(ValueError)
def bad(e):return render_template('error.html',message=str(e)),400
@app.errorhandler(HTTPException)
def http_error(e):return render_template('error.html',message=e.description),e.code
def owned(table):
    with db() as c:return c.execute(f'SELECT * FROM {table} WHERE u=? ORDER BY rowid DESC',(session['id'],)).fetchall()
def done():return {r['item'] for r in owned('completions')}
def complete(item):
    with db() as c:c.execute('INSERT OR IGNORE INTO completions VALUES(?,?)',(session['id'],item))
def lesson(i):
    if not 1<=i<=len(LESSONS):abort(404)
    return LESSONS[i-1]
def case(i):
    if not 1<=i<=len(CASES):abort(404)
    return CASES[i-1]
@app.context_processor
def common():return dict(levels=LEVELS,tracks=TRACKS,lessons=LESSONS,refs=READINGS,cases=CASES,connected=keys.get(session.get('id'),(None,))[0])
@app.get('/')
def home():
    completed=done();n=next((i for i,l in enumerate(LESSONS,1) if l['id'] not in completed),1);return render_template('home.html',completed=completed,n=n,due=review_count())
@app.get('/atlas')
def atlas():return render_template('atlas.html',completed=done(),query=request.args.get('q','').strip().lower())

@app.get('/my-course')
def student_course():
    passed=done();stages=[]
    with db() as c:reports={r[0] for r in c.execute('SELECT DISTINCT part FROM practical_reports WHERE u=?',(session['id'],))}
    for part,(name,start,end,_) in enumerate(LEVELS,1):
        items=LESSONS[start-1:end];next_lesson=next((i for i in range(start,end+1) if LESSONS[i-1]['id'] not in passed),None)
        stages.append(dict(part=part,name=name,total=len(items),done=sum(l['id'] in passed for l in items),exam='test'+str(part) in passed,report=part in reports,resume=next_lesson))
    return render_template('student_course.html',stages=stages)
@app.route('/lesson/<int:i>',methods=['GET','POST'])
def study(i):
    l=lesson(i);feedback=None
    if request.method=='POST':
        ok=request.form.get('choice')==l['options'][0];feedback=('Checkpoint passed. '+l['options'][0]) if ok else ('Review the example. Watch for this mistake: '+l['pitfall']);
        if ok:complete(l['id'])
    options=l['options'][:];random.Random(i).shuffle(options);part=next(j for j,(_,first,last,_) in enumerate(LEVELS,1) if first<=i<=last)
    return render_template('lesson.html',guide=GUIDES[i-1],part=part,l=l,i=i,options=options,feedback=feedback,completed=done())
@app.route('/part/<int:part>/test',methods=['GET','POST'])
def part_test(part):
    if not 1<=part<=len(LEVELS):abort(404)
    items=TESTS[part-1]; questions=[]; marks=[]; score=None
    for idx,(text,answer,b,c,number,why) in enumerate(items):
        options=[answer,b,c];random.Random(part*11+idx).shuffle(options)
        questions.append((text,options))
        if request.method=='POST':
            selected=request.form.get(f'q{idx}')
            if selected not in options:abort(400,'Choose one answer for each question.')
            marks.append((selected==answer,selected,answer,number,why))
    if marks:
        score=sum(row[0] for row in marks)
        if score>=3:complete('test'+str(part))
    return render_template('part_test.html',part=part,questions=questions,marks=marks,score=score)

@app.get('/bench')
def bench():return render_template('bench.html',completed=done())
@app.route('/case/<int:i>',methods=['GET','POST'])
def practice(i):
    k=case(i);feedback=None
    if request.method=='POST':
        if request.form.get('choice')==str(k['correct']):complete('case'+str(i));feedback='Finding supported. '+k['why']
        else:feedback='That claim goes beyond the records. Compare the scope of each exhibit and try again.'
    return render_template('case.html',k=k,i=i,feedback=feedback)
@app.get('/library')
def library():return render_template('library.html')
@app.route('/settings',methods=['GET','POST'])
def settings():
    if request.method=='POST':
        if 'disconnect' in request.form:keys.pop(session['id'],None);flash('Provider disconnected.')
        else:
            if PRODUCTION and request.form.get('provider')=='Custom compatible':raise ValueError('On the hosted course, select a listed AI provider.')
            keys[session['id']]=notebook.config(*(request.form.get(n,'') for n in ('provider','model','key','endpoint')));flash('Settings applied. Your first request will test the connection.')
        return redirect(url_for('settings'))
    return render_template('settings.html',providers={p:v for p,v in notebook.PROVIDERS.items() if not PRODUCTION or p!='Custom compatible'},hosted=PRODUCTION,cfg=keys.get(session['id'],('','','',''))[:3])
@app.get('/notebook')
def book():return render_template('book.html',sources=owned('sources'),history=owned('answers'),selected=request.args.get('lesson','L01'))
@app.post('/sources')
def upload():
    f=request.files.get('file');title=request.form.get('title','').strip()[:160];sections=[];missing=[]
    if f and f.filename:
        title=title or Path(f.filename).name[:160];ext=Path(f.filename).suffix.lower();data=f.read()
        if ext=='.pdf':
            try:
                reader=PdfReader(io.BytesIO(data))
                if len(reader.pages)>250:raise ValueError('Split PDFs into at most 250 pages.')
                for i,p in enumerate(reader.pages,1):
                    try:t=(p.extract_text() or '').strip()
                    except Exception:t=''
                    if t:sections.append((f'Page {i}',t))
                    else:missing.append(str(i))
            except ValueError:raise
            except Exception:raise ValueError('This PDF could not be read. Try a text export.')
        elif ext in ('.txt','.md','.csv','.log'):
            try:sections=[('Document',data.decode('utf-8-sig'))]
            except UnicodeError:raise ValueError('Save text as UTF-8 before importing.')
        else:raise ValueError('Choose PDF, TXT, MD, CSV or LOG.')
    else:sections=[('Pasted note',request.form.get('text','').strip())];title=title or 'Untitled note'
    if not any(t.strip() for _,t in sections):raise ValueError('No readable text. Paste notes or upload a text-based PDF; scanned pages need OCR first.')
    if sum(len(t) for _,t in sections)>700000:raise ValueError('Split this source into smaller documents (700,000 characters maximum).')
    encoded=json.dumps(sections)
    with db() as c:
        c.execute('BEGIN IMMEDIATE');count,size=c.execute('SELECT count(*),coalesce(sum(length(sections)),0) FROM sources WHERE u=?',(session['id'],)).fetchone()
        if count>=80 or size+len(encoded)>16000000:abort(413,'Notebook storage limit reached. Remove a source and try again.')
        c.execute('INSERT INTO sources(u,title,sections) VALUES(?,?,?)',(session['id'],title,encoded))
    flash('Source saved.'+(' No readable text on pages: '+', '.join(missing) if missing else ''));return redirect('/notebook')
@app.post('/source/<int:i>/remove')
def remove(i):
    with db() as c:c.execute('DELETE FROM sources WHERE id=? AND u=?',(i,session['id']))
    flash('Source removed. Saved answers retain their cited excerpts.');return redirect('/notebook')
@app.post('/ask')
def ask():
    cfg=keys.get(session['id']);q=request.form.get('question','').strip();mode=request.form.get('mode','');ids=set(request.form.getlist('source'));sources=[]
    if not cfg:raise ValueError('Connect a provider in AI settings first.')
    if not 1<=len(q)<=3500:raise ValueError('Enter a question of 1–3500 characters.')
    if mode not in ('Explain','Study guide','Practice questions','Compare evidence'):raise ValueError('Unknown notebook mode.')
    for l in LESSONS:
        if l['id'] in ids:sources.append((l['title'],[(l['id'],l['concept']+'\n'+l['example']+'\nPitfall: '+l['pitfall'])]))
    for r in owned('sources'):
        if 'U'+str(r['id']) in ids:sources.append((r['title'],json.loads(r['sections'])))
    if not sources:raise ValueError('Select at least one notebook source.')
    refs=notebook.passages(sources,q);hist=[]
    if request.form.get('follow'):
        hist=[{'question':a['question'],'answer':a['answer'][:2500]} for a in reversed(owned('answers')[:3])]
    answer=notebook.ask(cfg,q,refs,mode,hist)
    with db() as c:answer_id=c.execute('INSERT INTO answers(u,question,answer,refs) VALUES(?,?,?,?)',(session['id'],q,answer,json.dumps(refs))).lastrowid
    return redirect(url_for('answer_view',i=answer_id))
@app.get('/answer/<int:i>')
def answer_view(i):
    with db() as c:r=c.execute('SELECT * FROM answers WHERE id=? AND u=?',(i,session['id'])).fetchone()
    if not r:abort(404)
    return render_template('answer.html',r=r,excerpts=json.loads(r['refs']))
if __name__=='__main__':
    from waitress import serve
    # In Compose only the TLS proxy can reach this private application port.
    proxy={'trusted_proxy':'*','trusted_proxy_headers':{'x-forwarded-for','x-forwarded-proto'},'trusted_proxy_count':1} if PRODUCTION else {}
    serve(app,host=os.environ.get('TRACEFIELD_BIND','127.0.0.1'),port=int(os.environ.get('PORT','8174')),threads=8,max_request_body_size=8*1024**2,**proxy)
