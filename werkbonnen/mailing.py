"""Durable, automatic PDF mail after signing; no browser needs to stay open."""
import base64
from contextlib import closing
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import threading
import time
import uuid

import requests
from flask import abort, current_app, jsonify, request

DEFAULT_OFFICE = 'info@janbosschilderwerken.nl'
EMAIL = re.compile(r'[^\s@<>]+@[^\s@<>]+\.[^\s@<>]+')
MAX_PDF_BYTES = 14 * 1024 * 1024
STATES = {
    'queued': 'Klaar voor verzending naar klant en kantoor.',
    'sending': 'Werkbon wordt naar de maildienst verstuurd.',
    'retry': 'De maildienst is tijdelijk bezet. Er volgt automatisch een nieuwe poging.',
    'sent': 'Verzonden naar de maildienst voor klant en kantoor.',
    'failed': 'E-mail kon niet worden verstuurd.',
    'partial': 'De werkbon is nog niet naar alle ontvangers verstuurd.',
    'unknown': 'Ontvangst door de maildienst is onzeker. Controleer eerst of de e-mail is aangekomen.',
    'waiting_configuration': 'Mailinstellingen ontbreken of zijn ongeldig.',
    'cancelled': 'Verzending gestopt omdat de werkbon is verwijderd.',
}


