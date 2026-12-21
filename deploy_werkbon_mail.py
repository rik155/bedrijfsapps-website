#!/usr/bin/env python3
"""Enable automatic PDF email on the running VPS work-order module."""
import argparse
import ast
import io
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request

REPO = 'https://raw.githubusercontent.com/rik155/bedrijfsapps-website/'
HOOK = '\n# Automatic signed work-order mail (2026-12-21).\nfrom .mailing import install as _install_work_order_mail\n_install_work_order_mail()\n'
SCRIPT = '  <script src="/werkbonnen/static/mailing.js?v=20261221" defer></script>\n'
NEW_FILES = ('werkbonnen/mailing.py', 'werkbonnen/static/mailing.js', 'tests/test_mail.py')


def run(args, **kwargs):
    return subprocess.run(args, check=True, **kwargs)


def patch_module(text):
    tree = ast.parse(text)
    names = {node.name for node in tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}
    required = {'init_app', 'db', 'row', 'unlocked', 'checked_request', 'api_base', 'now', 'payload'}
    if not required <= names:
        raise RuntimeError('De werkbonnenversie wijkt af. Er is niets aangepast.')
    if '_install_work_order_mail()' not in text:
        text += HOOK
    compile(text, 'werkbonnen/__init__.py', 'exec')
    return text


def patch_template(text):
    if 'mailing.js?v=20261221' in text:
        return text
    if text.count('</head>') != 1 or 'id="detail"' not in text:
        raise RuntimeError('Het werkbonnenscherm wijkt af. Er is niets aangepast.')
    return text.replace('</head>', SCRIPT + '</head>')


def valid_mail_settings(value):
    email = r'[^\s@<>]+@[^\s@<>]+\.[^\s@<>]+'
    return bool(isinstance(value, dict) and value.get('api_key') and
                re.fullmatch(email, str(value.get('sender_email') or '')) and
                re.fullmatch(email, str(value.get('office_email') or '')))


def from_environment(values):
    from email.utils import parseaddr
    address = values.get('WERKBON_MAIL_FROM_EMAIL') or values.get('BREVO_FROM_EMAIL') or values.get('MAIL_FROM', '')
    return dict(api_key=values.get('WERKBON_BREVO_API_KEY') or values.get('BREVO_API_KEY', ''),
        sender_email=parseaddr(address)[1],
        sender_name='Jan Bos Werkbonnen',
        office_email=values.get('WERKBON_MAIL_OFFICE') or 'info@janbosschilderwerken.nl')


