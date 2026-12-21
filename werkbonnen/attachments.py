"""Office attachments shared with the existing work-order readers."""
import io
import sqlite3
from contextlib import closing
import secrets
from pathlib import Path
from flask import abort, current_app, jsonify, request, send_file
from PIL import Image, UnidentifiedImageError

MAX_FILE_SIZE = 15 * 1024 * 1024
MAX_FILES = 20
ALLOWED = {'.pdf', '.jpg', '.jpeg', '.png', '.webp', '.doc', '.docx',
           '.xls', '.xlsx', '.csv', '.txt', '.dwg', '.dxf', '.zip'}
INLINE = {'.pdf': 'application/pdf', '.jpg': 'image/jpeg',
          '.jpeg': 'image/jpeg', '.png': 'image/png', '.webp': 'image/webp'}


def install():
    from . import bp, db, row, unlocked, checked_request, api_base, now, payload
    if getattr(bp, '_office_attachments', False):
        return
    bp._office_attachments = True

    @bp.record_once
    def attachment_schema(state):
        with state.app.app_context():
            root = Path(current_app.config['WERKBON_DATA_DIR']) / 'attachments'
            root.mkdir(exist_ok=True)
            with closing(sqlite3.connect(current_app.config['WERKBON_DB'])) as conn, conn:
                conn.execute('''CREATE TABLE IF NOT EXISTS attachments (
                    id TEXT PRIMARY KEY,
                    order_id INTEGER NOT NULL REFERENCES orders(id),
                    name TEXT NOT NULL, size INTEGER NOT NULL,
                    mime TEXT NOT NULL, inline INTEGER NOT NULL,
                    created_at TEXT NOT NULL)''')
                conn.execute('CREATE INDEX IF NOT EXISTS attachments_order ON attachments(order_id)')

    def metadata(item):
        return {'id': item['id'], 'name': item['name'], 'size': item['size'],
                'url': api_base() + '/files/attachments/' + item['id'],
                'created_at': item['created_at']}

    @bp.get('/api/orders/<int:order_id>/attachments')
    @checked_request()
    def list_attachments(order_id):
        row(order_id)
        return jsonify(attachments=[metadata(item) for item in db().execute(
            'SELECT * FROM attachments WHERE order_id=? ORDER BY created_at,id', (order_id,))])

    @bp.post('/api/orders/<int:order_id>/attachments')
    @checked_request(office=True)
    def upload_attachment(order_id):
        upload = request.files.get('file')
        if upload is None:
            abort(400, 'Kies een bestand.')
        name = (upload.filename or '').replace('\\', '/').rsplit('/', 1)[-1]
        name = ''.join(c for c in name if ord(c) >= 32 and ord(c) != 127).strip()
        extension = Path(name).suffix.lower()
        if not name or len(name) > 180 or extension not in ALLOWED:
            abort(400, 'Gebruik PDF, een afbeelding, Word, Excel, CSV, TXT, DWG, DXF of ZIP.')
        content = upload.stream.read(MAX_FILE_SIZE + 1)
        if not content:
            abort(400, 'Dit bestand is leeg.')
        if len(content) > MAX_FILE_SIZE:
            abort(413, 'Een bijlage mag maximaal 15 MB zijn.')
        if extension == '.pdf' and not content.startswith(b'%PDF-'):
            abort(400, 'Dit is geen geldig PDF-bestand.')
        if extension in {'.jpg', '.jpeg', '.png', '.webp'}:
            try:
                with Image.open(io.BytesIO(content)) as image:
                    expected = {'.jpg': 'JPEG', '.jpeg': 'JPEG', '.png': 'PNG', '.webp': 'WEBP'}
                    if image.format != expected[extension]:
                        abort(400, 'De afbeelding heeft een ander bestandstype dan de extensie.')
                    image.verify()
            except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
                abort(400, 'Dit is geen geldige afbeelding.')
        file_id = secrets.token_hex(16)
        target = Path(current_app.config['WERKBON_DATA_DIR']) / 'attachments' / file_id
        created = False
        try:
            with db():
                db().execute('BEGIN IMMEDIATE')
                record = row(order_id)
                unlocked(record, request.form.get('version', type=int))
                count = db().execute('SELECT COUNT(*) FROM attachments WHERE order_id=?', (order_id,)).fetchone()[0]
                if count >= MAX_FILES:
                    abort(400, 'Deze werkbon bevat al 20 bijlagen.')
                with target.open('xb') as output:
                    created = True
                    output.write(content)
                db().execute('INSERT INTO attachments VALUES(?,?,?,?,?,?,?)',
                             (file_id, order_id, name, len(content),
                              INLINE.get(extension, 'application/octet-stream'),
                              int(extension in INLINE), now()))
                db().execute('UPDATE orders SET version=version+1,updated_at=? WHERE id=?', (now(), order_id))
        except BaseException:
            if created:
                target.unlink(missing_ok=True)
            raise
        return jsonify(payload(row(order_id))), 201

    @bp.delete('/api/orders/<int:order_id>/attachments/<file_id>')
    @checked_request(office=True)
    def remove_attachment(order_id, file_id):
        data = request.get_json(silent=True) or {}
        if not isinstance(data, dict):
            abort(400, 'Ongeldige gegevens.')
        with db():
            db().execute('BEGIN IMMEDIATE')
            unlocked(row(order_id), data.get('version'))
            item = db().execute('SELECT * FROM attachments WHERE id=? AND order_id=?', (file_id, order_id)).fetchone()
            if item is None:
                abort(404, 'Bijlage niet gevonden.')
            db().execute('DELETE FROM attachments WHERE id=? AND order_id=?', (file_id, order_id))
            db().execute('UPDATE orders SET version=version+1,updated_at=? WHERE id=?', (now(), order_id))
        # A failed unlink must not turn a committed deletion into a retryable error.
        try:
            (Path(current_app.config['WERKBON_DATA_DIR']) / 'attachments' / file_id).unlink(missing_ok=True)
        except OSError:
            current_app.logger.exception('Bijlage kon niet uit opslag worden verwijderd: %s', file_id)
        return jsonify(payload(row(order_id)))

    @bp.get('/api/files/attachments/<file_id>')
    @checked_request()
    def open_attachment(file_id):
        item = db().execute('SELECT * FROM attachments WHERE id=?', (file_id,)).fetchone()
        if item is None:
            abort(404, 'Bijlage niet gevonden.')
        row(item['order_id'])
        target = Path(current_app.config['WERKBON_DATA_DIR']) / 'attachments' / item['id']
        if not target.is_file():
            abort(404, 'Bijlage niet gevonden.')
        response = send_file(target, mimetype=item['mime'], download_name=item['name'],
                             as_attachment=not bool(item['inline']), max_age=0)
        response.headers['Content-Security-Policy'] = "sandbox; default-src 'none'; frame-ancestors 'self'"
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['Cache-Control'] = 'no-store'
        return response
