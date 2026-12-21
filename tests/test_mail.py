import base64
import io
import json
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from flask import Flask
from PIL import Image, ImageDraw
from werkbonnen.pdf_export import build_work_order_pdf
import requests

from werkbonnen import db, init_app
from werkbonnen import mailing
from werkbonnen.access import issue_activation


def image():
    picture = Image.new('RGB', (160, 80), 'white')
    ImageDraw.Draw(picture).line([(10, 60), (60, 10), (140, 50)], fill='black', width=4)
    output = io.BytesIO()
    picture.save(output, 'PNG')
    return output.getvalue()


class MailTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.app = Flask(__name__)
        self.app.config.update(TESTING=True, SECRET_KEY='test-only',
            WERKBON_DATA_DIR=self.temp.name, WERKBON_SECURE_COOKIE=False,
            WERKBON_MAIL_SETTINGS=dict(api_key='test-only-key', sender_email='sender@example.org',
                sender_name='Jan Bos Werkbonnen', office_email='office@example.org'))
        init_app(self.app)
        self.office, self.field = self.app.test_client(), self.app.test_client()
        self.csrf = self.office.get('/werkbonnen/kantoor-api/session').json['csrf']
        state = self.field.get('/werkbonnen/api/session').json
        if not state.get('role'):
            invite = issue_activation(self.app.config['WERKBON_DB'], 'glaszetter', 'Test')
            self.assertEqual(self.field.post('/werkbonnen/api/activate',
                headers={'X-CSRF-Token': state['csrf']}, json={'token': invite['token']}).status_code, 200)
        self.fh = {'X-CSRF-Token': self.field.get('/werkbonnen/api/session').json['csrf'],
                   'X-Werkbon-Mode': 'glaszetter'}
        self.oh = {'X-CSRF-Token': self.csrf, 'X-Werkbon-Mode': 'kantoor'}
        self.order = self.office.post('/werkbonnen/kantoor-api/orders', headers=self.oh,
            json=dict(project='Mailtest', name='Testklant', address='Teststraat 1',
                phone='0612345678', email='customer@example.org', assignment='Ruit vervangen')).json
        for category in ('before', 'after'):
            self.order = self.field.post(self.field_url('/photos'), headers=self.fh,
                data={'version': self.order['version'], 'category': category,
                    'file': (io.BytesIO(image()), 'foto.png')}).json

    def tearDown(self):
        self.temp.cleanup()

    def field_url(self, suffix):
        return '/werkbonnen/api/orders/' + str(self.order['id']) + suffix

    def url(self, suffix='/email'):
        return '/werkbonnen/kantoor-api/orders/' + str(self.order['id']) + suffix

    def complete(self):
        self.sign_body = dict(version=self.order['version'], work_done='Ruit geplaatst.',
            materials='HR++', hours='2', customer_notes='', signed_by='Testklant', consent=True,
            signature='data:image/png;base64,' + base64.b64encode(image()).decode())
        result = self.field.post(self.field_url('/complete'), headers=self.fh, json=self.sign_body)
        self.assertEqual(result.status_code, 200)
        self.order = result.json

    def state(self):
        return self.office.get(self.url()).json

    def process(self):
        with self.app.app_context():
            return mailing.process_one()

    def accepted(self):
        return SimpleNamespace(status_code=201, json=lambda: {'messageId': 'accepted-test-id'}, headers={})

    def test_completion_atomically_queues_once(self):
        self.assertEqual(self.state()['state'], 'not_queued')
        self.complete()
        self.assertEqual(self.state()['state'], 'queued')
        self.assertEqual(self.field.post(self.field_url('/complete'),
            headers=self.fh, json=self.sign_body).status_code, 409)
        with self.app.app_context():
            self.assertEqual(db().execute('SELECT COUNT(*) FROM work_order_mail').fetchone()[0], 1)

    def test_sends_signed_pdf_to_customer_and_office(self):
        self.complete()
        with patch.object(mailing.requests, 'post', return_value=self.accepted()) as send, \
             patch('werkbonnen.pdf_export.build_work_order_pdf', wraps=build_work_order_pdf) as build:
            self.assertTrue(self.process())
            self.assertFalse(self.process())
        send.assert_called_once()
        data = send.call_args.kwargs
        self.assertEqual(send.call_args.args[0], 'https://api.brevo.com/v3/smtp/email')
        self.assertEqual(data['json']['to'], [{'email': 'customer@example.org'}])
        self.assertEqual(data['json']['bcc'], [{'email': 'office@example.org'}])
        self.assertEqual(data['json']['replyTo']['email'], 'office@example.org')
        pdf = base64.b64decode(data['json']['attachment'][0]['content'])
        self.assertTrue(pdf.startswith(b'%PDF-'))
        exported = build.call_args.args[0]
        self.assertEqual(exported['work_done'], 'Ruit geplaatst.')
        self.assertEqual(exported['signed_by'], 'Testklant')
        self.assertTrue(exported['signature_url'])
        self.assertEqual({photo['category'] for photo in exported['photos']}, {'before', 'after'})
        self.assertEqual(self.state()['state'], 'sent')
        self.assertTrue(self.state()['sent_at'])

    def test_same_customer_and_office_address_is_not_duplicated(self):
        self.app.config['WERKBON_MAIL_SETTINGS']['office_email'] = 'customer@example.org'
        self.complete()
        with patch.object(mailing.requests, 'post', return_value=self.accepted()) as send:
            self.process()
        self.assertNotIn('bcc', send.call_args.kwargs['json'])

    def test_missing_settings_are_visible_and_send_nothing(self):
        self.app.config['WERKBON_MAIL_SETTINGS'] = {}
        self.complete()
        with patch.object(mailing.requests, 'post') as send:
            self.process()
        send.assert_not_called()
        self.assertEqual(self.state()['state'], 'waiting_configuration')
        self.assertIsNone(self.state()['sent_at'])

    def test_provider_rejection_is_not_reported_as_sent(self):
        self.complete()
        with patch.object(mailing.requests, 'post', return_value=SimpleNamespace(status_code=401)):
            self.process()
        self.assertEqual(self.state()['state'], 'failed')
        self.assertIsNone(self.state()['sent_at'])
        self.assertNotIn('test-only-key', json.dumps(self.state()))

    def test_timeout_is_uncertain_and_never_automatically_repeated(self):
        self.complete()
        with patch.object(mailing.requests, 'post', side_effect=requests.Timeout()) as send:
            self.process()
            self.assertFalse(self.process())
        self.assertEqual(send.call_count, 1)
        self.assertEqual(self.state()['state'], 'unknown')
        self.assertEqual(self.office.post(self.url(), headers=self.oh,
            json={'version': self.order['version']}).status_code, 409)
        self.assertEqual(self.office.post(self.url(), headers=self.oh,
            json={'version': self.order['version'], 'confirm_possible_duplicate': True}).status_code, 200)
        self.assertEqual(self.state()['state'], 'queued')

    def test_rate_limit_retries_same_document_and_request_id(self):
        self.complete()
        limited = SimpleNamespace(status_code=429, headers={'Retry-After': '30'})
        with patch.object(mailing.requests, 'post', side_effect=[limited, self.accepted()]) as send:
            self.process()
            self.assertEqual(self.state()['state'], 'retry')
            with self.app.app_context(), db():
                db().execute('UPDATE work_order_mail SET next_attempt=0')
            self.process()
        first, second = [call.kwargs['json'] for call in send.call_args_list]
        self.assertEqual(first['attachment'], second['attachment'])
        self.assertEqual(first['headers']['IdempotencyKey'], second['headers']['IdempotencyKey'])
        self.assertEqual(self.state()['state'], 'sent')

    def test_deleted_work_order_is_not_emailed(self):
        self.complete()
        result = self.office.delete(self.url(''), headers=self.oh, json={'version': self.order['version']})
        self.assertEqual(result.status_code, 200)
        with patch.object(mailing.requests, 'post') as send:
            self.process()
        send.assert_not_called()
        self.assertEqual(self.office.get(self.url()).status_code, 404)
        with self.app.app_context():
            self.assertEqual(mailing.status(self.order['id'])['state'], 'cancelled')

    def test_only_office_can_retry_and_csrf_is_required(self):
        self.complete()
        self.assertEqual(self.field.post(self.field_url('/email'), headers=self.fh,
            json={'version': self.order['version']}).status_code, 403)
        self.assertEqual(self.office.post(self.url(),
            json={'version': self.order['version']}).status_code, 403)
        self.assertEqual(self.office.post(self.url(), headers=self.oh,
            json={'version': self.order['version'] - 1}).status_code, 409)

    def test_sent_job_is_not_requeued_by_double_click(self):
        self.complete()
        with patch.object(mailing.requests, 'post', return_value=self.accepted()) as send:
            self.process()
            self.office.post(self.url(), headers=self.oh, json={'version': self.order['version']})
            self.assertFalse(self.process())
        self.assertEqual(send.call_count, 1)
        self.assertEqual(self.state()['state'], 'sent')

    def test_unsigned_orders_cannot_be_emailed(self):
        self.assertEqual(self.office.post(self.url(), headers=self.oh,
            json={'version': self.order['version']}).status_code, 409)
        self.assertEqual(self.state()['state'], 'not_queued')

    def test_old_signed_order_requires_explicit_send(self):
        self.complete()
        with self.app.app_context(), db():
            db().execute('DELETE FROM work_order_mail')
        self.assertFalse(self.process())
        self.assertEqual(self.office.post(self.url(), headers=self.oh,
            json={'version': self.order['version']}).json['state'], 'queued')

    def test_missing_provider_confirmation_is_uncertain(self):
        self.complete()
        with patch.object(mailing.requests, 'post',
            return_value=SimpleNamespace(status_code=201, json=lambda: {}, headers={})):
            self.process()
        self.assertEqual(self.state()['state'], 'unknown')

    def test_expired_sending_lease_is_not_sent_twice(self):
        self.complete()
        with self.app.app_context(), db():
            db().execute("UPDATE work_order_mail SET state='sending',lease='old',lease_until=0")
        with patch.object(mailing.requests, 'post') as send:
            self.assertFalse(self.process())
        send.assert_not_called()
        self.assertEqual(self.state()['state'], 'unknown')

    def test_concurrent_worker_does_not_send_same_job(self):
        self.complete()
        def accept(*args, **kwargs):
            with self.app.app_context():
                self.assertFalse(mailing.process_one())
            return self.accepted()
        with patch.object(mailing.requests, 'post', side_effect=accept) as send:
            self.process()
        self.assertEqual(send.call_count, 1)
        self.assertEqual(self.state()['state'], 'sent')


if __name__ == '__main__':
    unittest.main()
