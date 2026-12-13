// DogeAI CEO console chat. Same-origin JSON + CSRF header; replies rendered as text, never HTML.
(function () {
  const form = document.getElementById('ai-form'); if (!form) return;
  const input = document.getElementById('ai-input'), send = document.getElementById('ai-send'), log = document.getElementById('ai-log');
  const csrf = document.querySelector('input[name="_csrf"]').value;
  const add = (role, text) => { const d = document.createElement('div'); d.className = 'ai-msg ' + role; d.textContent = text; log.appendChild(d); log.scrollTop = log.scrollHeight; return d; };
  log.scrollTop = log.scrollHeight;
  async function ask(text) {
    text = text.trim(); if (!text) return;
    add('user', text); input.value = ''; send.disabled = true;
    const wait = add('assistant pending', 'DogeAI is looking into it…');
    try {
      const r = await fetch('/admin/dogeai/api/chat', { method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf }, body: JSON.stringify({ message: text }) });
      const d = await r.json().catch(() => ({ ok: false, error: 'Unexpected answer from the server.' }));
      wait.remove();
      if (!d.ok) { add('assistant error', d.error || 'Something went wrong.'); return; }
      add('assistant', d.reply);
      if (d.tasks_proposed && d.tasks_proposed.length) add('note', `${d.tasks_proposed.length} task proposal${d.tasks_proposed.length > 1 ? 's' : ''} added below. Reload to review and approve.`);
      if (d.memory_saved && d.memory_saved.length) add('note', 'Saved to memory.');
    } catch { wait.remove(); add('assistant error', "Couldn't reach the store. Check your connection."); }
    finally { send.disabled = false; input.focus(); }
  }
  form.addEventListener('submit', (e) => { e.preventDefault(); ask(input.value); });
  input.addEventListener('keydown', (e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); ask(input.value); } });
  document.querySelectorAll('[data-q]').forEach((b) => b.addEventListener('click', () => ask(b.dataset.q)));
})();
