// Auto-dismiss alerts after a few seconds
document.addEventListener('DOMContentLoaded', function () {
  const alerts = document.querySelectorAll('.alert');
  alerts.forEach(function (alert) {
    setTimeout(function () {
      const bsAlert = bootstrap.Alert.getOrCreateInstance(alert);
      if (bsAlert) bsAlert.close();
    }, 6000);
  });

  // Highlight selected quiz option
  document.querySelectorAll('.quiz-option input').forEach(function (input) {
    input.addEventListener('change', function () {
      const group = document.getElementsByName(input.name);
      group.forEach(function (radio) {
        radio.closest('.quiz-option').classList.remove('selected');
      });
      input.closest('.quiz-option').classList.add('selected');
    });
  });
});

// Confirm destructive actions declared as <form data-confirm="..."> (inline onsubmit handlers are blocked by the CSP).
// Uses a native modal <dialog> (built with createElement/textContent only): the browser traps focus inside it, Escape
// cancels, focus returns to the button that opened it, and Cancel is focused first so Enter is never destructive.
// Browsers without <dialog> fall back to window.confirm.
document.addEventListener('submit', function (event) {
  const form = event.target;
  const message = form.getAttribute && form.getAttribute('data-confirm');
  if (!message || form.dataset.confirmed === '1') return;
  event.preventDefault();
  const opener = document.activeElement;
  if (typeof HTMLDialogElement === 'undefined' || !document.createElement('dialog').showModal) {
    if (window.confirm(message)) { form.dataset.confirmed = '1'; form.submit(); }
    return;
  }
  const dlg = document.createElement('dialog');
  dlg.className = 'confirm-dialog';
  dlg.setAttribute('aria-labelledby', 'confirm-title');
  const title = document.createElement('h2'); title.id = 'confirm-title'; title.className = 'confirm-title'; title.textContent = 'Please confirm';
  const text = document.createElement('p'); text.className = 'confirm-text'; text.textContent = message;
  const actions = document.createElement('div'); actions.className = 'confirm-actions';
  const cancel = document.createElement('button'); cancel.type = 'button'; cancel.className = 'btn btn-outline-secondary'; cancel.textContent = 'Cancel';
  const ok = document.createElement('button'); ok.type = 'button'; ok.className = 'btn btn-danger'; ok.textContent = 'Yes, continue';
  actions.append(cancel, ok); dlg.append(title, text, actions); document.body.appendChild(dlg);
  const close = function () { dlg.close(); dlg.remove(); if (opener && opener.focus) opener.focus(); };
  cancel.addEventListener('click', close);
  ok.addEventListener('click', function () { dlg.close(); dlg.remove(); form.dataset.confirmed = '1'; form.submit(); });
  dlg.addEventListener('cancel', function (e) { e.preventDefault(); close(); });                       // Escape
  dlg.addEventListener('click', function (e) { if (e.target === dlg) close(); });                      // backdrop click
  dlg.addEventListener('keydown', function (e) {                                                         // strict Tab trap
    if (e.key !== 'Tab') return;
    if (e.shiftKey && document.activeElement === cancel) { e.preventDefault(); ok.focus(); }
    else if (!e.shiftKey && document.activeElement === ok) { e.preventDefault(); cancel.focus(); }
  });
  dlg.showModal();
  cancel.focus();
});

// CSRF for fetch(): same-origin requests with an unsafe method automatically carry the token (X-CSRFToken).
// Plain HTML forms carry it as a hidden csrf_token field. The app currently has no fetch() calls; this keeps
// any future ones safe by default.
(function () {
  const meta = document.querySelector('meta[name="csrf-token"]');
  if (!meta || !window.fetch) return;
  const nativeFetch = window.fetch.bind(window);
  window.fetch = function (input, init) {
    init = init || {};
    const method = (init.method || (input && input.method) || 'GET').toUpperCase();
    const url = new URL(typeof input === 'string' ? input : input.url, window.location.href);
    if (!['GET', 'HEAD', 'OPTIONS'].includes(method) && url.origin === window.location.origin) {
      const headers = new Headers(init.headers || (input && input.headers) || {});
      if (!headers.has('X-CSRFToken')) headers.set('X-CSRFToken', meta.content);
      init.headers = headers;
    }
    return nativeFetch(input, init);
  };
})();

// Chart.js dark theme (design system, Phase 1). Chart.js draws on <canvas>, which CSS cannot style, so the global
// defaults are read from the CSS tokens in style.css. Runs only where Chart.js is loaded (it is loaded before this
// file); existing per-chart options still win. No inline script, no eval, no network.
(function () {
  if (!window.Chart) return;
  const css = getComputedStyle(document.documentElement);
  const token = function (name, fallback) { return css.getPropertyValue(name).trim() || fallback; };
  const D = Chart.defaults;
  D.color = token('--chart-axis', '#a2b0c7');
  D.borderColor = token('--chart-grid', 'rgba(162,176,199,0.12)');
  D.font.family = token('--font-sans', 'sans-serif');
  D.elements.arc.borderColor = token('--surface', '#111b2d');
  D.elements.arc.borderWidth = 2;
  D.plugins.legend.labels.usePointStyle = true;
  D.plugins.tooltip.backgroundColor = token('--surface-elevated', '#17243a');
  D.plugins.tooltip.titleColor = token('--text', '#f1f5fc');
  D.plugins.tooltip.bodyColor = token('--text-secondary', '#a2b0c7');
  D.plugins.tooltip.borderColor = token('--border-strong', 'rgba(162,176,199,0.3)');
  D.plugins.tooltip.borderWidth = 1;
  D.plugins.tooltip.padding = 10;
  D.plugins.tooltip.cornerRadius = 10;
  D.animation = window.matchMedia('(prefers-reduced-motion: reduce)').matches ? false : D.animation;
})();
