"""Account lifecycle tests. Never import the production app or open its DB."""
import re
import secrets
import sqlite3
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path

from flask import Flask, abort, request, session
from werkzeug.security import check_password_hash

import auth


class AccountsTest(unittest.TestCase):
    email = 'Reader@Example.net'
    password = 'initial password phrase'

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / 'test.db'

        @contextmanager
        def db():
            c = sqlite3.connect(path)
            c.row_factory = sqlite3.Row
            try:
                with c:
                    yield c
            finally:
                c.close()

        app = Flask(__name__, template_folder=str(Path(auth.__file__).parent / 'templates'))
        app.config.update(TESTING=True, SECRET_KEY=secrets.token_hex(32))

        @app.before_request
        def guard():
            if 'id' not in session:
                session.update(id=secrets.token_hex(18), csrf=secrets.token_hex(22))
            if request.method == 'POST' and request.form.get('csrf') != session['csrf']:
                abort(403)

        auth.install(app, db)

        @app.get('/workspace')
        def workspace():
            member = auth.user()
            return {'id': session['id'], 'csrf': session['csrf'],
                    'email': member['email'] if member else None}

        self.app, self.db, self.client = app, db, app.test_client()

    def state(self, client):
        return client.get('/workspace').get_json()

    def submit(self, client, action, **fields):
        data = dict(email=self.email, password=self.password, csrf=self.state(client)['csrf'])
        return client.post('/account/' + action, data={**data, **fields})

    def register(self):
        response = self.submit(self.client, 'register')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers['Cache-Control'], 'no-store')
        return re.search(r'<code>([\w-]+)</code>', response.get_data(as_text=True))[1]

    def test_workspace_and_revocation(self):
        guest = self.state(self.client)
        guest_cookie = self.client.get_cookie('session').value
        code = self.register()
        member = self.state(self.client)
        member_cookie = self.client.get_cookie('session').value
        self.assertEqual(member['id'], guest['id'])
        self.assertNotEqual(member['csrf'], guest['csrf'])
        self.assertEqual(member['email'], self.email.lower())
        with self.db() as c:
            row = c.execute('SELECT * FROM accounts').fetchone()
            self.assertTrue(check_password_hash(row['password_hash'], self.password))
            self.assertNotEqual(row['recovery_hash'], code)

        old = self.app.test_client()
        old.set_cookie('session', guest_cookie)
        self.assertNotEqual(self.state(old)['id'], member['id'])
        self.assertIsNone(self.state(old)['email'])

        other = self.app.test_client()
        self.assertEqual(self.submit(other, 'login', email=self.email.upper()).status_code, 302)
        self.assertEqual(self.state(other)['id'], member['id'])
        self.assertEqual(self.submit(self.client, 'logout').status_code, 302)
        self.assertIsNone(self.state(self.client)['email'])
        self.assertEqual(self.state(other)['id'], member['id'])
        old.set_cookie('session', member_cookie)
        self.assertEqual(old.post('/account/register', data={'csrf': member['csrf']}).status_code, 403)
        old.set_cookie('session', member_cookie)
        self.assertNotEqual(self.state(old)['id'], member['id'])
        self.assertIsNone(self.state(old)['email'])

    def test_recovery_revokes_sessions_and_rotates_both_credentials(self):
        code = self.register()
        before = self.state(self.client)
        other = self.app.test_client()
        self.assertEqual(self.submit(other, 'login').status_code, 302)
        fresh = self.app.test_client()
        new = 'replacement passphrase'
        self.assertEqual(self.submit(fresh, 'recover', code='wrong', password=new).status_code, 401)
        response = self.submit(fresh, 'recover', code=code, password=new)
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(code, response.get_data(as_text=True))
        self.assertEqual(self.state(fresh)['id'], before['id'])
        for client in (self.client, other):
            self.assertIsNone(self.state(client)['email'])
            self.assertNotEqual(self.state(client)['id'], before['id'])
        self.assertEqual(self.submit(other, 'recover', code=code).status_code, 401)
        self.assertEqual(self.submit(other, 'login').status_code, 401)
        self.assertEqual(self.submit(other, 'login', password=new).status_code, 302)

    def test_account_rate_limit_persists_across_clients(self):
        for _ in range(8):
            self.assertEqual(self.submit(self.app.test_client(), 'login').status_code, 401)
        self.assertEqual(self.submit(self.app.test_client(), 'login').status_code, 429)

    def test_bad_forms_and_expiration(self):
        for action in ['register', 'login', 'logout', 'recover']:
            self.assertEqual(self.client.post('/account/' + action).status_code, 403)
        self.assertEqual(self.submit(self.client, 'register', password='short').status_code, 400)
        self.register()
        self.assertEqual(self.submit(self.app.test_client(), 'register').status_code, 409)
        with self.db() as c:
            c.execute('UPDATE account_sessions SET expires=0')
        self.assertIsNone(self.state(self.client)['email'])
