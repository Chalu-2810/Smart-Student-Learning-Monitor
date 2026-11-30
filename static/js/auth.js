// Sign-in / sign-up enhancements: password visibility toggle, advisory strength meter, confirm-match hint.
// Progressive enhancement only: the forms work without this script and the server remains the only validator.
// Builds nothing from HTML strings; uses textContent, attributes and data-* only (CSP-safe, no eval).
(function () {
  'use strict';
  var MIN_LENGTH = 6;   // mirrors services.validation.MIN_PASSWORD_LENGTH (pinned by a test); the server enforces it

  /* ---------- Password visibility toggles ---------- */
  Array.prototype.forEach.call(document.querySelectorAll('[data-pw-toggle]'), function (btn) {
    var field = document.getElementById(btn.getAttribute('aria-controls'));
    var use = btn.querySelector('use');
    if (!field) { return; }
    var noun = btn.getAttribute('aria-label').replace(/^Show /, '');
    btn.addEventListener('click', function () {
      var show = field.type === 'password';
      field.type = show ? 'text' : 'password';
      btn.setAttribute('aria-pressed', show ? 'true' : 'false');
      btn.setAttribute('aria-label', (show ? 'Hide ' : 'Show ') + noun);
      if (use) { use.setAttribute('href', show ? '#i-eye-off' : '#i-eye'); }
      field.focus();
    });
  });

  /* ---------- Strength guidance (advisory) ---------- */
  var password = document.querySelector('[data-pw-strength]');
  var meter = document.getElementById('pwMeter');
  var meterLabel = document.getElementById('pwMeterLabel');
  var minOut = document.querySelector('[data-pw-min]');
  if (minOut) { minOut.textContent = String(MIN_LENGTH); }

  function strength(value) {
    if (value.length < MIN_LENGTH) { return { level: 0, label: 'Too short: at least ' + MIN_LENGTH + ' characters required' }; }
    var points = 0;
    if (value.length >= 10) { points += 1; }
    if (/[a-z]/.test(value) && /[A-Z]/.test(value)) { points += 1; }
    if (/\d/.test(value)) { points += 1; }
    if (/[^A-Za-z0-9]/.test(value)) { points += 1; }
    var names = ['Weak', 'Weak', 'Fair', 'Good', 'Strong'];
    return { level: Math.max(1, points), label: names[points] + ' (guidance only)' };
  }

  if (password && meter && meterLabel) {
    password.addEventListener('input', function () {
      if (!password.value) { meter.hidden = true; return; }
      var s = strength(password.value);
      meter.hidden = false;
      meter.setAttribute('data-level', String(s.level));
      meterLabel.textContent = s.label;
    });
  }

  /* ---------- Confirm-password match hint ---------- */
  var confirm = document.getElementById('signupConfirm');
  var matchOut = document.getElementById('pwMatch');
  if (password && confirm && matchOut) {
    var update = function () {
      if (!confirm.value) { matchOut.textContent = ''; matchOut.className = 'form-text'; return; }
      var same = confirm.value === password.value;
      matchOut.textContent = same ? 'Passwords match.' : 'Passwords do not match yet.';
      matchOut.className = 'form-text ' + (same ? 'text-match' : 'text-mismatch');
    };
    password.addEventListener('input', update);
    confirm.addEventListener('input', update);
  }
})();
