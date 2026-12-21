import unittest
import deploy_werkbon_bijlagen as deploy


class PatchTests(unittest.TestCase):
    def module(self):
        names = ('init_app','db','row','unlocked','checked_request','api_base','now','payload')
        return '\n'.join('def ' + name + '():\n    pass\n' for name in names) + '\n# local direct access and back-button updates\n'

    def test_patch_preserves_local_module_and_is_idempotent(self):
        original = self.module()
        patched = deploy.patch_module(original)
        self.assertTrue(patched.startswith(original))
        self.assertEqual(patched, deploy.patch_module(patched))

    def test_template_preserves_local_navigation(self):
        original = '<head></head><body><a href="/">Terug</a><main id="detail"></main></body>'
        patched = deploy.patch_template(original)
        self.assertIn('<a href="/">Terug</a>', patched)
        self.assertIn('attachments.css?v=20261221', patched)
        self.assertIn('attachments.js?v=20261221', patched)
        self.assertEqual(patched, deploy.patch_template(patched))

    def test_unsupported_source_is_rejected(self):
        with self.assertRaises(RuntimeError):
            deploy.patch_module('def other():\n    pass\n')
        with self.assertRaises(RuntimeError):
            deploy.patch_template('<head></head><body>Other app</body>')
