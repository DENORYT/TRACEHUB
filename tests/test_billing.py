"""Run from the project root with python -m unittest discover -s tests -p test_billing.py."""
from contextlib import contextmanager
import hashlib
import hmac
import json
import os
from pathlib import Path
import sqlite3
import time
import unittest
from unittest.mock import patch

from flask import Flask
from werkzeug.exceptions import ServiceUnavailable

import billing


class BillingTest(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {
            'TRACEFIELD_PUBLIC_URL': 'https://course.example', 'STRIPE_SECRET_KEY': 'sk_test_fake',
            'STRIPE_PRICE_ID': 'price_course', 'STRIPE_WEBHOOK_SECRET': 'whsec_fake'})
        env.start()
        self.addCleanup(env.stop)
        self.conn = sqlite3.connect(':memory:')
        self.conn.row_factory = sqlite3.Row
        self.addCleanup(self.conn.close)
        self.user = {'id': 7, 'email': 'learner@example.org'}
        app = Flask(__name__, template_folder=str(Path(billing.__file__).parent / 'templates'))
        app.config.update(TESTING=True, SECRET_KEY='testing')
        billing.install(app, self.db, lambda: self.user)
        self.client = app.test_client()
        self.lines = {'has_more': False, 'data': [{'price': {'id': 'price_course'}, 'amount_total': 4900,
                                                   'quantity': 1, 'currency': 'usd'}]}
        fake = patch.object(billing, '_stripe', side_effect=self.api)
        self.stripe = fake.start()
        self.addCleanup(fake.stop)
        self.sessions = {}
        self.counter = 0

    @contextmanager
    def db(self):
        with self.conn:
            yield self.conn

    def api(self, path, key, fields=None, idem=None):
        if fields is None:
            self.assertEqual(path, 'checkout/sessions/' + self.sid + '/line_items?limit=2')
            return self.lines
        self.assertEqual(path, 'checkout/sessions')
        self.assertEqual(fields['mode'], 'payment')
        self.assertEqual(fields['payment_method_types[0]'], 'card')
        self.assertEqual(fields['line_items[0][price]'], 'price_course')
        self.assertEqual(fields['customer_email'], self.user['email'])
        self.assertEqual(fields['success_url'], 'https://course.example/enroll?returned=1')
        self.ref = fields['metadata[tracefield_order]']
        self.assertEqual(fields['client_reference_id'], self.ref)
        self.assertEqual(idem, 'tracefield-' + self.ref)
        self.sid = self.sessions.setdefault(idem, 'cs_test_' + self.ref)
        self.url = 'https://checkout.stripe.com/c/pay/' + self.sid
        return {'id': self.sid, 'url': self.url}

    def start(self):
        r = self.client.post('/checkout', data={'uid': 98, 'email': 'other@example.org', 'price': 'price_other'})
        self.assertEqual(r.status_code, 303)
        self.assertEqual(r.location, self.url)

    def send(self, kind, obj, eid=None, age=0, bad=False, live=False):
        self.counter += 1
        event = {'id': eid or 'evt_' + str(self.counter), 'type': kind, 'data': {'object': obj}, 'livemode': live}
        raw = json.dumps(event).encode()
        ts = str(int(time.time()) - age)
        sig = hmac.new(b'wrong' if bad else b'whsec_fake', ts.encode() + b'.' + raw, hashlib.sha256).hexdigest()
        return self.client.post('/billing/webhook', data=raw, content_type='application/json',
                                headers={'Stripe-Signature': 't=' + ts + ',v1=' + sig}).status_code

    def snapshot(self, **changes):
        return dict({'id': self.sid, 'mode': 'payment', 'payment_status': 'paid', 'payment_intent': 'pi_one',
                     'amount_total': 4900, 'currency': 'usd', 'metadata': {'tracefield_order': self.ref},
                     'client_reference_id': self.ref}, **changes)

    def pay(self, **opts):
        return self.send('checkout.session.completed', self.snapshot(), **opts)

    def test_success_requires_verified_event(self):
        self.start()
        self.start()
        self.assertEqual(self.stripe.call_count, 1)
        self.assertEqual(self.client.get('/enroll?returned=1').status_code, 200)
        self.assertFalse(billing.enrolled(self.db, 7))
        self.assertEqual(self.pay(eid='evt_paid'), 200)
        self.assertEqual(self.pay(eid='evt_paid'), 200)
        self.assertEqual(self.stripe.call_count, 2)
        self.assertTrue(billing.enrolled(self.db, 7))
        self.assertFalse(billing.enrolled(self.db, 98))
        self.assertEqual(self.client.post('/checkout').location, '/enroll')

    def test_fulfillment_rejects_invalid_evidence(self):
        self.start()
        for opt in ({'bad': True}, {'age': 305}, {'live': True}):
            self.assertEqual(self.pay(**opt), 400)
        for change in ({'client_reference_id': 'wrong'}, {'id': 'cs_test_other'}, {'mode': 'subscription'},
                       {'amount_total': 0}, {'payment_intent': None}):
            self.assertEqual(self.send('checkout.session.completed', self.snapshot(**change)), 400)
        self.lines['data'][0]['price']['id'] = 'price_wrong'
        self.assertEqual(self.pay(), 400)
        self.assertFalse(billing.enrolled(self.db, 7))

    def test_unpaid_and_expired_allow_new_attempt(self):
        self.start()
        old = self.ref
        obj = self.snapshot(payment_status='unpaid', payment_intent=None)
        self.assertEqual(self.send('checkout.session.completed', obj), 200)
        self.assertFalse(billing.enrolled(self.db, 7))
        self.assertEqual(self.send('checkout.session.expired', obj), 200)
        self.start()
        self.assertNotEqual(old, self.ref)

    def test_stripe_lookup_failure_retries(self):
        self.start()
        self.stripe.side_effect = ServiceUnavailable()
        self.assertEqual(self.pay(eid='evt_retry'), 503)
        self.assertFalse(billing.enrolled(self.db, 7))
        self.stripe.side_effect = self.api
        self.assertEqual(self.pay(eid='evt_retry'), 200)
        self.assertTrue(billing.enrolled(self.db, 7))

    def test_lost_create_response_reuses_same_order_and_request(self):
        def lost(*args):
            self.api(*args)
            raise ServiceUnavailable()
        self.stripe.side_effect = lost
        self.assertEqual(self.client.post('/checkout').status_code, 503)
        self.stripe.side_effect = self.api
        self.start()
        self.assertEqual(*self.stripe.call_args_list)
        self.assertEqual(len(self.sessions), 1)

    def test_refund_precedes_fulfillment(self):
        self.start()
        charge = {'id': 'ch_one', 'payment_intent': 'pi_one', 'amount_refunded': 300}
        self.assertEqual(self.send('charge.refunded', charge), 200)
        self.assertEqual(self.pay(), 200)
        self.assertFalse(billing.enrolled(self.db, 7))

    def test_disputes_and_refunds_out_of_order(self):
        self.start()
        self.assertEqual(self.pay(), 200)
        d = {'id': 'dp_one', 'payment_intent': 'pi_one', 'status': 'needs_response'}
        self.assertEqual(self.send('charge.dispute.created', d), 200)
        self.assertFalse(billing.enrolled(self.db, 7))
        self.assertEqual(self.send('charge.dispute.closed', dict(d, status='won')), 200)
        self.assertEqual(self.send('charge.dispute.created', d), 200)
        self.assertTrue(billing.enrolled(self.db, 7))
        self.assertEqual(self.send('charge.refunded', {'payment_intent': 'pi_one'}), 200)
        self.assertEqual(self.pay(), 200)
        self.assertFalse(billing.enrolled(self.db, 7))

    def test_checkout_requires_account_and_configuration(self):
        with patch.dict(os.environ, {'STRIPE_WEBHOOK_SECRET': ''}):
            self.assertEqual(self.client.post('/checkout').status_code, 503)
        self.user = None
        self.assertEqual(self.client.post('/checkout').status_code, 401)
        self.stripe.assert_not_called()
