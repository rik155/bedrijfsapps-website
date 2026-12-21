from pathlib import Path
import importlib.util
import pytest

spec = importlib.util.spec_from_file_location('field_deploy', Path(__file__).parents[1] / 'deploy_werkbon_indeling.py')
deploy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(deploy)

def test_additive_hook_preserves_live_customizations_and_is_idempotent():
    original = (Path(__file__).parents[1] / 'werkbonnen/templates/werkbon.html').read_text()
    original = original.replace(deploy.CSS, '').replace(deploy.SCRIPT, '')
    original = original.replace('</head>', '<!-- live navigation customization -->\n</head>')
    patched = deploy.patch_template(original)
    assert '<!-- live navigation customization -->' in patched
    assert patched.index('mailing.js') < patched.index('field-flow.js')
    assert deploy.patch_template(patched) == patched
    assert patched.replace(deploy.CSS, '').replace(deploy.SCRIPT, '') == original

def test_missing_mail_integration_stops_update():
    with pytest.raises(RuntimeError, match='ontbrekende'):
        deploy.patch_template('<head></head><main id="detail"></main>')

def test_unknown_layout_version_stops_update():
    original = (Path(__file__).parents[1] / 'werkbonnen/templates/werkbon.html').read_text()
    with pytest.raises(RuntimeError, match='andere versie'):
        deploy.patch_template(original.replace('field-flow.js?v=20261221', 'field-flow.js?v=other'))
