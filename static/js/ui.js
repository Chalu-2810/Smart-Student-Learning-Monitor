/* Phase 7: small, honest UI helpers. No fake progress: the busy state only reflects a real form submission. */
(function () {
  'use strict';
  // Filter panels start collapsed on narrow screens (and open on wide ones); the summary stays keyboard-operable.
  Array.prototype.forEach.call(document.querySelectorAll('[data-filter-panel]'), function (d) {
    if (window.matchMedia && window.matchMedia('(max-width: 767px)').matches && !d.querySelector('.filter-error') && !/[?&](topic_id|performance|from|to)=/.test(location.search)) {
      d.removeAttribute('open');
    }
  });
  // Scrollable tables become keyboard-focusable named regions (WCAG 2.1.1) and show a hint only while they overflow.
  var regions = document.querySelectorAll('.table-responsive');
  Array.prototype.forEach.call(regions, function (el, i) {
    var section = el.closest('section, .glass-card');
    var heading = section && section.querySelector('h2, h3');
    el.setAttribute('tabindex', '0');
    el.setAttribute('role', 'region');
    el.setAttribute('aria-label', (heading ? heading.textContent.trim().replace(/\s+/g, ' ') : 'Table ' + (i + 1)) + ' table, scrolls horizontally');
    var hint = document.createElement('p');
    hint.className = 'scroll-hint';
    hint.textContent = 'This table scrolls sideways. Focus it and use the arrow keys, or swipe.';
    el.parentNode.insertBefore(hint, el.nextSibling);
  });
  function checkScroll() { Array.prototype.forEach.call(regions, function (el) { el.classList.toggle('has-scroll', el.scrollWidth > el.clientWidth + 1); }); }
  checkScroll();
  window.addEventListener('resize', checkScroll);

  // Submit buttons with data-busy show a working state while the request is in flight, and recover on back/forward.
  Array.prototype.forEach.call(document.querySelectorAll('form'), function (form) {
    form.addEventListener('submit', function () {
      var btn = form.querySelector('button[data-busy]');
      if (!btn || btn.disabled) { return; }
      btn.dataset.label = btn.textContent;
      btn.textContent = btn.dataset.busy;
      btn.setAttribute('aria-busy', 'true');
      form.classList.add('is-busy');
    });
  });
  window.addEventListener('pageshow', function () {
    Array.prototype.forEach.call(document.querySelectorAll('button[data-label]'), function (b) {
      b.textContent = b.dataset.label; b.removeAttribute('aria-busy'); b.closest('form').classList.remove('is-busy');
    });
  });
  // CSV downloads: tell the user it started (and that it is their data only), via the existing alert styling.
  document.addEventListener('click', function (e) {
    var a = e.target.closest && e.target.closest('a[download]');
    if (!a) { return; }
    var live = document.getElementById('ui-live');
    if (live) { live.textContent = 'Preparing download…'; }
  });
})();