def read_environment_file(path):
    values = {}
    if path.is_file():
        for line in path.read_text().splitlines():
            line = line.strip()
            if line.startswith('export '):
                line = line[7:]
            if not line or line.startswith('#') or '=' not in line:
                continue
            key, value = line.split('=', 1)
            values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def prepare_mail_settings(container):
    import getpass
    import json
    read_config = """
import json, os
from pathlib import Path
root = Path(os.getenv('WERKBON_DATA_DIR', str(Path.home()/'.local/share/janbos-werkbonnen')))
path = root/'.mail-config.json'
try:
    config = json.loads(path.read_text())
except (OSError, ValueError):
    config = {}
print(json.dumps(config))
"""
    current = json.loads(subprocess.check_output(
        ['docker', 'exec', container, 'python', '-c', read_config], text=True))
    candidate = current if valid_mail_settings(current) else None
    if candidate is None:
        inspected = json.loads(subprocess.check_output(['docker', 'inspect', container], text=True))[0]
        env = dict(item.split('=', 1) for item in inspected['Config'].get('Env', []) if '=' in item)
        value = from_environment(env)
        if valid_mail_settings(value):
            candidate = value
    if candidate is None:
        value = from_environment(read_environment_file(Path.home()/'bedrijfsapps-website/.env'))
        if valid_mail_settings(value):
            candidate = value
    if candidate is None:
        names = subprocess.check_output(['docker', 'ps', '--format', '{{.Names}}'], text=True).splitlines()
        for name in sorted(names):
            if name == container or not re.search(r'(regie|glaszetter)', name, re.I):
                continue
            inspected = json.loads(subprocess.check_output(['docker', 'inspect', name], text=True))[0]
            env = dict(item.split('=', 1) for item in inspected['Config'].get('Env', []) if '=' in item)
            value = from_environment(env)
            if valid_mail_settings(value):
                candidate = value
                break
    if candidate is None:
        if not sys.stdin.isatty():
            raise RuntimeError('Geen bestaande Brevo-instellingen gevonden. Start deze installer rechtstreeks in het VPS-venster.')
        print('Geen bestaande mailinstellingen gevonden. Vul de bestaande Brevo-gegevens hier op de VPS in.')
        candidate = dict(api_key=getpass.getpass('Brevo API-sleutel (verborgen): ').strip(),
            sender_email=input('Geverifieerd afzender-e-mailadres in Brevo: ').strip(),
            sender_name='Jan Bos Werkbonnen', office_email='info@janbosschilderwerken.nl')
        if not valid_mail_settings(candidate):
            raise RuntimeError('Mailinstellingen zijn onvolledig; de werkbonnencode is niet gewijzigd.')
    # Secrets travel only over stdin to the existing container and remain in its private data volume.
    save_config = """
import json, os, sys, tempfile
from pathlib import Path
root = Path(os.getenv('WERKBON_DATA_DIR', str(Path.home()/'.local/share/janbos-werkbonnen')))
if not root.is_dir():
    raise RuntimeError('Bestaande werkbonnenopslag niet gevonden')
config = json.load(sys.stdin)
handle, temporary = tempfile.mkstemp(prefix='.mail-config-', dir=root)
try:
    with os.fdopen(handle, 'w') as stream:
        json.dump(config, stream)
    os.chmod(temporary, 0o600)
    os.replace(temporary, root/'.mail-config.json')
finally:
    Path(temporary).unlink(missing_ok=True)
"""
    run(['docker', 'exec', '-i', container, 'python', '-c', save_config],
        input=json.dumps(candidate).encode())
    print('Mailinstellingen gereed. Kantoor: ' + candidate['office_email'], flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--release', required=True)
    parser.add_argument('--container', default='bedrijfsapps-website')
    options = parser.parse_args()
    if not re.fullmatch('[a-f0-9]{40}', options.release):
        parser.error('Gebruik de volledige release-commit.')
    container = options.container
    run(['docker', 'inspect', container], stdout=subprocess.DEVNULL)
    root = Path.home() / 'janbos-backups'
    root.mkdir(exist_ok=True, mode=0o700)
    prepare_mail_settings(container)
    backup = Path(tempfile.mkdtemp(prefix='werkbon-mail-', dir=root))
    print('Back-up:', backup, flush=True)
    original = backup / 'original'
    original.mkdir()
    run(['docker', 'cp', container + ':/app/werkbonnen', str(original)])
    candidate = backup / 'candidate'
    shutil.copytree(original, candidate)
    for name in NEW_FILES:
        target = candidate / name
        target.parent.mkdir(parents=True, exist_ok=True)
        with urllib.request.urlopen(REPO + options.release + '/' + name, timeout=60) as response:
            content = response.read()
        target.write_bytes(content)
    module = candidate / 'werkbonnen/__init__.py'
    template = candidate / 'werkbonnen/templates/werkbon.html'
    module.write_text(patch_module(module.read_text()), encoding='utf-8')
    template.write_text(patch_template(template.read_text()), encoding='utf-8')
    for file in (candidate / 'werkbonnen').rglob('*.py'):
        compile(file.read_bytes(), str(file), 'exec')
    archive = io.BytesIO()
    with tarfile.open(fileobj=archive, mode='w') as bundle:
        for file in candidate.rglob('*'):
            if '__pycache__' in file.parts or not file.is_file():
                continue
            if file.is_symlink():
                raise RuntimeError('Onverwachte symlink in de werkbonnenmodule.')
            info = tarfile.TarInfo(file.relative_to(candidate).as_posix())
            content = file.read_bytes()
            info.size = len(content)
            bundle.addfile(info, io.BytesIO(content))
    test_code = """
import io, os, pathlib, subprocess, sys, tarfile, tempfile
with tempfile.TemporaryDirectory(prefix='werkbon-mail-test-') as folder:
    root = pathlib.Path(folder)
    with tarfile.open(fileobj=io.BytesIO(sys.stdin.buffer.read()), mode='r:') as bundle:
        for item in bundle:
            path = pathlib.PurePosixPath(item.name)
            if path.is_absolute() or '..' in path.parts or not item.isfile():
                raise RuntimeError('Ongeldig testarchief')
            target = root.joinpath(*path.parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(bundle.extractfile(item).read())
    subprocess.run([sys.executable, str(root/'tests/test_mail.py')],
        cwd=root, env={**os.environ, 'PYTHONPATH': str(root)}, check=True)
"""
    print('Testen op een tijdelijke database; bestaande werkbonnen blijven ongemoeid.', flush=True)
    run(['docker', 'exec', '-i', container, 'python', '-c', test_code], input=archive.getvalue())

    changed = ['werkbonnen/__init__.py', 'werkbonnen/templates/werkbon.html',
               'werkbonnen/mailing.py', 'werkbonnen/static/mailing.js']
    # Preserve the source checkout too when that package exists on this VPS.
    source = Path.home() / 'bedrijfsapps-website'
    source_plan = {}
    if (source / 'werkbonnen/__init__.py').is_file():
        source_plan['werkbonnen/__init__.py'] = patch_module((source / 'werkbonnen/__init__.py').read_text()).encode()
        source_plan['werkbonnen/templates/werkbon.html'] = patch_template((source / 'werkbonnen/templates/werkbon.html').read_text()).encode()
        for name in changed[2:]:
            source_plan[name] = (candidate / name).read_bytes()
    source_original = backup / 'source'
    for name in source_plan:
        old = source / name
        if old.exists():
            target = source_original / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(old, target)
    attempted = []
    source_attempted = []
    probe = """
import os, urllib.request
url = 'http://127.0.0.1:' + os.getenv('PORT','80') + '/werkbonnen/kantoor'
with urllib.request.urlopen(url, timeout=5) as response:
    assert response.status == 200 and b'mailing.js?v=20261221' in response.read()
url = 'http://127.0.0.1:' + os.getenv('PORT','80') + '/werkbonnen/static/mailing.js?v=20261221'
with urllib.request.urlopen(url, timeout=5) as response:
    assert response.status == 200 and b'Werkbon per e-mail' in response.read()
"""
    try:
        for name in changed:
            attempted.append(name)
            run(['docker', 'cp', str(candidate / name), container + ':/app/' + name])
        for name, content in source_plan.items():
            source_attempted.append(name)
            target = source / name
            target.parent.mkdir(parents=True, exist_ok=True)
            temporary = target.with_name(target.name + '.bijlagen-new')
            temporary.write_bytes(content)
            if target.exists():
                shutil.copymode(target, temporary)
            os.replace(temporary, target)
        run(['docker', 'restart', container], stdout=subprocess.DEVNULL)
        for attempt in range(20):
            check = subprocess.run(['docker', 'exec', container, 'python', '-c', probe],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if check.returncode == 0:
                break
            time.sleep(2)
        else:
            raise RuntimeError('Controle na herstart is mislukt.')
    except BaseException:
        print('Update niet afgerond; oorspronkelijke bestanden worden hersteld.', flush=True)
        for name in attempted:
            old = original / name
            if old.exists():
                run(['docker', 'cp', str(old), container + ':/app/' + name])
            else:
                run(['docker', 'exec', container, 'python', '-c',
                     'from pathlib import Path; Path(' + repr('/app/' + name) + ').unlink(missing_ok=True)'])
        for name in source_attempted:
            old = source_original / name
            if old.exists():
                shutil.copy2(old, source / name)
            else:
                (source / name).unlink(missing_ok=True)
        run(['docker', 'restart', container], stdout=subprocess.DEVNULL)
        raise
    print('Klaar: na ondertekenen wordt de PDF automatisch naar klant en kantoor gemaild.', flush=True)
    print('Open een werkbon om de verzendstatus te bekijken.', flush=True)
    if not source_plan:
        print('De broncheckout was niet beschikbaar. De update staat in de draaiende container en de back-upmap.')
    print('Back-up:', backup)


if __name__ == '__main__':
    main()
