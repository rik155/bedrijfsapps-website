#!/usr/bin/env python3
"""Add attachments to the current VPS work-order module, preserving local changes."""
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
HOOK = '\n# Office file attachments (2026-12-21).\nfrom .attachments import install as _install_office_attachments\n_install_office_attachments()\n'
SCRIPT = '  <link rel="stylesheet" href="/werkbonnen/static/attachments.css?v=20261221">\n  <script src="/werkbonnen/static/attachments.js?v=20261221" defer></script>\n'
NEW_FILES = ('werkbonnen/attachments.py', 'werkbonnen/static/attachments.js', 'werkbonnen/static/attachments.css', 'tests/test_attachments.py')


def run(args, **kwargs):
    return subprocess.run(args, check=True, **kwargs)


def patch_module(text):
    tree = ast.parse(text)
    names = {node.name for node in tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}
    required = {'init_app', 'db', 'row', 'unlocked', 'checked_request', 'api_base', 'now', 'payload'}
    if not required <= names:
        raise RuntimeError('De werkbonnenversie wijkt af. Er is niets aangepast.')
    if '_install_office_attachments()' not in text:
        text += HOOK
    compile(text, 'werkbonnen/__init__.py', 'exec')
    return text


def patch_template(text):
    if 'attachments.js?v=20261221' in text:
        return text
    if text.count('</head>') != 1 or 'id="detail"' not in text:
        raise RuntimeError('Het werkbonnenscherm wijkt af. Er is niets aangepast.')
    return text.replace('</head>', SCRIPT + '</head>')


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
    backup = Path(tempfile.mkdtemp(prefix='werkbon-bijlagen-', dir=root))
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
with tempfile.TemporaryDirectory(prefix='werkbon-bijlagen-test-') as folder:
    root = pathlib.Path(folder)
    with tarfile.open(fileobj=io.BytesIO(sys.stdin.buffer.read()), mode='r:') as bundle:
        for item in bundle:
            path = pathlib.PurePosixPath(item.name)
            if path.is_absolute() or '..' in path.parts or not item.isfile():
                raise RuntimeError('Ongeldig testarchief')
            target = root.joinpath(*path.parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(bundle.extractfile(item).read())
    subprocess.run([sys.executable, str(root/'tests/test_attachments.py')],
        cwd=root, env={**os.environ, 'PYTHONPATH': str(root)}, check=True)
"""
    print('Testen op een tijdelijke database; bestaande werkbonnen blijven ongemoeid.', flush=True)
    run(['docker', 'exec', '-i', container, 'python', '-c', test_code], input=archive.getvalue())

    changed = ['werkbonnen/__init__.py', 'werkbonnen/templates/werkbon.html',
               'werkbonnen/attachments.py', 'werkbonnen/static/attachments.js', 'werkbonnen/static/attachments.css']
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
    assert response.status == 200 and b'attachments.js?v=20261221' in response.read()
url = 'http://127.0.0.1:' + os.getenv('PORT','80') + '/werkbonnen/static/attachments.js?v=20261221'
with urllib.request.urlopen(url, timeout=5) as response:
    assert response.status == 200 and b'Bijlagen van kantoor' in response.read()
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
    print('Klaar: open een werkbon op kantoor en kies Bestand toevoegen.', flush=True)
    print('Medewerkers zien dezelfde bestanden bij Bijlagen van kantoor.', flush=True)
    if not source_plan:
        print('De broncheckout was niet beschikbaar. De update staat in de draaiende container en de back-upmap.')
    print('Back-up:', backup)


if __name__ == '__main__':
    main()
