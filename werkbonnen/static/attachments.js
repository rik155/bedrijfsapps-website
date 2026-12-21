'use strict';
// Reuse the current application's API, role, CSRF, version and save handling.
const renderWorkOrderWithoutAttachments = renderDetail;
renderDetail = function () {
  renderWorkOrderWithoutAttachments();
  const orderId = current.id;
  const panel = document.createElement('section');
  panel.className = 'panel werkbon-attachments';
  const heading = document.createElement('h2');
  heading.textContent = 'Bijlagen van kantoor';
  panel.appendChild(heading);
  const list = document.createElement('div');
  list.setAttribute('aria-live', 'polite');
  list.textContent = 'Bijlagen laden…';
  panel.appendChild(list);
  const editable = mode === 'kantoor' && role === 'kantoor' && current.status !== 'completed';
  if (editable) {
    const label = document.createElement('label');
    label.className = 'photo-picker';
    label.appendChild(document.createTextNode('Bestand toevoegen'));
    const input = document.createElement('input');
    input.type = 'file';
    input.className = 'sr-only';
    input.multiple = true;
    input.accept = '.pdf,.jpg,.jpeg,.png,.webp,.doc,.docx,.xls,.xlsx,.csv,.txt,.dwg,.dxf,.zip';
    label.appendChild(input);
    panel.appendChild(label);
    const help = document.createElement('p');
    help.className = 'tip';
    help.textContent = 'Maximaal 15 MB per bestand en 20 bijlagen per werkbon. Medewerkers kunnen deze bestanden openen.';
    panel.appendChild(help);
    input.addEventListener('change', () => {
      const files = Array.from(input.files || []);
      if (!files.length) return;
      task(async () => {
        if (files.some(file => !file.size || file.size > 15 * 1024 * 1024)) {
          input.value = '';
          throw new Error('Kies bestanden van maximaal 15 MB; lege bestanden zijn niet toegestaan.');
        }
        if (dirty) await saveWork();
        let uploaded = 0;
        try {
          for (const file of files) {
            notice('Bijlage ' + (uploaded + 1) + ' van ' + files.length + ' uploaden…');
            const data = new FormData();
            data.set('version', current.version);
            data.set('file', file, file.name);
            current = await api('/orders/' + orderId + '/attachments', {method: 'POST', body: data});
            uploaded++;
          }
        } catch (error) {
          throw new Error((uploaded ? uploaded + ' bijlage(n) opgeslagen. ' : '') + error.message);
        } finally {
          renderDetail();
        }
        notice(uploaded + ' bijlage(n) opgeslagen.');
      });
    });
  }
  const parent = document.querySelector('#detail .detail-grid > .stack') || document.getElementById('detail');
  parent.appendChild(panel);
  api('/orders/' + orderId + '/attachments').then(data => {
    if (!panel.isConnected || !current || current.id !== orderId) return;
    list.replaceChildren();
    if (!data.attachments.length) {
      list.textContent = 'Nog geen bijlagen toegevoegd.';
      return;
    }
    const items = document.createElement('ul');
    for (const file of data.attachments) {
      const item = document.createElement('li');
      const link = document.createElement('a');
      link.href = apiPrefix + '/files/attachments/' + encodeURIComponent(file.id);
      link.target = '_blank';
      link.rel = 'noopener noreferrer';
      link.textContent = file.name + ' — Openen';
      item.appendChild(link);
      const size = document.createElement('span');
      size.textContent = ' (' + (file.size < 1024 * 1024 ? Math.ceil(file.size / 1024) + ' KB' :
        (file.size / (1024 * 1024)).toFixed(1) + ' MB') + ') ';
      item.appendChild(size);
      if (editable) {
        const remove = document.createElement('button');
        remove.type = 'button';
        remove.className = 'text-button';
        remove.textContent = 'Verwijderen';
        remove.setAttribute('aria-label', file.name + ' verwijderen');
        remove.addEventListener('click', () => task(async () => {
          if (!confirm('Bijlage "' + file.name + '" verwijderen?')) return;
          if (dirty) await saveWork();
          current = await api('/orders/' + orderId + '/attachments/' + encodeURIComponent(file.id),
            {method: 'DELETE', body: {version: current.version}});
          renderDetail();
          notice('Bijlage verwijderd.');
        }, remove));
        item.appendChild(remove);
      }
      items.appendChild(item);
    }
    list.appendChild(items);
  }).catch(error => {
    if (panel.isConnected) list.textContent = 'Bijlagen konden niet worden geladen: ' + error.message;
  });
};
