// Data Science Lab charts. Every chart has an equivalent table on the page. Specs are built on the server from the
// evaluation, so this file only draws them: textContent/attributes only, no HTML strings, no eval.
(function () {
  'use strict';
  var TOKENS = ['--chart-1', '--chart-2', '--chart-3', '--chart-4'];
  var POINTS = ['circle', 'rectRot', 'triangle', 'rect'];   // legend and points differ by shape, not only by colour
  var css = getComputedStyle(document.documentElement);
  var token = function (i) { return css.getPropertyValue(TOKENS[i % TOKENS.length]).trim() || '#27c8f5'; };
  var axisText = css.getPropertyValue('--chart-axis').trim() || '#a2b0c7';
  var gridColor = css.getPropertyValue('--chart-grid').trim() || 'rgba(162,176,199,.12)';

  function fail(box, msg) {
    var state = box.querySelector('[data-chart-state]');
    if (!state) { return; }
    state.className = 'chart-state is-error';
    state.textContent = msg || 'The chart could not be drawn. The same figures are in the table for this section.';
    state.hidden = false;
  }
  function wrap(text, width) {
    var lines = [], line = '';
    String(text).split(/[ _]/).forEach(function (w) {
      if (line && (line + ' ' + w).length > width) { lines.push(line); line = w; } else { line = line ? line + ' ' + w : w; }
    });
    if (line) { lines.push(line); }
    return lines;
  }
  function axis(title, min, max) {
    var a = { title: { display: !!title, text: title || '', color: axisText }, grid: { color: gridColor }, ticks: { color: axisText } };
    if (typeof min === 'number') { a.min = min; }
    if (typeof max === 'number') { a.max = max; }
    return a;
  }
  function datasets(spec, line) {
    return spec.datasets.map(function (d, i) {
      var c = token(i);
      var base = { label: d.label, data: d.data, borderColor: c, backgroundColor: c };
      if (line) {
        base.showLine = true; base.tension = 0; base.borderWidth = 2;
        base.borderDash = d.dashed ? [6, 4] : [];
        base.pointRadius = d.points === false ? 0 : 3; base.pointStyle = POINTS[i % POINTS.length];
      } else { base.borderRadius = 3; base.maxBarThickness = 40; base.pointStyle = POINTS[i % POINTS.length]; }
      return base;
    });
  }
  function draw(box, canvas, spec) {
    if (!window.Chart) { fail(box); return null; }
    var line = spec.kind === 'line';
    var horizontal = !!spec.horizontal;
    var narrow = box.clientWidth < 420;
    var cfg = {
      type: line ? 'scatter' : 'bar',
      data: line ? { datasets: datasets(spec, true) }
                 : { labels: (spec.labels || []).map(function (l) { return wrap(l, horizontal ? (narrow ? 14 : 26) : (narrow ? 6 : 12)); }), datasets: datasets(spec, false) },
      options: {
        maintainAspectRatio: false, indexAxis: horizontal ? 'y' : 'x',
        plugins: { legend: { display: spec.datasets.length > 1 || spec.legend === true, position: 'bottom',
                             labels: { color: axisText, usePointStyle: true, boxWidth: 8 } } },
        scales: line ? { x: axis(spec.xTitle, spec.xMin, spec.xMax), y: axis(spec.yTitle, spec.yMin, spec.yMax) }
                     : (horizontal ? { x: axis(spec.xTitle), y: { ticks: { color: axisText, autoSkip: false }, grid: { display: false } } }
                                   : { x: { ticks: { color: axisText, autoSkip: false, maxRotation: 0 }, grid: { display: false }, title: { display: !!spec.xTitle, text: spec.xTitle || '', color: axisText } },
                                       y: axis(spec.yTitle, 0) })
      }
    };
    var chart = new window.Chart(canvas, cfg);
    var state = box.querySelector('[data-chart-state]');
    if (state) { state.hidden = true; }
    return chart;
  }

  Array.prototype.forEach.call(document.querySelectorAll('[data-lab-chart]'), function (box) {
    var canvas = box.querySelector('canvas');
    try { draw(box, canvas, JSON.parse(canvas.getAttribute('data-spec'))); } catch (e) { fail(box); }
  });

  // Feature-distribution explorer: one chart, re-pointed at the selected feature's server-supplied histogram.
  var holder = document.querySelector('[data-distributions]');
  if (holder) {
    var select = holder.querySelector('[data-dist-select]');
    var box = holder.querySelector('[data-dist-chart]');
    try {
      var all = JSON.parse(holder.getAttribute('data-distributions'));
      var byName = {}; all.forEach(function (d) { byName[d.feature] = d; });
      var chart = null;
      var labelsFor = function (edges) { var out = []; for (var i = 0; i < edges.length - 1; i++) { out.push(edges[i] + ' to ' + edges[i + 1]); } return out; };
      var render = function () {
        var d = byName[select.value];
        if (!d) { return; }
        var spec = { kind: 'bar', xTitle: 'Value range of ' + d.feature, yTitle: 'Synthetic rows', legend: true,
                     labels: labelsFor(d.edges),
                     datasets: [{ label: 'Not at risk', data: d.not_at_risk }, { label: 'At risk', data: d.at_risk }] };
        if (chart) { chart.destroy(); chart = null; }
        chart = draw(box, box.querySelector('canvas'), spec);
        if (window.ChartA11y) { window.ChartA11y.enhance(box.querySelector('canvas')); }   // rebuild keyboard toggles for the new chart
        box.querySelector('canvas').setAttribute('aria-label', 'Histogram of ' + d.feature + ' for not-at-risk and at-risk synthetic rows. Class means for every feature are in the feature table above.');
      };
      select.addEventListener('change', render);
      render();
    } catch (e) { fail(box); }
  }
})();
