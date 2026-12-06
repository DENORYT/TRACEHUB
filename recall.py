"""Workspace-scoped flashcards. Due dates use the machine's local day."""
from datetime import date, timedelta
from flask import abort, flash, redirect, render_template, request, session, url_for
from course import LESSONS, TRACKS

def install(app, db):
    with db() as c:
        c.executescript('''CREATE TABLE IF NOT EXISTS custom_cards(id INTEGER PRIMARY KEY,u TEXT NOT NULL,front TEXT NOT NULL,back TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS card_reviews(u TEXT NOT NULL,card TEXT NOT NULL,streak INTEGER NOT NULL,due TEXT NOT NULL,PRIMARY KEY(u,card));''')

    def snapshot():
        user=session['id']; today=date.today().isoformat()
        with db() as c:
            custom=c.execute('SELECT * FROM custom_cards WHERE u=? ORDER BY id',(user,)).fetchall()
            history={r['card']:r for r in c.execute('SELECT * FROM card_reviews WHERE u=?',(user,))}
        cards=[]
        for i,l in enumerate(LESSONS,1):
            cards.append(dict(id=l['id'],deck=l['track'],front=l['question'],context=l['example'],back=l['options'][0],detail=l['concept'],lesson=i))
        cards.extend(dict(id='C'+str(r['id']),deck='My cards',front=r['front'],context='',back=r['back'],detail='',lesson=None) for r in custom)
        for card in cards:
            h=history.get(card['id']);card.update(due=h['due'] if h else today,streak=h['streak'] if h else 0,seen=h is not None)
        return cards,today

    @app.get('/flashcards')
    def flashcards():
        deck=request.args.get('deck','All decks');cards,today=snapshot()
        if deck not in ['All decks',*TRACKS,'My cards']:abort(404)
        selected=[c for c in cards if c['deck']==deck or deck=='All decks'];queue=sorted((c for c in selected if c['due']<=today),key=lambda c:(not c['seen'],c['due']))
        return render_template('flashcards.html',card=next(iter(queue),None),due=len(queue),total=len(selected),reviewed=sum(c['seen'] for c in selected),deck=deck,decks=[*TRACKS,'My cards'],upcoming=min((c['due'] for c in selected if c['due']>today),default=None))

    @app.post('/flashcards/rate')
    def rate_card():
        cards,today=snapshot();item=next((c for c in cards if c['id']==request.form.get('card')),None)
        if not item:abort(404)
        rating=request.form.get('rating');deck=request.form.get('deck','All decks')
        if rating not in ('practice','remembered'):abort(400)
        if item['due']<=today:
            streak=min(item['streak']+1,5) if rating=='remembered' else 0
            days=[1,3,7,14,30,60][streak];next_day=date.today()+timedelta(days=days)
            with db() as c:c.execute('INSERT OR REPLACE INTO card_reviews VALUES(?,?,?,?)',(session['id'],item['id'],streak,next_day.isoformat()))
            flash(f'Review saved. This card returns in {days} '+('day.' if days==1 else 'days.'))
        return redirect(url_for('flashcards',deck=deck))

    @app.post('/flashcards/create')
    def create_card():
        front=request.form.get('front','').strip();back=request.form.get('back','').strip()
        if not (0<len(front)<=500 and 0<len(back)<=2000):raise ValueError('Write a question (up to 500 characters) and an answer (up to 2000 characters).')
        with db() as c:c.execute('INSERT INTO custom_cards(u,front,back) VALUES(?,?,?)',(session['id'],front,back))
        flash('Card added to your personal deck.');return redirect(url_for('flashcards',deck='My cards'))

    return lambda:sum(c['due']<=date.today().isoformat() for c in snapshot()[0])
