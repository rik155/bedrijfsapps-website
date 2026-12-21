from pathlib import Path
import tempfile
import unittest
import deploy_werkbon_mail as deploy


class MailDeploymentTests(unittest.TestCase):
    def module(self):
        names = ('init_app','db','row','unlocked','checked_request','api_base','now','payload')
        return '\n'.join('def ' + name + '():\n    pass\n' for name in names) + '\n# access and attachments retained\n'

    def test_existing_code_is_retained_and_hook_is_idempotent(self):
        original = self.module()
        patched = deploy.patch_module(original)
        self.assertTrue(patched.startswith(original))
        self.assertEqual(patched, deploy.patch_module(patched))

    def test_template_keeps_attachment_script(self):
        original = '<head><script src="/werkbonnen/static/attachments.js"></script></head><body><main id="detail"></main></body>'
        patched = deploy.patch_template(original)
        self.assertIn('attachments.js', patched)
        self.assertIn('mailing.js?v=20261221', patched)
        self.assertEqual(patched, deploy.patch_template(patched))

    def test_existing_brevo_sender_is_reused_and_office_is_fixed(self):
        config = deploy.from_environment({'BREVO_API_KEY': 'test-only', 'BREVO_FROM_EMAIL': 'Jan Bos <sender@example.org>'})
        self.assertTrue(deploy.valid_mail_settings(config))
        self.assertEqual(config['sender_email'], 'sender@example.org')
        self.assertEqual(config['office_email'], 'info@janbosschilderwerken.nl')
        self.assertFalse(deploy.valid_mail_settings({'api_key': 'x', 'sender_email': 'invalid'}))

    def test_environment_file_is_parsed_without_executing_shell(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'.env'
            path.write_text('# example\nexport BREVO_API_KEY="test-only"\nBREVO_FROM_EMAIL=sender@example.org\nCOMMAND=$(do-not-run)\n')
            values = deploy.read_environment_file(path)
            self.assertEqual(values['BREVO_API_KEY'], 'test-only')
            self.assertEqual(values['COMMAND'], '$(do-not-run)')
