#!/usr/bin/env python3
"""Configure App mailbox SMTP and update work-order mail without replacing local changes."""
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
SCRIPT = '  <script src="/werkbonnen/static/mailing.js?v=20261221-smtp" defer></script>\n'
NEW_FILES = ('werkbonnen/mailing.py', 'werkbonnen/smtp_transport.py', 'werkbonnen/static/mailing.js', 'tests/test_mail.py', 'tests/test_smtp.py')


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
    if 'mailing.js?v=20261221-smtp' in text:
        return text
    if 'mailing.js?v=20261221"' in text:
        return text.replace('mailing.js?v=20261221"', 'mailing.js?v=20261221-smtp"')
    if text.count('</head>') != 1 or 'id="detail"' not in text:
        raise RuntimeError('Het werkbonnenscherm wijkt af. Er is niets aangepast.')
    return text.replace('</head>', SCRIPT + '</head>')


SMTP_CONFIG_CODE = "\nimport json, os, shutil, smtplib, ssl, sys, tempfile\nfrom pathlib import Path\ndata = json.load(sys.stdin)\nroot = Path(os.getenv('WERKBON_DATA_DIR', str(Path.home()/'.local/share/janbos-werkbonnen')))\npath = root/'.smtp-config.json'\naction = data['action']\n\ndef connection(config):\n    context = ssl.create_default_context()\n    client = None\n    try:\n        if config['smtp_security'] == 'ssl':\n            client = smtplib.SMTP_SSL(config['smtp_host'], config['smtp_port'], timeout=10, context=context)\n            client.ehlo()\n        else:\n            client = smtplib.SMTP(config['smtp_host'], config['smtp_port'], timeout=10)\n            client.ehlo()\n            if not client.has_extn('starttls'):\n                raise smtplib.SMTPNotSupportedError('STARTTLS vereist')\n            client.starttls(context=context)\n            client.ehlo()\n        if not client.has_extn('auth'):\n            raise smtplib.SMTPNotSupportedError('AUTH ontbreekt')\n        return client\n    except BaseException:\n        if client:\n            client.close()\n        raise\n\ndef close(client):\n    if client:\n        try:\n            client.quit()\n        except (OSError, smtplib.SMTPException):\n            pass\n        finally:\n            client.close()\n\ntry:\n    if action == 'read':\n        print(json.dumps({'ok': True, 'config': json.loads(path.read_text()) if path.exists() else None}))\n    elif action == 'write':\n        if not root.is_dir():\n            raise RuntimeError('Werkbonnenopslag ontbreekt')\n        config = data.get('config')\n        if config is None:\n            path.unlink(missing_ok=True)\n        else:\n            handle, temporary = tempfile.mkstemp(prefix='.smtp-config-', dir=root)\n            try:\n                with os.fdopen(handle, 'w') as stream:\n                    json.dump(config, stream)\n                os.chmod(temporary, 0o600)\n                os.replace(temporary, path)\n            finally:\n                Path(temporary).unlink(missing_ok=True)\n        print(json.dumps({'ok': True}))\n    elif action == 'probe':\n        found = None\n        failures = []\n        for port, security in ((587, 'starttls'), (465, 'ssl')):\n            client = None\n            try:\n                config = dict(smtp_host=data['host'], smtp_port=port, smtp_security=security)\n                client = connection(config)\n                found = config\n                break\n            except Exception as error:\n                failures.append(str(port) + ': ' + type(error).__name__)\n            finally:\n                close(client)\n        print(json.dumps({'ok': found is not None, 'endpoint': found, 'errors': failures}))\n    elif action == 'check':\n        config = data['config']\n        client = None\n        try:\n            client = connection(config)\n            client.login(config['smtp_username'], config['smtp_password'])\n            code, _ = client.mail(config['sender_email'])\n            client.rset()\n            if code != 250:\n                print(json.dumps({'ok': False, 'error': 'De mailserver staat App@janbosschilderwerken.nl niet als afzender toe.'}))\n            else:\n                print(json.dumps({'ok': True}))\n        except smtplib.SMTPAuthenticationError:\n            print(json.dumps({'ok': False, 'error': 'Aanmelding geweigerd. Controleer de gebruikersnaam en het (app)wachtwoord.'}))\n        finally:\n            close(client)\n    else:\n        raise ValueError('Onbekende actie')\nexcept Exception as error:\n    print(json.dumps({'ok': False, 'error': 'SMTP-controle mislukt: ' + type(error).__name__}))\n"

