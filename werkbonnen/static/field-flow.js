'use strict';
// Reorder existing controls so saving, uploads and signature handling keep their listeners.
(() => {
  const previousRender = renderDetail;
  function step(panel, number, title, key) {
    panel.dataset.fieldStep = key;
    const heading = panel.querySelector('h2');
    if (heading) {
      heading.textContent = '';
      const badge = document.createElement('span');
      badge.className = 'field-step-number';
      badge.setAttribute('aria-hidden', 'true');
      badge.textContent = number;
      heading.append(badge, document.createTextNode(title));
    }
  }
  renderDetail = function () {
    previousRender();
    if (mode === 'kantoor') return;
    const detail = document.getElementById('detail');
    const grid = detail.querySelector('.detail-grid');
    if (!grid) return;
    const panels = [...grid.querySelectorAll('section.panel')];
    const customer = panels.find(panel => panel.querySelector('.contact-grid'));
    const execution = panels.find(panel =>
      panel.querySelector('#work-form') || panel.querySelector('h2')?.textContent === 'Uitvoering op locatie');
    const photos = panels.find(panel => panel.querySelector('.photo-section'));
    const before = photos?.querySelectorAll('.photo-section')[0];
    const after = photos?.querySelectorAll('.photo-section')[1];
    const signature = panels.find(panel => panel.querySelector('#sign, .signature-saved'));
    const overview = panels.find(panel => panel.querySelector('.summary-list'));
    const attachments = grid.querySelector('.werkbon-attachments');
    const mail = panels.find(panel => panel.querySelector('h2')?.textContent === 'Werkbon per e-mail');
    // Keep an unfamiliar live version usable rather than moving only part of its form.
    if (!customer || !execution || !before || !after || !signature || !attachments || !mail) return;

    const beforePanel = document.createElement('section');
    const afterPanel = document.createElement('section');
    for (const [panel, photo] of [[beforePanel, before], [afterPanel, after]]) {
      panel.className = 'panel';
      panel.append(document.createElement('h2'), photo);
      photo.querySelector('h3')?.remove();
    }
    const attachmentHeading = attachments.querySelector('h2');
    if (attachmentHeading) {
      const heading = document.createElement('h3');
      heading.textContent = attachmentHeading.textContent;
      attachmentHeading.replaceWith(heading);
    }
    attachments.classList.add('field-attachments');
    customer.appendChild(attachments);
    step(customer, 1, 'Klant & opdracht', 'customer');
    step(beforePanel, 2, 'Foto vóór het werk', 'before');
    step(execution, 3, 'Uitvoering op locatie', 'execution');
    step(afterPanel, 4, 'Foto na het werk', 'after');
    step(signature, 5, current.status === 'completed' ? 'Handtekening klant' : 'Klant laten tekenen', 'signature');
    step(mail, 6, 'Versturen', 'send');
    if (current.status !== 'completed') {
      const message = mail.querySelector('p');
      if (message) message.textContent =
        'Laat de klant tekenen en bevestig met ‘Werkbon versturen’. De PDF wordt daarna naar de klant en kantoor gemaild.';
    }
    const flow = document.createElement('div');
    flow.className = 'field-workflow stack';
    flow.append(customer, beforePanel, execution, afterPanel, signature, mail);
    if (overview) {
      const extra = document.createElement('details');
      extra.className = 'field-order-info';
      const summary = document.createElement('summary');
      summary.textContent = 'Werkbonoverzicht';
      overview.querySelector('h2')?.remove();
      extra.append(summary, overview);
      flow.appendChild(extra);
    }
    grid.replaceChildren(flow);
    grid.classList.add('field-detail-grid');
    const finish = document.getElementById('finish-order');
    if (finish) finish.textContent = 'Werkbon versturen';
    const dialog = document.getElementById('sign-dialog');
    const explanation = dialog?.querySelector('p.subtle');
    if (explanation) explanation.textContent =
      'Na de handtekening klik je op ‘Werkbon versturen’. De bon wordt definitief opgeslagen en als PDF naar de klant en kantoor gemaild.';
  };
})();
