#!/usr/bin/env python3
"""Install only the employee work-order layout, preserving live code and SMTP settings."""
import argparse
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time
import urllib.request

REPO = 'https://raw.githubusercontent.com/rik155/bedrijfsapps-website/'
CSS = '  <link rel="stylesheet" href="/werkbonnen/static/field-flow.css?v=20261221">\n'
SCRIPT = '  <script src="/werkbonnen/static/field-flow.js?v=20261221" defer></script>\n'
TEMPLATE = 'werkbonnen/templates/werkbon.html'
ASSETS = ('werkbonnen/static/field-flow.js', 'werkbonnen/static/field-flow.css')

def patch_template(content):
    required = ('id="detail"', 'id="sign-dialog"', 'id="finish-order"',
                '/werkbonnen/static/attachments.js', '/werkbonnen/static/mailing.js')
    if not all(item in content for item in required) or content.count('</head>') != 1:
        raise RuntimeError('Onbekende werkbonnenversie of ontbrekende bijlagen/mail. Er is niets aangepast.')
    if SCRIPT.strip() in content and CSS.strip() in content:
        return content
    if 'field-flow.js' in content or 'field-flow.css' in content:
        raise RuntimeError('Er staat al een andere versie van de medewerkersindeling.')
    # Load after the existing render extensions, without replacing them.
    return content.replace('</head>', CSS + SCRIPT + '</head>')

def run(args, **kwargs):
    return subprocess.run(args, check=True, **kwargs)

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
    backup = Path(tempfile.mkdtemp(prefix='werkbon-indeling-', dir=root))
    print('Back-up:', backup, flush=True)
    original = backup / 'original'
    original.mkdir()
    run(['docker', 'cp', container + ':/app/werkbonnen', str(original)])
    candidate = backup / 'candidate'
    shutil.copytree(original, candidate)
    template = candidate / TEMPLATE
    template.write_text(patch_template(template.read_text()), encoding='utf-8')
    for name in ASSETS:
        with urllib.request.urlopen(REPO + options.release + '/' + name, timeout=60) as response:
            content = response.read()
        if not content:
            raise RuntimeError('Leeg updatebestand. Er is niets aangepast.')
        (candidate / name).write_bytes(content)
    changed = (*ASSETS, TEMPLATE)
    source = Path.home() / 'bedrijfsapps-website'
    source_plan = {}
    if (source / TEMPLATE).is_file():
        source_plan[TEMPLATE] = patch_template((source / TEMPLATE).read_text()).encode()
        for name in ASSETS:
            source_plan[name] = (candidate / name).read_bytes()
    source_original = backup / 'source'
    for name in source_plan:
        old = source / name
        if old.exists():
            target = source_original / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(old, target)
    attempted, source_attempted = [], []
    probe = """
import os, urllib.request
base = 'http://127.0.0.1:' + os.getenv('PORT','80')
for route in ('/werkbonnen/glaszetter', '/werkbonnen/kantoor'):
    with urllib.request.urlopen(base + route, timeout=5) as response:
        assert response.status == 200 and b'field-flow.js?v=20261221' in response.read()
for extension in ('js', 'css'):
    with urllib.request.urlopen(base + '/werkbonnen/static/field-flow.' + extension + '?v=20261221', timeout=5) as response:
        assert response.status == 200 and response.read()
"""
    try:
        # Install assets before enabling the template references.
        for name in changed:
            attempted.append(name)
            run(['docker', 'cp', str(candidate / name), container + ':/app/' + name])
        for name, content in source_plan.items():
            source_attempted.append(name)
            target = source / name
            target.parent.mkdir(parents=True, exist_ok=True)
            temporary = target.with_name(target.name + '.field-flow-new')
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
    print('Klaar: klant en bijlagen, foto voor, uitvoering, foto na, handtekening en versturen.', flush=True)
    print('Sluit de medewerkers-app helemaal en open hem opnieuw.')
    print('De mailinstellingen en opgeslagen werkbonnen zijn behouden.')
    print('Back-up:', backup)

if __name__ == '__main__':
    main()
