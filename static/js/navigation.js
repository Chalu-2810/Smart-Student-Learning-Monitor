// Application shell behaviour (Phase 2): collapsible desktop sidebar, mobile drawer, page search (Ctrl/Cmd+K).
// Progressive enhancement: without JavaScript the sidebar is shown stacked above the page (see responsive.css).
// Builds DOM with createElement/textContent only; no eval, no network access. Search only lists the signed-in user's own navigation links.
(function () {
  'use strict';

  var root = document.documentElement;
  var sidebar = document.getElementById('appSidebar');
  if (!sidebar) { return; }

  var collapseBtn = document.getElementById('sidebarToggle');
  var drawerBtn = document.getElementById('drawerToggle');
  var backdrop = document.getElementById('sidebarBackdrop');
  var mobile = window.matchMedia('(max-width: 991.98px)');

  function store(value) { try { localStorage.setItem('sidebarCollapsed', value); } catch (e) { /* storage may be blocked */ } }

  /* ---------- Desktop: collapse / expand ---------- */
  function setCollapsed(on) {
    root.classList.toggle('sidebar-collapsed', on);
    if (collapseBtn) {
      collapseBtn.setAttribute('aria-expanded', String(!on));
      collapseBtn.setAttribute('aria-label', on ? 'Expand sidebar' : 'Collapse sidebar');
    }
  }
  setCollapsed(root.classList.contains('sidebar-collapsed'));
  if (collapseBtn) {
    collapseBtn.addEventListener('click', function () {
      var on = !root.classList.contains('sidebar-collapsed');
      setCollapsed(on);
      store(on ? '1' : '0');
    });
  }

  /* ---------- Mobile: off-canvas drawer ---------- */
  function drawerOpen() { return sidebar.classList.contains('is-open'); }

  function focusables() {
    return Array.prototype.slice.call(sidebar.querySelectorAll('a[href], button:not([disabled])'));
  }

  function openDrawer() {
    sidebar.classList.add('is-open');
    sidebar.inert = false;
    if (backdrop) { backdrop.hidden = false; }
    document.body.classList.add('drawer-open');
    if (drawerBtn) { drawerBtn.setAttribute('aria-expanded', 'true'); }
    var first = focusables()[0];
    if (first) { first.focus(); }
  }

  function closeDrawer(returnFocus) {
    sidebar.classList.remove('is-open');
    if (backdrop) { backdrop.hidden = true; }
    document.body.classList.remove('drawer-open');
    if (drawerBtn) { drawerBtn.setAttribute('aria-expanded', 'false'); }
    syncInert();
    if (returnFocus && drawerBtn) { drawerBtn.focus(); }
  }

  // A closed off-canvas drawer must not be reachable by keyboard or screen reader.
  function syncInert() {
    sidebar.inert = mobile.matches && !drawerOpen();
  }

  if (drawerBtn) {
    drawerBtn.addEventListener('click', function () { if (drawerOpen()) { closeDrawer(true); } else { openDrawer(); } });
  }
  if (backdrop) { backdrop.addEventListener('click', function () { closeDrawer(true); }); }
  sidebar.addEventListener('click', function (event) {
    if (event.target.closest && event.target.closest('a[href]') && mobile.matches) { closeDrawer(false); }
  });
  var onViewportChange = function () { if (!mobile.matches && drawerOpen()) { closeDrawer(false); } syncInert(); };
  if (mobile.addEventListener) { mobile.addEventListener('change', onViewportChange); } else { mobile.addListener(onViewportChange); }
  syncInert();

  /* ---------- Page search (navigation only) ---------- */
  var input = document.getElementById('pageSearch');
  var list = document.getElementById('pageSearchResults');
  var hint = document.getElementById('searchHint');
  var entries = Array.prototype.slice.call(sidebar.querySelectorAll('.sidebar-nav a[href]')).map(function (a) {
    var label = a.querySelector('.sidebar-label');
    return { label: (label ? label.textContent : a.textContent).trim(), href: a.getAttribute('href') };
  });
  var active = -1;
  var shown = [];

  if (hint && /Mac|iPhone|iPad/.test(navigator.platform || '')) { hint.textContent = '⌘ K'; }

  function renderResults(query) {
    var q = query.trim().toLowerCase();
    shown = entries.filter(function (e) { return q === '' || e.label.toLowerCase().indexOf(q) !== -1; });
    list.textContent = '';
    shown.forEach(function (entry, i) {
      var li = document.createElement('li');
      li.id = 'pageSearchOption' + i;
      li.setAttribute('role', 'option');
      li.className = 'search-option';
      li.textContent = entry.label;
      li.addEventListener('mousedown', function (event) { event.preventDefault(); go(i); });
      list.appendChild(li);
    });
    if (shown.length === 0) {
      var none = document.createElement('li');
      none.className = 'search-empty';
      none.setAttribute('role', 'presentation');
      none.textContent = 'No matching pages';
      list.appendChild(none);
    }
    setActive(shown.length ? 0 : -1);
    list.hidden = false;
    input.setAttribute('aria-expanded', 'true');
  }

  function setActive(i) {
    active = i;
    Array.prototype.forEach.call(list.querySelectorAll('.search-option'), function (el, idx) {
      el.setAttribute('aria-selected', idx === i ? 'true' : 'false');
    });
    if (i >= 0) { input.setAttribute('aria-activedescendant', 'pageSearchOption' + i); } else { input.removeAttribute('aria-activedescendant'); }
  }

  function closeSearch() {
    list.hidden = true;
    input.setAttribute('aria-expanded', 'false');
    input.removeAttribute('aria-activedescendant');
  }

  function go(i) {
    if (i >= 0 && shown[i]) { window.location.assign(shown[i].href); }  // hrefs come from the sidebar's own same-origin links
  }

  if (input && list) {
    input.addEventListener('focus', function () { renderResults(input.value); });
    input.addEventListener('input', function () { renderResults(input.value); });
    input.addEventListener('blur', closeSearch);
    // Esc: preventDefault stops the native type=search clear, which would fire 'input' and reopen the list.
    input.addEventListener('keydown', function (event) {
      if (event.key === 'ArrowDown') { event.preventDefault(); if (list.hidden) { renderResults(input.value); } else if (shown.length) { setActive((active + 1) % shown.length); } }
      else if (event.key === 'ArrowUp') { event.preventDefault(); if (shown.length) { setActive((active - 1 + shown.length) % shown.length); } }
      else if (event.key === 'Enter') { event.preventDefault(); go(active); }
      else if (event.key === 'Escape') { if (!list.hidden) { event.preventDefault(); event.stopPropagation(); closeSearch(); } else { input.blur(); } }
    });
  }

  /* ---------- Global keys ---------- */
  document.addEventListener('keydown', function (event) {
    if ((event.ctrlKey || event.metaKey) && (event.key === 'k' || event.key === 'K')) {
      if (input) { event.preventDefault(); input.focus(); input.select(); }
      return;
    }
    if (event.key === 'Escape' && drawerOpen()) { closeDrawer(true); return; }
    if (event.key === 'Tab' && drawerOpen()) {            // keep focus inside the open drawer
      var items = focusables();
      if (!items.length) { return; }
      var first = items[0], last = items[items.length - 1];
      if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
      else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
    }
  });
})();
