/* Keyboard and screen-reader access for Chart.js charts, using each chart's own (real) data.
   - Arrow keys / Home / End move a tooltip across data points; the value is announced in a polite live region.
   - Multi-series charts get real <button aria-pressed> toggles (the canvas legend is mouse-only).
   Re-entrant: window.ChartA11y.enhance(canvas) can be called again after a chart on that canvas is destroyed and
   re-created (the Data Science Lab feature selector does this). Listeners are attached once per canvas and always
   look the live chart up at event time; the toggle group is rebuilt, and hidden series are remembered by label. */
(function () {
  'use strict';
  if (typeof Chart === 'undefined') { return; }
  var KEYS = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 };

  function label(chart, index) {
    var l = (chart.data.labels || [])[index];
    return String(l != null ? l : index + 1).replace(/,/g, ' ');
  }
  function describe(chart, index) {
    var parts = [label(chart, index)];
    chart.data.datasets.forEach(function (ds, i) {
      var v = ds.data[index];
      if (!chart.isDatasetVisible(i) || v === null || v === undefined) { return; }
      parts.push((ds.label ? ds.label + ': ' : '') + (typeof v === 'object' ? (v.y !== undefined ? v.y : '') : v));
    });
    return parts.join(', ');
  }
  function show(chart, index, live) {
    var els = [];
    chart.data.datasets.forEach(function (ds, i) {
      if (chart.isDatasetVisible(i) && ds.data[index] !== undefined && ds.data[index] !== null) { els.push({ datasetIndex: i, index: index }); }
    });
    if (!els.length) { return; }
    chart.setActiveElements(els);
    if (chart.tooltip) { chart.tooltip.setActiveElements(els, { x: 0, y: 0 }); }
    chart.update('none');
    live.textContent = describe(chart, index);
  }
  function visibleCount(chart) {
    return chart.data.datasets.filter(function (_, j) { return chart.isDatasetVisible(j); }).length;
  }

  function buildToggles(canvas, chart) {
    var bar = canvas._a11yBar;
    if (bar) { while (bar.firstChild) { bar.removeChild(bar.firstChild); } }
    if (chart.data.datasets.length < 2) { if (bar) { bar.hidden = true; } return; }
    if (!bar) {
      bar = document.createElement('div');
      bar.className = 'series-toggles';
      bar.setAttribute('role', 'group');
      bar.setAttribute('aria-label', 'Show or hide data series');
      var box = canvas.parentNode;
      box.parentNode.insertBefore(bar, box.nextSibling);
      canvas._a11yBar = bar;
    }
    bar.hidden = false;
    var hidden = canvas._a11yHidden = canvas._a11yHidden || {};
    chart.data.datasets.forEach(function (ds, i) {          // restore what the user had hidden before a redraw
      var name = ds.label || ('Series ' + (i + 1));
      if (hidden[name] && visibleCount(chart) > 1) { chart.setDatasetVisibility(i, false); }
    });
    chart.update('none');
    chart.data.datasets.forEach(function (ds, i) {
      var name = ds.label || ('Series ' + (i + 1));
      var b = document.createElement('button');
      b.type = 'button';
      b.className = 'series-toggle';
      b.textContent = name;
      b.setAttribute('aria-pressed', chart.isDatasetVisible(i) ? 'true' : 'false');
      b.addEventListener('click', function () {
        var live = Chart.getChart(canvas);                 // always the current chart, never a destroyed one
        if (!live) { return; }
        var show = !live.isDatasetVisible(i);
        if (!show && visibleCount(live) === 1) { return; }  // an empty chart is not a useful state
        live.setDatasetVisibility(i, show);
        hidden[name] = !show;
        live.update();
        b.setAttribute('aria-pressed', show ? 'true' : 'false');
      });
      bar.appendChild(b);
    });
  }

  function enhance(canvas) {
    var chart = Chart.getChart(canvas);
    if (!chart) { return; }
    if (!canvas._a11yLive) {
      var live = document.createElement('div');
      live.className = 'chart-live';
      live.setAttribute('role', 'status');
      live.setAttribute('aria-live', 'polite');
      canvas.parentNode.appendChild(live);
      canvas._a11yLive = live;
      canvas.setAttribute('tabindex', '0');
      canvas._a11yIndex = -1;
      canvas.addEventListener('keydown', function (e) {
        var c = Chart.getChart(canvas);
        if (!c) { return; }
        var n = (c.data.labels || []).length || (c.data.datasets[0] && c.data.datasets[0].data.length) || 0;
        if (!n) { return; }
        var i = canvas._a11yIndex;
        if (KEYS[e.key]) { i = KEYS[e.key] > 0 ? Math.min(n - 1, i + 1) : Math.max(0, i < 0 ? 0 : i - 1); }
        else if (e.key === 'Home') { i = 0; }
        else if (e.key === 'End') { i = n - 1; }
        else { return; }
        e.preventDefault();
        canvas._a11yIndex = i;
        show(c, i, canvas._a11yLive);
      });
      canvas.addEventListener('blur', function () {
        var c = Chart.getChart(canvas);
        if (c) { c.setActiveElements([]); c.update('none'); }
      });
    }
    canvas._a11yIndex = -1;
    buildToggles(canvas, chart);
  }

  window.ChartA11y = { enhance: enhance };
  function run() { Array.prototype.forEach.call(document.querySelectorAll('canvas[role="img"]'), enhance); }
  if (document.readyState === 'complete') { run(); } else { window.addEventListener('load', run); }
})();
