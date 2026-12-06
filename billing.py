"""Hosted, card-only Stripe Checkout. Only authenticated webhook events fulfill orders."""

import hashlib
import hmac
import json
import os
import re
import secrets
import time
from urllib.error import URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from flask import Blueprint, abort, redirect, render_template, request, url_for


_SCHEMA = '''
CREATE TABLE IF NOT EXISTS billing_orders (
    id TEXT PRIMARY KEY, uid TEXT NOT NULL, email TEXT NOT NULL, price TEXT NOT NULL,
    origin TEXT NOT NULL, expires INTEGER NOT NULL, state TEXT NOT NULL DEFAULT 'open',
    sid TEXT UNIQUE, checkout_url TEXT, intent TEXT UNIQUE
);
CREATE UNIQUE INDEX IF NOT EXISTS billing_open ON billing_orders(uid) WHERE state='open';
CREATE TABLE IF NOT EXISTS billing_events (id TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS billing_refunds (intent TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS billing_disputes (
    id TEXT PRIMARY KEY, intent TEXT NOT NULL, closed INTEGER NOT NULL, blocks INTEGER NOT NULL
);
'''
_ACCESS = '''SELECT 1 FROM billing_orders o WHERE uid=? AND state='paid'
             AND NOT EXISTS (SELECT 1 FROM billing_refunds r WHERE r.intent=o.intent)
             AND NOT EXISTS (SELECT 1 FROM billing_disputes d WHERE d.intent=o.intent AND blocks=1)'''
_CHECKOUT = {'checkout.session.completed', 'checkout.session.expired',
             'checkout.session.async_payment_succeeded', 'checkout.session.async_payment_failed'}


def enrolled(db, uid):
    with db() as c:
        return c.execute(_ACCESS, (uid,)).fetchone() is not None


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def _stripe(path, key, fields=None, idem=None):
    headers = {'Authorization': 'Bearer ' + key, 'Stripe-Version': '2024-06-20'}
    if idem:
        headers['Idempotency-Key'] = idem
    req = Request('https://api.stripe.com/v1/' + path,
                  data=urlencode(fields).encode() if fields is not None else None, headers=headers)
    try:
        with build_opener(_NoRedirect()).open(req, timeout=10) as r:
            return json.load(r)
    except (URLError, OSError, ValueError):
        abort(503, 'Stripe could not confirm this request. Please try again later.')


def _signature(raw, header, secret):
    pairs = [v.strip().partition('=') for v in header.split(',')]
    timestamps = [v for k, _, v in pairs if k == 't']
    if len(timestamps) != 1 or not re.fullmatch(r'[0-9]{1,12}', timestamps[0]):
        return False
    t = timestamps[0]
    if abs(time.time() - int(t)) > 300:
        return False
    expected = hmac.digest(secret.encode(), t.encode() + b'.' + raw, hashlib.sha256).hex()
    return any(k == 'v1' and re.fullmatch('[0-9a-f]{64}', v) and hmac.compare_digest(expected, v)
               for k, _, v in pairs)


def _origin():
    value = os.getenv('TRACEFIELD_PUBLIC_URL', '').rstrip('/')
    try:
        p = urlsplit(value)
        if (p.hostname and not p.username and not p.password and not p.query and not p.fragment
                and not p.path and (p.scheme == 'https' or (p.scheme == 'http' and
                                            p.hostname in ('localhost', '127.0.0.1', '::1')))):
            return value
    except ValueError:
        pass
    return None


def _ready():
    return (_origin() and os.getenv('STRIPE_SECRET_KEY') and os.getenv('STRIPE_WEBHOOK_SECRET')
            and re.fullmatch(r'price_[a-zA-Z0-9_]+', os.getenv('STRIPE_PRICE_ID', '')))


def _id(value, prefix):
    return isinstance(value, str) and bool(re.fullmatch(prefix + r'[a-zA-Z0-9_]+', value))


def _checkout_session(order, key):
    fields = {'mode': 'payment', 'payment_method_types[0]': 'card',
              'line_items[0][price]': order['price'], 'line_items[0][quantity]': '1',
              'client_reference_id': order['id'], 'metadata[tracefield_order]': order['id'],
              'customer_email': order['email'], 'expires_at': order['expires'],
              'success_url': order['origin'] + '/enroll?returned=1',
              'cancel_url': order['origin'] + '/enroll'}
    return _stripe('checkout/sessions', key, fields, 'tracefield-' + order['id'])


