"""Optional accounts for Tracefield's browser workspaces.

Register install(app, db) after the workspace initialization / CSRF hook,
but before any hook or view that uses a workspace to read or write data.
"""
import hashlib
import re
import secrets
import sqlite3
import time

from flask import (Blueprint, abort, current_app, g, redirect, render_template,
                   request, session, url_for)
from werkzeug.security import check_password_hash, generate_password_hash


auth = Blueprint('auth', __name__, url_prefix='/account')
SESSION_SECONDS = 30 * 86400
LIMIT_WINDOW = 15 * 60
SCHEMA = '''
CREATE TABLE IF NOT EXISTS accounts (
    id TEXT PRIMARY KEY NOT NULL, email TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL, recovery_hash TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS account_sessions (
    token_hash TEXT PRIMARY KEY NOT NULL, account_id TEXT NOT NULL,
    expires INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS account_sessions_owner ON account_sessions(account_id);
CREATE INDEX IF NOT EXISTS account_sessions_expiry ON account_sessions(expires);
CREATE TABLE IF NOT EXISTS account_attempts (
    bucket TEXT PRIMARY KEY NOT NULL, hits INTEGER NOT NULL, expires INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS account_attempts_expiry ON account_attempts(expires);
'''


def db():
    return current_app.extensions['tracefield_auth_db']()


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def user():
    """The authenticated account (id and email), never the guest workspace."""
    return g.get('tracefield_member')


def switch(workspace=None, token=None):
    session.clear()
    session.update(id=workspace or secrets.token_hex(18), csrf=secrets.token_hex(22))
    if token:
        session['account_token'] = token


def load_member():
    if request.endpoint in ('static','health','billing.webhook'):
        return
    workspace = session['id']
    token = session.get('account_token')
    with db() as c:
        if token:
            member = c.execute('''SELECT a.id, a.email FROM accounts a
                JOIN account_sessions s ON s.account_id=a.id
                WHERE a.id=? AND s.token_hash=? AND s.expires>?''',
                (workspace, digest(token), int(time.time()))).fetchone()
            if member:
                g.tracefield_member = member
                return
        elif not c.execute('SELECT 1 FROM accounts WHERE id=?', (workspace,)).fetchone():
            return
    # A revoked login or an old pre-registration guest cookie must never
    # expose an account, even in older views that only consult session['id'].
    switch()
    if request.method not in ('GET', 'HEAD', 'OPTIONS'):
        abort(403, 'Your session has ended. Open a fresh form and try again.')


def install(app, db):
    with db() as c:
        c.executescript(SCHEMA)
    app.extensions['tracefield_auth_db'] = db
    app.extensions['tracefield_auth_dummy'] = generate_password_hash(secrets.token_hex(32))
    app.before_request(load_member)
    app.register_blueprint(auth)
    app.context_processor(lambda: {'current_user': user()})


def rate_limit(action, email):
    # Count attempts before password hashing. Separate IP and identifier
    # buckets survive restarts and are shared by all application workers.
    now = int(time.time())
    buckets = [(digest(action + ':ip:' + (request.remote_addr or 'local')), 24),
               (digest(action + ':email:' + email), 8)]
    with db() as c:
        c.execute('DELETE FROM account_attempts WHERE expires<=?', (now,))
        # The DELETE obtains the SQLite write lock; no race between check and count.
        for key, limit in buckets:
            row = c.execute('SELECT hits FROM account_attempts WHERE bucket=?', (key,)).fetchone()
            if row and row['hits'] >= limit:
                abort(429, 'Too many attempts. Try again in 15 minutes.')
            c.execute('''INSERT INTO account_attempts VALUES(?,1,?)
                ON CONFLICT(bucket) DO UPDATE SET hits=hits+1''', (key, now + LIMIT_WINDOW))


def credentials(action):
    email = request.form.get('email', '').strip().casefold()
    password = request.form.get('password', '')
    if len(email) > 254 or not re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+', email):
        abort(400, 'Enter a valid email address.')
    if len(password) > 256 or (action != 'login' and len(password) < 12):
        abort(400, 'Use a password between 12 and 256 characters.')
    rate_limit(action, email)
    return email, password


def new_token(c, workspace):
    now = int(time.time())
    token = secrets.token_urlsafe(32)
    c.execute('DELETE FROM account_sessions WHERE expires<=?', (now,))
    c.execute('INSERT INTO account_sessions VALUES(?,?,?)',
              (digest(token), workspace, now + SESSION_SECONDS))
    return token


def show_code(workspace, token, code):
    switch(workspace, token)
    load_member()
    # Never place a recovery code in a redirect, flash message, or cookie.
    return render_template('account/code.html', code=code), 200, {'Cache-Control': 'no-store'}


@auth.get('')
def account():
    return render_template('account/index.html')


@auth.route('/register', methods=['GET', 'POST'])
def register():
    if user():
        return redirect(url_for('auth.account'))
    if request.method == 'GET':
        return render_template('account/form.html', mode='register')
    email, password = credentials('register')
    workspace = session['id']
    code = secrets.token_urlsafe(24)
    try:
        with db() as c:
            c.execute('INSERT INTO accounts(id,email,password_hash,recovery_hash) VALUES(?,?,?,?)',
                      (workspace, email, generate_password_hash(password), digest(code)))
            token = new_token(c, workspace)
    except sqlite3.IntegrityError:
        abort(409, 'Could not create an account. Try signing in or recovering your account.')
    return show_code(workspace, token, code)


@auth.route('/login', methods=['GET', 'POST'])
def login():
    if user():
        return redirect(url_for('auth.account'))
    if request.method == 'GET':
        return render_template('account/form.html', mode='login')
    email, password = credentials('login')
    with db() as c:
        row = c.execute('SELECT id,password_hash FROM accounts WHERE email=?', (email,)).fetchone()
        stored = row['password_hash'] if row else current_app.extensions['tracefield_auth_dummy']
        if not check_password_hash(stored, password) or not row:
            abort(401, 'Email or password was incorrect.')
        # Recovery can run while the password is being checked. Recheck
        # the credential version under the same write lock as token creation.
        c.execute('BEGIN IMMEDIATE')
        if not c.execute('SELECT 1 FROM accounts WHERE id=? AND password_hash=?',
                         (row['id'], stored)).fetchone():
            abort(401, 'Email or password was incorrect.')
        token = new_token(c, row['id'])
    switch(row['id'], token)
    return redirect(url_for('auth.account'))


@auth.post('/logout')
def logout():
    if user():
        with db() as c:
            c.execute('DELETE FROM account_sessions WHERE token_hash=?',
                      (digest(session['account_token']),))
        switch()
    return redirect(url_for('auth.account'))


@auth.route('/recover', methods=['GET', 'POST'])
def recover():
    if user():
        return redirect(url_for('auth.account'))
    if request.method == 'GET':
        return render_template('account/form.html', mode='recover')
    email, password = credentials('recover')
    old_code = request.form.get('code', '').strip()
    code = secrets.token_urlsafe(24)
    with db() as c:
        changed = c.execute('''UPDATE accounts SET password_hash=?, recovery_hash=?
            WHERE email=? AND recovery_hash=?''',
            (generate_password_hash(password), digest(code), email, digest(old_code)))
        if changed.rowcount != 1:
            abort(401, 'Email or recovery code was incorrect.')
        workspace = c.execute('SELECT id FROM accounts WHERE email=?', (email,)).fetchone()['id']
        c.execute('DELETE FROM account_sessions WHERE account_id=?', (workspace,))
        token = new_token(c, workspace)
    return show_code(workspace, token, code)