def settings():
    override = current_app.config.get('WERKBON_MAIL_SETTINGS')
    if override is not None:
        return dict(override)
    smtp_path = Path(current_app.config['WERKBON_DATA_DIR']) / '.smtp-config.json'
    try:
        smtp_settings = json.loads(smtp_path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        smtp_settings = {}
    if isinstance(smtp_settings, dict) and smtp_settings.get('transport') == 'smtp':
        return smtp_settings
    path = Path(current_app.config['WERKBON_DATA_DIR']) / '.mail-config.json'
    try:
        stored = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        stored = {}
    return {
        'api_key': os.getenv('WERKBON_BREVO_API_KEY') or stored.get('api_key') or os.getenv('BREVO_API_KEY', ''),
        'sender_email': os.getenv('WERKBON_MAIL_FROM_EMAIL') or stored.get('sender_email') or os.getenv('BREVO_FROM_EMAIL', ''),
        'sender_name': os.getenv('WERKBON_MAIL_FROM_NAME') or stored.get('sender_name') or 'Jan Bos Werkbonnen',
        'office_email': os.getenv('WERKBON_MAIL_OFFICE') or stored.get('office_email') or DEFAULT_OFFICE,
    }


def configured(config):
    if config.get('transport') == 'smtp':
        try:
            return bool(EMAIL.fullmatch(config.get('sender_email', ''))
                and EMAIL.fullmatch(config.get('office_email', ''))
                and re.fullmatch(r'[A-Za-z0-9.-]+', config.get('smtp_host', ''))
                and 1 <= int(config.get('smtp_port', 0)) <= 65535
                and config.get('smtp_security') in ('ssl', 'starttls')
                and config.get('smtp_username') and config.get('smtp_password'))
        except (TypeError, ValueError):
            return False
    return bool(config.get('api_key') and EMAIL.fullmatch(config.get('sender_email', ''))
                and EMAIL.fullmatch(config.get('office_email', '')))


def status(order_id):
    from . import db
    item = db().execute('SELECT state,attempts,updated_at,sent_at,error FROM work_order_mail WHERE order_id=?',
                        (order_id,)).fetchone()
    if not item:
        return {'state': 'not_queued', 'message': 'Nog niet per e-mail verstuurd.', 'attempts': 0}
    data = dict(item)
    data['message'] = STATES.get(data['state'], data['state'])
    return data


def finish(order_id, lease, state, error='', message_id='', delay=0):
    from . import db, now
    with db():
        db().execute("""UPDATE work_order_mail SET state=?,error=?,message_id=?,
            next_attempt=?,lease=NULL,lease_until=0,updated_at=?,sent_at=?
            WHERE order_id=? AND lease=? AND state='sending'""",
            (state, error, message_id, time.time() + delay, now(),
             now() if state == 'sent' else None, order_id, lease))


def process_one():
    """Claim one durable job. A lost provider response is never blindly retried."""
    from . import db, now
    from .pdf_export import build_work_order_pdf
    epoch = time.time()
    lease = secrets.token_hex(16)
    with db():
        db().execute('BEGIN IMMEDIATE')
        db().execute("""UPDATE work_order_mail SET state='unknown',lease=NULL,lease_until=0,
            error='De vorige verzending is onderbroken. Controleer eerst of de mail is aangekomen.',
            updated_at=? WHERE state='sending' AND lease_until<?""", (now(), epoch))
        job = db().execute("""SELECT * FROM work_order_mail
            WHERE state IN ('queued','retry','waiting_configuration') AND next_attempt<=?
            ORDER BY updated_at,order_id LIMIT 1""", (epoch,)).fetchone()
        if job is None:
            return False
        order_id = job['order_id']
        db().execute("""UPDATE work_order_mail SET state='sending',lease=?,lease_until=?,updated_at=?
            WHERE order_id=?""", (lease, epoch + 600, now(), order_id))
    try:
        record = db().execute('SELECT * FROM orders WHERE id=?', (order_id,)).fetchone()
        if record is None or record['deleted_at']:
            finish(order_id, lease, 'cancelled')
            return True
        if record['status'] != 'completed':
            finish(order_id, lease, 'failed', 'De werkbon is nog niet ondertekend.')
            return True
        config = settings()
        if not configured(config):
            finish(order_id, lease, 'waiting_configuration', 'Laat kantoor de mailinstellingen controleren.', delay=60)
            return True
        order = json.loads(record['data'])
        order.update({key: record[key] for key in
            ('id', 'status', 'version', 'created_at', 'updated_at', 'signed_at', 'signed_by')})
        order['number'] = f"WB-{record['id']:05d}"
        order['photos'] = [dict(photo) for photo in db().execute(
            "SELECT id,category FROM photos WHERE order_id=? AND category IN ('before','after')",
            (order_id,))]
        order['signature_url'] = '/files/' + record['signature_id'] if record['signature_id'] else None
        customer = order.get('email', '').strip()
        if not EMAIL.fullmatch(customer):
            finish(order_id, lease, 'failed', 'Het e-mailadres van de klant is ongeldig.')
            return True
        snapshot_root = Path(current_app.config['WERKBON_DATA_DIR']) / 'mail-pdfs'
        snapshot_root.mkdir(exist_ok=True)
        request_id = job['request_id'] or str(uuid.uuid4())
        # Only server-generated UUIDs are used as storage names.
        uuid.UUID(request_id)
        snapshot = snapshot_root / (request_id + '.pdf')
        if not snapshot.exists():
            document = build_work_order_pdf(order, current_app.config['WERKBON_DATA_DIR'])
            if len(document) > MAX_PDF_BYTES:
                finish(order_id, lease, 'failed', 'De werkbon-PDF is groter dan 14 MB. Neem contact op met kantoor.')
                return True
            temporary = snapshot.with_suffix('.tmp-' + lease)
            try:
                with temporary.open('xb') as target:
                    target.write(document)
                os.replace(temporary, snapshot)
            finally:
                temporary.unlink(missing_ok=True)
        document = snapshot.read_bytes()
        recipients = json.loads(job['recipients']) if job['recipients'] else {
            'customer': customer, 'office': config['office_email']}
        with db():
            db().execute('''UPDATE work_order_mail SET request_id=?,recipients=?,attempts=attempts+1
                WHERE order_id=? AND lease=?''',
                (request_id, json.dumps(recipients), order_id, lease))
        latest = db().execute('SELECT deleted_at FROM orders WHERE id=?', (order_id,)).fetchone()
        if latest is None or latest['deleted_at']:
            finish(order_id, lease, 'cancelled')
            return True
        project = ' '.join(order['project'].split())[:200]
        body = {
            'sender': {'email': config['sender_email'], 'name': config['sender_name']},
            'to': [{'email': recipients['customer']}],
            'replyTo': {'email': recipients['office'], 'name': 'Jan Bos Glas en Schilderwerken'},
            'subject': 'Werkbon ' + order['number'] + ' - ' + project,
            'textContent': ('Beste klant,\n\nIn de bijlage ontvangt u de ondertekende werkbon voor ' +
                order['address'] + '.\nBonnummer: ' + order['number'] +
                '\n\nMet vriendelijke groet,\nJan Bos Glas en Schilderwerken\n'),
            'attachment': [{'name': 'Werkbon_' + order['number'] + '.pdf',
                            'content': base64.b64encode(document).decode('ascii')}],
            'headers': {'IdempotencyKey': request_id},
            'tags': ['werkbon'],
        }
        if recipients['customer'].casefold() != recipients['office'].casefold():
            body['bcc'] = [{'email': recipients['office']}]
    except Exception:
        current_app.logger.exception('PDF voorbereiden voor werkbon %s is mislukt', order_id)
        finish(order_id, lease, 'failed', 'De werkbon-PDF kon niet worden voorbereid.')
        return True

    if config.get('transport') == 'smtp':
        from .smtp_transport import send
        delivered = json.loads(job['delivered'] or '[]')

        def accepted(address):
            # Persist each DATA acceptance so a retry never repeats confirmed recipients.
            delivered.append(address)
            with db():
                changed = db().execute('UPDATE work_order_mail SET delivered=? WHERE order_id=? AND lease=?',
                    (json.dumps(delivered), order_id, lease)).rowcount
                if changed != 1:
                    raise RuntimeError('Verzendlease is gewijzigd.')
        result = send(config, body, document, delivered, accepted)
        if result.get('temporary'):
            attempts = db().execute('SELECT attempts FROM work_order_mail WHERE order_id=?', (order_id,)).fetchone()[0]
            if attempts < 5:
                finish(order_id, lease, 'retry', result['error'], delay=60)
                return True
        finish(order_id, lease, result['state'], result['error'], message_id=result['message_id'])
        return True

    try:
        response = requests.post('https://api.brevo.com/v3/smtp/email',
            headers={'api-key': config['api_key'], 'accept': 'application/json'},
            json=body, timeout=(10, 45))
    except requests.RequestException:
        finish(order_id, lease, 'unknown', 'Het antwoord van de maildienst ontbreekt. Controleer eerst of de mail is aangekomen.')
        return True
    if response.status_code == 429:
        attempts = db().execute('SELECT attempts FROM work_order_mail WHERE order_id=?', (order_id,)).fetchone()[0]
        if attempts < 5:
            try:
                delay = min(3600, max(30, int(response.headers.get('Retry-After', '60'))))
            except (TypeError, ValueError):
                delay = 60
            finish(order_id, lease, 'retry', delay=delay)
        else:
            finish(order_id, lease, 'failed', 'De maildienst blijft bezet. Probeer het later opnieuw.')
    elif response.status_code in (200, 201, 202):
        try:
            result = response.json()
            message_id = result.get('messageId') or next(iter(result.get('messageIds') or []), '')
        except (ValueError, TypeError, AttributeError):
            message_id = ''
        if isinstance(message_id, str) and message_id:
            finish(order_id, lease, 'sent', message_id=message_id[:500])
        else:
            finish(order_id, lease, 'unknown', 'De maildienst gaf geen verzendbevestiging. Controleer eerst of de mail is aangekomen.')
    elif response.status_code >= 500 or response.status_code in (408, 409):
        finish(order_id, lease, 'unknown', 'De maildienst gaf geen zeker antwoord. Controleer eerst of de mail is aangekomen.')
    else:
        finish(order_id, lease, 'failed', 'De maildienst heeft de verzending geweigerd (HTTP ' +
               str(response.status_code) + '). Laat kantoor de mailinstellingen controleren.')
    return True


def worker(app):
    while True:
        time.sleep(5)
        try:
            with app.app_context():
                process_one()
        except Exception:
            app.logger.exception('Werkbonmail-wachtrij kon niet worden verwerkt')


def install():
    from . import bp, db, row, checked_request, check_version, body, now
    if getattr(bp, '_automatic_work_order_mail', False):
        return
    bp._automatic_work_order_mail = True

    @bp.record_once
    def mail_schema(state):
        with closing(sqlite3.connect(state.app.config['WERKBON_DB'])) as conn, conn:
            conn.executescript('''CREATE TABLE IF NOT EXISTS work_order_mail (
                order_id INTEGER PRIMARY KEY REFERENCES orders(id),
                state TEXT NOT NULL DEFAULT 'queued', attempts INTEGER NOT NULL DEFAULT 0,
                next_attempt REAL NOT NULL DEFAULT 0, lease TEXT, lease_until REAL NOT NULL DEFAULT 0,
                request_id TEXT, recipients TEXT, message_id TEXT, error TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL, sent_at TEXT, delivered TEXT NOT NULL DEFAULT '[]');
                CREATE TRIGGER IF NOT EXISTS queue_signed_work_order_mail
                AFTER UPDATE OF status ON orders
                WHEN NEW.status='completed' AND OLD.status!='completed'
                BEGIN
                    INSERT OR IGNORE INTO work_order_mail(order_id,updated_at)
                    VALUES(NEW.id,NEW.updated_at);
                END;''')
            conn.execute('BEGIN IMMEDIATE')
            if 'delivered' not in {column[1] for column in conn.execute('PRAGMA table_info(work_order_mail)')}:
                conn.execute("ALTER TABLE work_order_mail ADD COLUMN delivered TEXT NOT NULL DEFAULT '[]'")
        if not state.app.config.get('TESTING') and state.app.config.get('WERKBON_MAIL_WORKER_ENABLED', True):
            threading.Thread(target=worker, args=(state.app,), daemon=True, name='werkbon-mail').start()

    @bp.get('/api/orders/<int:order_id>/email')
    @checked_request()
    def email_status(order_id):
        row(order_id)
        return jsonify(status(order_id))

    @bp.post('/api/orders/<int:order_id>/email')
    @checked_request(office=True)
    def retry_email(order_id):
        data = body()
        with db():
            db().execute('BEGIN IMMEDIATE')
            record = row(order_id)
            check_version(record, data.get('version'))
            if record['status'] != 'completed':
                abort(409, 'Laat de werkbon eerst door de klant ondertekenen.')
            old = db().execute('SELECT * FROM work_order_mail WHERE order_id=?', (order_id,)).fetchone()
            if old and old['state'] in ('sent', 'queued', 'retry', 'sending'):
                return jsonify(status(order_id))
            if old and old['state'] == 'unknown' and data.get('confirm_possible_duplicate') is not True:
                abort(409, 'Controleer eerst of de mail al is aangekomen voordat je opnieuw verstuurt.')
            if old:
                db().execute("""UPDATE work_order_mail SET state='queued',next_attempt=0,
                    lease=NULL,lease_until=0,error='',updated_at=? WHERE order_id=?""", (now(), order_id))
            else:
                db().execute('INSERT INTO work_order_mail(order_id,updated_at) VALUES(?,?)', (order_id, now()))
        return jsonify(status(order_id))