def install(app, db, current_user):
    bp = Blueprint('billing', __name__)
    with db() as c:
        c.executescript(_SCHEMA)

    @bp.get('/enroll')
    def enroll():
        user = current_user()
        paid = blocked = False
        if user is not None:
            with db() as c:
                paid = c.execute(_ACCESS, (user['id'],)).fetchone() is not None
                blocked = not paid and c.execute("SELECT 1 FROM billing_orders WHERE uid=? AND state='paid'",
                                                 (user['id'],)).fetchone() is not None
        return render_template('billing/enroll.html', buyer=user, paid=paid, blocked=blocked,
                               ready=bool(_ready()), returned=request.args.get('returned') == '1')

    @bp.post('/checkout')
    def checkout():
        user = current_user()
        if user is None:
            abort(401, 'Sign in before starting checkout.')
        if not _ready():
            abort(503, 'Checkout is not configured.')
        uid = user['id']
        now = int(time.time())
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            if c.execute("SELECT 1 FROM billing_orders WHERE uid=? AND state='paid'", (uid,)).fetchone():
                return redirect(url_for('billing.enroll'), 303)
            # A lost create response cannot expose its URL to the buyer. Retire only
            # unlinked attempts locally; linked sessions wait for Stripe's terminal event.
            c.execute("UPDATE billing_orders SET state='expired' WHERE uid=? AND state='open' AND sid IS NULL AND expires<=?", (uid, now))
            order = c.execute("SELECT * FROM billing_orders WHERE uid=? AND state='open'", (uid,)).fetchone()
            if not order:
                oid = secrets.token_hex(20)
                c.execute('INSERT INTO billing_orders(id,uid,email,price,origin,expires) VALUES(?,?,?,?,?,?)',
                          (oid, uid, user['email'], os.environ['STRIPE_PRICE_ID'], _origin(), now + 7200))
                order = c.execute('SELECT * FROM billing_orders WHERE id=?', (oid,)).fetchone()
        if order['sid']:
            if order['expires'] <= now:
                abort(409, 'Waiting for Stripe to confirm the previous checkout. Please check back shortly.')
            return redirect(order['checkout_url'], 303)
        s = _checkout_session(order, os.environ['STRIPE_SECRET_KEY'])
        url, sid = s.get('url', ''), s.get('id')
        if not _id(sid, 'cs_') or not isinstance(url, str) or not url.startswith('https://checkout.stripe.com/'):
            abort(502, 'Stripe did not return a hosted checkout.')
        with db() as c:
            updated = c.execute("UPDATE billing_orders SET sid=?,checkout_url=? WHERE id=? AND state='open' AND (sid IS NULL OR sid=?)",
                                (sid, url, order['id'], sid)).rowcount
        return redirect(url if updated else url_for('billing.enroll'), 303)

    @bp.post('/billing/webhook')
    def webhook():
        raw = request.get_data()
        secret, key = os.getenv('STRIPE_WEBHOOK_SECRET'), os.getenv('STRIPE_SECRET_KEY')
        if not secret or not key:
            abort(503)
        if not _signature(raw, request.headers.get('Stripe-Signature', ''), secret):
            abort(400, 'Invalid webhook signature.')
        try:
            event = json.loads(raw)
            eid, kind, obj = event['id'], event['type'], event['data']['object']
            if not _id(eid, 'evt_') or not isinstance(kind, str) or not isinstance(obj, dict):
                abort(400)
            if event['livemode'] is not key.startswith(('sk_live_', 'rk_live_')):
                abort(400, 'Webhook mode mismatch.')
        except (ValueError, KeyError, TypeError):
            abort(400, 'Malformed webhook event.')
        with db() as c:
            if c.execute('SELECT 1 FROM billing_events WHERE id=?', (eid,)).fetchone():
                return '', 200
        if kind in _CHECKOUT:
            ref = (obj.get('metadata') or {}).get('tracefield_order')
            if not isinstance(ref, str):  # Another checkout in this Stripe account.
                return '', 200
            with db() as c:
                order = c.execute('SELECT * FROM billing_orders WHERE id=?', (ref,)).fetchone()
            if not order:
                return '', 200
            if obj.get('client_reference_id') != ref or obj.get('mode') != 'payment':
                abort(400, 'Checkout does not match the order.')
            if not order['sid']:
                # An expired, never-linked creation attempt is harmless.
                if kind == 'checkout.session.expired':
                    return '', 200
                abort(503, 'Order linkage pending.')
            if obj.get('id') != order['sid']:
                abort(400, 'Checkout does not match the order.')
            if kind in ('checkout.session.completed', 'checkout.session.async_payment_succeeded'):
                if obj.get('payment_status') != 'paid':
                    return '', 200
                pi, total = obj.get('payment_intent'), obj.get('amount_total')
                if not _id(pi, 'pi_') or type(total) is not int or total <= 0:
                    abort(400, 'Missing payment details.')
                lines = _stripe('checkout/sessions/' + order['sid'] + '/line_items?limit=2', key)
                items = lines.get('data', [])
                if (len(items) != 1 or lines.get('has_more') is not False or items[0].get('quantity') != 1
                        or items[0].get('price', {}).get('id') != order['price']
                        or items[0].get('amount_total') != total or items[0].get('currency') != obj.get('currency')):
                    abort(400, 'Purchased item does not match the order.')
                new_state = 'paid'
            else:
                pi, new_state = None, 'expired' if kind.endswith('.expired') else 'failed'
        elif kind in ('charge.refunded', 'charge.dispute.created', 'charge.dispute.closed'):
            pi = obj.get('payment_intent')
            if not _id(pi, 'pi_'):  # Charges outside PaymentIntents are unrelated.
                return '', 200
            if kind.startswith('charge.dispute.') and not _id(obj.get('id'), 'dp_'):
                abort(400)
        else:
            return '', 200

        # Claim and apply in one transaction. Reversal records can arrive before
        # fulfillment. A late dispute.created cannot overwrite a closed dispute.
        with db() as c:
            if c.execute('INSERT OR IGNORE INTO billing_events VALUES(?)', (eid,)).rowcount:
                if kind in _CHECKOUT:
                    c.execute("UPDATE billing_orders SET state=?,intent=? WHERE id=? AND state='open'",
                              (new_state, pi, ref))
                elif kind == 'charge.refunded':
                    c.execute('INSERT OR IGNORE INTO billing_refunds VALUES(?)', (pi,))
                else:
                    closed = kind.endswith('.closed')
                    blocks = not (closed and obj.get('status') in ('won', 'warning_closed'))
                    c.execute('''INSERT INTO billing_disputes VALUES(?,?,?,?) ON CONFLICT(id) DO UPDATE
                                 SET closed=excluded.closed,blocks=excluded.blocks WHERE billing_disputes.closed=0''',
                              (obj['id'], pi, closed, blocks))
        return '', 200

    app.register_blueprint(bp)
