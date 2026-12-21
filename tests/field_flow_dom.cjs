'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const {JSDOM} = require('jsdom');

async function scenario(mode) {
  let order = {
    id: 1, number: 'WB-001', project: 'Ruit vervangen', name: 'Testklant',
    address: 'Teststraat 1', phone: '0612345678', email: 'klant@example.test',
    assignment: 'Vervang de ruit', planned_date: '2026-12-21', assignee: 'Medewerker',
    created_at: '2026-12-21T08:00:00Z', updated_at: '2026-12-21T08:00:00Z',
    status: 'in_progress', version: 1, work_done: 'Glas vervangen', materials: 'Glas',
    hours: '2', customer_notes: '', photos: [
      {id: 1, category: 'before', url: '/before.jpg'},
      {id: 2, category: 'after', url: '/after.jpg'}
    ]
  };
  const requests = [];
  const html = fs.readFileSync('werkbonnen/templates/werkbon.html', 'utf8')
    .replace(/data-mode="[^"]*"/, 'data-mode="' + mode + '"')
    .replace(/<script[^>]*src=[^>]*><\/script>/g, '');
  const dom = new JSDOM(html, {url: 'https://example.test/werkbonnen/' + mode,
    runScripts: 'outside-only', pretendToBeVisual: true});
  const w = dom.window;
  w.HTMLCanvasElement.prototype.getContext = () => ({
    fillRect() {}, beginPath() {}, moveTo() {}, stroke() {}, lineTo() {}
  });
  w.HTMLCanvasElement.prototype.toDataURL = () => 'data:image/png;base64,signature';
  w.HTMLDialogElement.prototype.showModal = function () { this.open = true; };
  w.HTMLDialogElement.prototype.close = function () { this.open = false; };
  w.scrollTo = () => {};
  w.confirm = () => true;
  w.setInterval = () => 0;
  w.fetch = async (url, options = {}) => {
    const path = String(url).replace(/^\/werkbonnen\/(?:kantoor-api|api)/, '');
    const method = options.method || 'GET';
    requests.push({path, method, body: options.body});
    let data;
    if (path === '/session') data = {csrf: 'test-csrf', role: mode};
    else if (path === '/orders') data = {orders: [order]};
    else if (path === '/orders/1/attachments') data = {attachments: [
      {id: 'attachment-id', name: 'Tekening.pdf', size: 1024}
    ]};
    else if (path === '/orders/1/email') data = {state: 'sent', message: 'Aangeboden aan de mailserver.'};
    else if (path === '/orders/1/complete') {
      const values = JSON.parse(options.body);
      assert.equal(values.consent, true);
      assert.equal(values.signed_by, 'Testklant');
      order = {...order, status: 'completed', signed_by: values.signed_by,
        signed_at: '2026-12-21T10:00:00Z', signature_url: '/signature.png', version: order.version + 1};
      data = order;
    } else if (path === '/orders/1/photos' && method === 'POST') {
      assert.equal(options.body.get('category'), 'before');
      order = {...order, version: order.version + 1, photos: [
        ...order.photos, {id: 3, category: 'before', url: '/new-before.jpg'}
      ]};
      data = order;
    } else if (path === '/orders/1') {
      if (method === 'PATCH') {
        const values = JSON.parse(options.body);
        order = {...order, ...values, version: order.version + 1};
      }
      data = order;
    } else throw new Error('Unexpected request: ' + method + ' ' + path);
    return {ok: true, status: 200, json: async () => JSON.parse(JSON.stringify(data))};
  };
  const scripts = ['app.js', 'attachments.js', 'mailing.js', 'field-flow.js']
    .map(name => fs.readFileSync('werkbonnen/static/' + name, 'utf8')).join('\n;\n');
  w.eval(scripts + '\nwindow.flowTest={openOrder, setSignature:()=>{signatureDrawn=true;}};');
  const flush = async () => { for (let i = 0; i < 12; i++) await new Promise(resolve => setImmediate(resolve)); };
  try {
    await flush();
    await w.flowTest.openOrder(1);
    await flush();
    const d = w.document;
    if (mode === 'kantoor') {
      assert.equal(d.querySelectorAll('[data-field-step]').length, 0);
      assert.ok(d.querySelector('.detail-grid > aside.stack'));
      assert.ok(d.querySelector('.werkbon-attachments input[type=file]'));
      assert.equal(d.getElementById('finish-order').textContent, 'Ondertekenen en afronden');
      return;
    }
    const expected = ['customer', 'before', 'execution', 'after', 'signature', 'send'];
    const checkOrder = () => assert.deepEqual(
      [...d.querySelectorAll('.field-workflow > [data-field-step]')].map(el => el.dataset.fieldStep), expected);
    checkOrder();
    assert.match(d.querySelector('[data-field-step=customer] .werkbon-attachments a').textContent, /Tekening.pdf/);
    assert.ok(d.querySelector('[data-field-step=before] input[data-upload=before]'));
    assert.ok(d.querySelector('[data-field-step=after] input[data-upload=after]'));
    assert.equal(d.querySelectorAll('[data-upload]').length, 4);
    assert.equal(d.querySelectorAll('#work-form').length, 1);
    assert.ok(d.querySelector('[data-field-step=signature] #sign'));
    assert.equal(d.getElementById('finish-order').textContent, 'Werkbon versturen');

    // Moving the form and photo controls must retain save-before-upload behavior.
    const textarea = d.querySelector('[name=work_done]');
    textarea.value = 'Nieuwe uitvoering';
    textarea.dispatchEvent(new w.Event('input', {bubbles: true}));
    const input = d.querySelector('[data-upload=before]');
    Object.defineProperty(input, 'files', {value: [new w.File(['photo'], 'voor.jpg', {type: 'image/jpeg'})]});
    input.dispatchEvent(new w.Event('change', {bubbles: true}));
    await flush();
    const uploadIndex = requests.findIndex(req => req.path === '/orders/1/photos');
    assert.ok(uploadIndex > 0);
    assert.equal(requests[uploadIndex - 1].method, 'PATCH');
    assert.equal(JSON.parse(requests[uploadIndex - 1].body).work_done, 'Nieuwe uitvoering');
    assert.equal(d.querySelectorAll('[data-field-step=before] .photo').length, 2);
    checkOrder();

    d.getElementById('sign').click();
    await flush();
    assert.equal(d.getElementById('sign-dialog').open, true);
    assert.equal(requests.filter(req => req.path.endsWith('/complete')).length, 0);
    // Client validation still prevents sending without the customer's signature.
    d.getElementById('finish-order').click();
    await flush();
    assert.equal(requests.filter(req => req.path.endsWith('/complete')).length, 0);
    w.flowTest.setSignature();
    d.getElementById('consent').checked = true;
    d.getElementById('finish-order').click();
    await flush();
    assert.equal(requests.filter(req => req.path.endsWith('/complete')).length, 1);
    assert.equal(d.getElementById('sign-dialog').open, false);
    checkOrder();
    assert.equal(d.querySelectorAll('#work-form, [data-upload], #sign').length, 0);
    assert.ok(d.querySelector('[data-field-step=signature] .signature-saved'));
    assert.match(d.querySelector('[data-field-step=send]').textContent, /Aangeboden aan de mailserver/);
    assert.equal(requests.filter(req => req.path.endsWith('/email') && req.method === 'POST').length, 0);
  } finally { w.close(); }
}

(async () => {
  await scenario('glaszetter');
  await scenario('kantoor');
  console.log('Employee sequence, attachments, save-before-upload, signature validation, completion, mail status and office regression passed.');
})().catch(error => { console.error(error); process.exitCode = 1; });
