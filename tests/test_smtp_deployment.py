from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import smtplib
import ssl
import tempfile
import unittest
from unittest.mock import MagicMock, patch
import deploy_werkbon_smtp as deploy


class SMTPDeploymentTests(unittest.TestCase):
    def execute(self, payload, folder, client=None):
        output = io.StringIO()
        with patch.dict(os.environ, {'WERKBON_DATA_DIR': folder}), \
             patch('sys.stdin', io.StringIO(json.dumps(payload))), \
             patch('smtplib.SMTP', return_value=client), \
             patch('smtplib.SMTP_SSL', return_value=client), redirect_stdout(output):
            exec(compile(deploy.SMTP_CONFIG_CODE, '<smtp-config>', 'exec'), {})
        return output.getvalue(), json.loads(output.getvalue())

    def config(self):
        return dict(transport='smtp', smtp_host='mail.example.org', smtp_port=587,
            smtp_security='starttls', smtp_username='App@janbosschilderwerken.nl',
            smtp_password='fake-test-secret', sender_email='App@janbosschilderwerken.nl',
            sender_name='Jan Bos Werkbonnen', office_email='info@janbosschilderwerken.nl')

    def test_existing_template_is_upgraded_once_and_keeps_attachments(self):
        original = '<head><script src="/werkbonnen/static/attachments.js"></script><script src="/werkbonnen/static/mailing.js?v=20261221"></script></head><body><main id="detail"></main></body>'
        patched = deploy.patch_template(original)
        self.assertIn('attachments.js', patched)
        self.assertIn('mailing.js?v=20261221-smtp', patched)
        self.assertEqual(patched, deploy.patch_template(patched))
        self.assertEqual(patched.count('mailing.js'), 1)

    def test_probe_uses_verified_tls_without_authentication(self):
        client = MagicMock()
        client.has_extn.return_value = True
        with tempfile.TemporaryDirectory() as folder:
            _, result = self.execute({'action': 'probe', 'host': 'mail.example.org'}, folder, client)
        self.assertTrue(result['ok'])
        client.login.assert_not_called()
        context = client.starttls.call_args.kwargs['context']
        self.assertTrue(context.check_hostname)
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)

    def test_authentication_and_sender_are_checked_without_sending_message(self):
        client = MagicMock()
        client.has_extn.return_value = True
        client.mail.return_value = (250, b'ok')
        with tempfile.TemporaryDirectory() as folder:
            output, result = self.execute({'action': 'check', 'config': self.config()}, folder, client)
        self.assertTrue(result['ok'])
        self.assertNotIn('fake-test-secret', output)
        client.login.assert_called_once_with('App@janbosschilderwerken.nl', 'fake-test-secret')
        client.mail.assert_called_once_with('App@janbosschilderwerken.nl')
        client.send_message.assert_not_called()
        client.sendmail.assert_not_called()

    def test_rejected_password_does_not_change_config(self):
        client = MagicMock()
        client.has_extn.return_value = True
        client.login.side_effect = smtplib.SMTPAuthenticationError(535, b'no')
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'.smtp-config.json'
            path.write_text('{"previous":true}')
            output, result = self.execute({'action': 'check', 'config': self.config()}, folder, client)
            self.assertEqual(path.read_text(), '{"previous":true}')
        self.assertFalse(result['ok'])
        self.assertNotIn('fake-test-secret', output)

    def test_private_config_can_be_saved_read_and_restored(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'.smtp-config.json'
            output, result = self.execute({'action': 'write', 'config': self.config()}, folder)
            self.assertTrue(result['ok'])
            self.assertNotIn('fake-test-secret', output)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            _, read = self.execute({'action': 'read'}, folder)
            self.assertEqual(read['config'], self.config())
            self.execute({'action': 'write', 'config': None}, folder)
            self.assertFalse(path.exists())

    def test_starttls_is_mandatory(self):
        client = MagicMock()
        client.has_extn.return_value = False
        with tempfile.TemporaryDirectory() as folder:
            _, result = self.execute({'action': 'check', 'config': self.config()}, folder, client)
        self.assertFalse(result['ok'])
        client.login.assert_not_called()