def smtp_call(container, action, **values):
    import json
    result = run(['docker', 'exec', '-i', container, 'python', '-c', SMTP_CONFIG_CODE],
        input=json.dumps(dict(action=action, **values)).encode(), stdout=subprocess.PIPE)
    answer = json.loads(result.stdout)
    if not answer.get('ok'):
        raise RuntimeError(answer.get('error') or
            'Geen beveiligde SMTP-verbinding gevonden. Controleer de uitgaande servernaam. ' +
            ', '.join(answer.get('errors', [])))
    return answer


def prepare_smtp_settings(container):
    import getpass
    if not sys.stdin.isatty():
        raise RuntimeError('Start deze installer rechtstreeks in het VPS-venster voor verborgen wachtwoordinvoer.')
    host = input('Uitgaande mailserver [mail.janbosschilderwerken.nl]: ').strip() or 'mail.janbosschilderwerken.nl'
    if not re.fullmatch(r'[A-Za-z0-9.-]+', host):
        raise RuntimeError('Gebruik uitsluitend de servernaam, zonder https:// of poort.')
    endpoint = smtp_call(container, 'probe', host=host)['endpoint']
    print('Beveiligde SMTP-verbinding gevonden op ' + host + ':' + str(endpoint['smtp_port']), flush=True)
    username = input('Gebruikersnaam [App@janbosschilderwerken.nl]: ').strip() or 'App@janbosschilderwerken.nl'
    password = getpass.getpass('Wachtwoord van deze mailbox (verborgen): ')
    if not username or not password:
        raise RuntimeError('De gebruikersnaam en het wachtwoord zijn nodig. Er is niets aangepast.')
    config = dict(endpoint, transport='smtp', sender_email='App@janbosschilderwerken.nl',
        sender_name='Jan Bos Werkbonnen', office_email='info@janbosschilderwerken.nl',
        smtp_username=username, smtp_password=password)
    smtp_call(container, 'check', config=config)
    print('Aanmelding en afzender gecontroleerd.', flush=True)
    return config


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
    smtp_previous = smtp_call(container, 'read')['config']
    smtp_settings = prepare_smtp_settings(container)
    backup = Path(tempfile.mkdtemp(prefix='werkbon-smtp-', dir=root))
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
    subprocess.run([sys.executable, '-m', 'unittest', 'discover', '-s', str(root/'tests'), '-p', 'test_*.py'],
        cwd=root, env={**os.environ, 'PYTHONPATH': str(root)}, check=True)
"""
    print('Testen op een tijdelijke database; bestaande werkbonnen blijven ongemoeid.', flush=True)
    run(['docker', 'exec', '-i', container, 'python', '-c', test_code], input=archive.getvalue())

    changed = ['werkbonnen/__init__.py', 'werkbonnen/templates/werkbon.html',
               'werkbonnen/mailing.py', 'werkbonnen/static/mailing.js', 'werkbonnen/smtp_transport.py']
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
    smtp_write_attempted = False
    probe = """
import os, urllib.request
url = 'http://127.0.0.1:' + os.getenv('PORT','80') + '/werkbonnen/kantoor'
with urllib.request.urlopen(url, timeout=5) as response:
    assert response.status == 200 and b'mailing.js?v=20261221-smtp' in response.read()
url = 'http://127.0.0.1:' + os.getenv('PORT','80') + '/werkbonnen/static/mailing.js?v=20261221-smtp'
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
        smtp_write_attempted = True
        smtp_call(container, 'write', config=smtp_settings)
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
        if smtp_write_attempted:
            smtp_call(container, 'write', config=smtp_previous)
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
