'use strict';
const renderWorkOrderWithoutMail = renderDetail;
let workOrderMailTimer;
renderDetail = function () {
  clearTimeout(workOrderMailTimer);
  renderWorkOrderWithoutMail();
  const orderId = current.id;
  const panel = document.createElement('section');
  panel.className = 'panel';
  const heading = document.createElement('h2');
  heading.textContent = 'Werkbon per e-mail';
  panel.appendChild(heading);
  const info = document.createElement('p');
  info.setAttribute('aria-live', 'polite');
  panel.appendChild(info);
  (document.querySelector('#detail .detail-grid > aside.stack') ||
    document.getElementById('detail')).appendChild(panel);
  if (current.status !== 'completed') {
    info.textContent = 'Na ondertekenen wordt de werkbon als PDF automatisch naar de klant en kantoor gemaild.';
    return;
  }
  async function updateMailStatus() {
    clearTimeout(workOrderMailTimer);
    try {
      const state = await api('/orders/' + orderId + '/email');
      if (!panel.isConnected || !current || current.id !== orderId) return;
      panel.querySelectorAll('button').forEach(button => button.remove());
      info.textContent = state.message + (state.error ? ' ' + state.error : '');
      if (state.sent_at) {
        const stamp = document.createElement('p');
        stamp.className = 'subtle';
        stamp.textContent = 'Verstuurd op ' + new Intl.DateTimeFormat('nl-NL',
          {dateStyle: 'short', timeStyle: 'short'}).format(new Date(state.sent_at));
        const old = panel.querySelector('.subtle');
        if (old) old.remove();
        panel.appendChild(stamp);
      }
      if (mode === 'kantoor' && role === 'kantoor' &&
          ['not_queued', 'failed', 'partial', 'waiting_configuration', 'unknown', 'cancelled'].includes(state.state)) {
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'secondary';
        button.textContent = state.state === 'not_queued' ? 'Werkbon e-mailen' : 'Opnieuw proberen';
        button.addEventListener('click', () => task(async () => {
          const uncertain = state.state === 'unknown';
          if (uncertain && !confirm('Het is onzeker of de eerdere mail is aangekomen. Controleer dit eerst. Toch opnieuw versturen? Dit kan een dubbele e-mail geven.')) return;
          await api('/orders/' + orderId + '/email', {method: 'POST',
            body: {version: current.version, confirm_possible_duplicate: uncertain}});
          await updateMailStatus();
          notice('Werkbon staat klaar voor verzending.');
        }, button));
        panel.appendChild(button);
      }
      if (['queued', 'sending', 'retry', 'waiting_configuration'].includes(state.state)) {
        workOrderMailTimer = setTimeout(updateMailStatus, 10000);
      }
    } catch (error) {
      if (panel.isConnected) info.textContent = 'Verzendstatus kon niet worden geladen: ' + error.message;
    }
  }
  updateMailStatus();
};
