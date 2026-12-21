import json
from pathlib import Path
import smtplib
import sqlite3
import ssl
import tempfile
import unittest
from unittest.mock import MagicMock, patch
from flask import Flask
import test_mail
from werkbonnen import init_app
from werkbonnen import mailing
from werkbonnen import smtp_transport


def smtp_config():
    return dict(transport='smtp', sender_email='App@janbosschilderwerken.nl',
        sender_name='Jan Bos Werkbonnen', office_email='office@example.org',
        smtp_host='mail.example.org', smtp_port=465, smtp_security='ssl',
        smtp_username='App@janbosschilderwerken.nl', smtp_password='test-only-password')


class SMTPTests(unittest.TestCase):
    def setUp(self):
        self.case = test_mail.MailTests(methodName='runTest')
        self.case.setUp()
        self.addCleanup(self.case.tearDown)
        self.case.complete()
        self.app = self.case.app
        self.config = smtp_config()
        self.app.config['WERKBON_MAIL_SETTINGS'] = self.config
        self.client = MagicMock()
        self.client.send_message.return_value = {}
        self.client.has_extn.return_value = True

    def process(self):
        return self.case.process()

    def state(self):
        return self.case.state()

    def due(self):
        from werkbonnen import db
        with self.app.app_context(), db():
            db().execute('UPDATE work_order_mail SET next_attempt=0')

    def test_ssl_sends_two_envelopes_with_app_sender_and_pdf(self):
        with patch.object(smtp_transport.smtplib, 'SMTP_SSL', return_value=self.client) as connect, \
             patch.object(mailing.requests, 'post') as brevo:
            self.process()
            self.assertFalse(self.process())
        brevo.assert_not_called()
        self.client.login.assert_called_once_with(self.config['smtp_username'], self.config['smtp_password'])
        self.assertEqual(self.client.send_message.call_count, 2)
        calls = self.client.send_message.call_args_list
        self.assertEqual([call.kwargs['to_addrs'] for call in calls],
            [['customer@example.org'], ['office@example.org']])
        message = calls[0].args[0]
        self.assertIn('App@janbosschilderwerken.nl', message['From'])
        self.assertIsNone(message['Bcc'])
        self.assertEqual(message['Reply-To'], 'office@example.org')
        self.assertTrue(list(message.iter_attachments())[0].get_payload(decode=True).startswith(b'%PDF-'))
        context = connect.call_args.kwargs['context']
        self.assertTrue(context.check_hostname)
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
        self.assertEqual(self.state()['state'], 'sent')

    def test_starttls_precedes_login(self):
        self.config.update(smtp_port=587, smtp_security='starttls')
        with patch.object(smtp_transport.smtplib, 'SMTP', return_value=self.client):
            self.process()
        calls = [call[0] for call in self.client.method_calls]
        self.assertLess(calls.index('starttls'), calls.index('login'))
        self.assertEqual(calls.count('ehlo'), 2)
        self.assertEqual(self.state()['state'], 'sent')

    def test_no_starttls_means_no_password_is_sent(self):
        self.config.update(smtp_port=587, smtp_security='starttls')
        self.client.has_extn.return_value = False
        with patch.object(smtp_transport.smtplib, 'SMTP', return_value=self.client):
            self.process()
        self.client.login.assert_not_called()
        self.client.send_message.assert_not_called()
        self.assertEqual(self.state()['state'], 'failed')

    def test_invalid_certificate_is_rejected(self):
        with patch.object(smtp_transport.smtplib, 'SMTP_SSL',
            side_effect=ssl.SSLCertVerificationError('test')):
            self.process()
        self.assertEqual(self.state()['state'], 'failed')
        self.assertIn('certificaat', self.state()['error'])

    def test_bad_password_is_not_reported_as_sent(self):
        self.client.login.side_effect = smtplib.SMTPAuthenticationError(535, b'rejected')
        with patch.object(smtp_transport.smtplib, 'SMTP_SSL', return_value=self.client):
            self.process()
        self.client.send_message.assert_not_called()
        self.assertEqual(self.state()['state'], 'failed')
        self.assertNotIn(self.config['smtp_password'], json.dumps(self.state()))

    def test_temporary_refusal_retries_only_the_missing_recipient(self):
        self.client.send_message.side_effect = [
            {}, smtplib.SMTPRecipientsRefused({'office@example.org': (450, b'later')}), {}]
        with patch.object(smtp_transport.smtplib, 'SMTP_SSL', return_value=self.client):
            self.process()
            self.assertEqual(self.state()['state'], 'retry')
            self.due()
            self.process()
        self.assertEqual(self.client.send_message.call_count, 3)
        self.assertEqual(self.client.send_message.call_args.kwargs['to_addrs'], ['office@example.org'])
        self.assertEqual(self.state()['state'], 'sent')

    def test_permanent_partial_failure_is_visible_and_retry_does_not_duplicate_customer(self):
        self.client.send_message.side_effect = [
            {}, smtplib.SMTPRecipientsRefused({'office@example.org': (550, b'no')}), {}]
        with patch.object(smtp_transport.smtplib, 'SMTP_SSL', return_value=self.client):
            self.process()
            self.assertEqual(self.state()['state'], 'partial')
            result = self.case.office.post(self.case.url(), headers=self.case.oh,
                json={'version': self.case.order['version']})
            self.assertEqual(result.status_code, 200)
            self.process()
        self.assertEqual([call.kwargs['to_addrs'] for call in self.client.send_message.call_args_list],
            [['customer@example.org'], ['office@example.org'], ['office@example.org']])
        self.assertEqual(self.state()['state'], 'sent')

    def test_connection_loss_during_data_is_uncertain(self):
        self.client.send_message.side_effect = smtplib.SMTPServerDisconnected('test')
        with patch.object(smtp_transport.smtplib, 'SMTP_SSL', return_value=self.client):
            self.process()
            self.assertFalse(self.process())
        self.assertEqual(self.state()['state'], 'unknown')
        self.assertEqual(self.client.send_message.call_count, 1)

    def test_failed_quit_after_acceptance_does_not_make_delivery_uncertain(self):
        self.client.quit.side_effect = smtplib.SMTPServerDisconnected('test')
        with patch.object(smtp_transport.smtplib, 'SMTP_SSL', return_value=self.client):
            self.process()
        self.assertEqual(self.state()['state'], 'sent')

    def test_matching_customer_and_office_get_one_envelope(self):
        self.config['office_email'] = 'customer@example.org'
        with patch.object(smtp_transport.smtplib, 'SMTP_SSL', return_value=self.client):
            self.process()
        self.assertEqual(self.client.send_message.call_count, 1)
        self.assertEqual(self.state()['state'], 'sent')

    def test_private_smtp_config_overrides_disabled_brevo_settings(self):
        del self.app.config['WERKBON_MAIL_SETTINGS']
        (Path(self.case.temp.name)/'.smtp-config.json').write_text(json.dumps(self.config))
        with patch.dict('os.environ', {'BREVO_API_KEY': 'disabled-test-key'}), \
             patch.object(smtp_transport.smtplib, 'SMTP_SSL', return_value=self.client), \
             patch.object(mailing.requests, 'post') as brevo:
            self.process()
        brevo.assert_not_called()
        self.assertEqual(self.state()['state'], 'sent')

    def test_plaintext_configuration_is_rejected(self):
        self.config['smtp_security'] = 'plain'
        with patch.object(smtp_transport.smtplib, 'SMTP') as connect:
            self.process()
        connect.assert_not_called()
        self.assertEqual(self.state()['state'], 'waiting_configuration')

    def test_existing_outbox_schema_is_migrated(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'werkbonnen.sqlite3'
            with sqlite3.connect(path) as conn:
                conn.execute("""CREATE TABLE work_order_mail (
                    order_id INTEGER PRIMARY KEY, state TEXT NOT NULL DEFAULT 'queued',
                    attempts INTEGER NOT NULL DEFAULT 0, next_attempt REAL NOT NULL DEFAULT 0,
                    lease TEXT, lease_until REAL NOT NULL DEFAULT 0,
                    request_id TEXT, recipients TEXT, message_id TEXT,
                    error TEXT NOT NULL DEFAULT '', updated_at TEXT NOT NULL, sent_at TEXT)""")
            app = Flask(__name__)
            app.config.update(TESTING=True, WERKBON_DATA_DIR=folder, WERKBON_SECURE_COOKIE=False)
            init_app(app)
            with sqlite3.connect(path) as conn:
                columns = {row[1] for row in conn.execute('PRAGMA table_info(work_order_mail)')}
            self.assertIn('delivered', columns)


if __name__ == '__main__':
    unittest.main()
