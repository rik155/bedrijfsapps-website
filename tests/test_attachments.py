import io
import json
from pathlib import Path
import tempfile
import unittest
from flask import Flask
from werkbonnen import init_app, db
from werkbonnen.access import issue_activation

PDF = b'%PDF-1.4\n% test document\n%%EOF\n'


class AttachmentTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.app = Flask(__name__)
        self.app.config.update(TESTING=True, SECRET_KEY='test-only',
            WERKBON_DATA_DIR=self.temp.name, WERKBON_SECURE_COOKIE=False)
        init_app(self.app)
        self.office = self.app.test_client()
        self.field = self.app.test_client()
        self.csrf = self.office.get('/werkbonnen/kantoor-api/session').get_json()['csrf']
        state = self.field.get('/werkbonnen/api/session').get_json()
        if not state.get('role'):
            invite = issue_activation(self.app.config['WERKBON_DB'], 'glaszetter', 'Test')
            response = self.field.post('/werkbonnen/api/activate',
                json={'token': invite['token']}, headers={'X-CSRF-Token': state['csrf']})
            self.assertEqual(response.status_code, 200)
        self.field_csrf = self.field.get('/werkbonnen/api/session').get_json()['csrf']
        self.order = self.office.post('/werkbonnen/kantoor-api/orders',
            headers=self.headers(), json=dict(project='Bijlagentest', name='Test',
            address='Teststraat 1', phone='0612345678', email='test@example.org',
            assignment='Testopdracht')).get_json()

    def tearDown(self):
        self.temp.cleanup()

    def headers(self):
        return {'X-CSRF-Token': self.csrf, 'X-Werkbon-Mode': 'kantoor'}

    def endpoint(self):
        return '/werkbonnen/kantoor-api/orders/' + str(self.order['id']) + '/attachments'

    def upload(self, content=PDF, name='Tekening.pdf', version=None):
        response = self.office.post(self.endpoint(), headers=self.headers(),
            data={'file': (io.BytesIO(content), name),
                  'version': str(self.order['version'] if version is None else version)})
        if response.status_code == 201:
            self.order = response.get_json()
        return response

    def files(self):
        return self.office.get(self.endpoint()).get_json()['attachments']

    def test_office_upload_shared_with_field_and_preserved_bytes(self):
        self.assertEqual(self.upload().status_code, 201)
        items = self.field.get('/werkbonnen/api/orders/' +
            str(self.order['id']) + '/attachments').get_json()['attachments']
        self.assertEqual(items[0]['name'], 'Tekening.pdf')
        response = self.field.get(items[0]['url'])
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data, PDF)
        self.assertEqual(response.headers['Cache-Control'], 'no-store')
        self.assertIn('inline', response.headers['Content-Disposition'])

    def test_field_cannot_upload_or_remove(self):
        self.assertEqual(self.upload().status_code, 201)
        item = self.files()[0]
        endpoint = '/werkbonnen/api/orders/' + str(self.order['id']) + '/attachments'
        headers = {'X-CSRF-Token': self.field_csrf, 'X-Werkbon-Mode': 'glaszetter'}
        response = self.field.post(endpoint, headers=headers,
            data={'file': (io.BytesIO(PDF), 'test.pdf'), 'version': str(self.order['version'])})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.field.delete(endpoint + '/' + item['id'],
            headers=headers, json={'version': self.order['version']}).status_code, 403)

    def test_version_conflict_and_csrf_leave_no_file(self):
        response = self.office.post(self.endpoint(),
            data={'file': (io.BytesIO(PDF), 'test.pdf'), 'version': str(self.order['version'])})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.upload(version=0).status_code, 409)
        self.assertEqual(self.files(), [])
        self.assertEqual(list((Path(self.temp.name) / 'attachments').iterdir()), [])

    def test_empty_oversize_and_unsafe_file_types_rejected(self):
        self.assertEqual(self.upload(b'', 'test.pdf').status_code, 400)
        self.assertEqual(self.upload(b'x' * (15 * 1024 * 1024 + 1), 'test.txt').status_code, 413)
        self.assertEqual(self.upload(b'<script/>', 'test.html').status_code, 400)
        self.assertEqual(self.upload(b'not pdf', 'test.pdf').status_code, 400)
        self.assertEqual(self.upload(b'not image', 'test.png').status_code, 400)
        self.assertEqual(self.files(), [])

    def test_trash_hides_file_restore_brings_it_back(self):
        self.assertEqual(self.upload().status_code, 201)
        file_url = self.files()[0]['url']
        order_url = '/werkbonnen/kantoor-api/orders/' + str(self.order['id'])
        response = self.office.delete(order_url, headers=self.headers(),
            json={'version': self.order['version']})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.office.get(file_url).status_code, 404)
        self.assertEqual(self.office.get(self.endpoint()).status_code, 404)
        response = self.office.post(order_url + '/restore', headers=self.headers(),
            json={'version': self.order['version'] + 1})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.office.get(file_url).data, PDF)

    def test_completed_order_is_readable_but_immutable(self):
        self.assertEqual(self.upload().status_code, 201)
        item = self.files()[0]
        with self.app.app_context(), db():
            db().execute("UPDATE orders SET status='completed' WHERE id=?", (self.order['id'],))
        self.assertEqual(self.upload().status_code, 409)
        self.assertEqual(self.office.delete(self.endpoint() + '/' + item['id'],
            headers=self.headers(), json={'version': self.order['version']}).status_code, 409)
        self.assertEqual(self.field.get('/werkbonnen/api/files/attachments/' + item['id']).data, PDF)

    def test_remove_and_scope_check(self):
        self.assertEqual(self.upload().status_code, 201)
        item = self.files()[0]
        response = self.office.delete(self.endpoint() + '/' + item['id'],
            headers=self.headers(), json={'version': self.order['version']})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.office.get(item['url']).status_code, 404)
        self.assertFalse((Path(self.temp.name) / 'attachments' / item['id']).exists())
        self.assertEqual(self.office.get('/werkbonnen/kantoor-api/files/attachments/../../.session-secret').status_code, 404)

    def test_non_browser_files_download_with_original_name(self):
        self.assertEqual(self.upload(b'example spreadsheet', 'Offerte.xlsx').status_code, 201)
        response = self.office.get(self.files()[0]['url'])
        self.assertEqual(response.mimetype, 'application/octet-stream')
        self.assertIn('attachment;', response.headers['Content-Disposition'])
        self.assertIn('Offerte.xlsx', response.headers['Content-Disposition'])

    def test_template_and_existing_fields_are_preserved(self):
        response = self.office.get('/werkbonnen/kantoor')
        self.assertIn(b'attachments.js?v=20261221', response.data)
        self.assertIn(b'id="office-form"', response.data)
        self.assertEqual(self.order['assignment'], 'Testopdracht')
        self.assertEqual(self.order['status'], 'open')


if __name__ == '__main__':
    unittest.main()
