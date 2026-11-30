// Teacher charts. Progressive enhancement: every chart has an equivalent table in the page. The server has already
// applied the privacy rules, so the payload in data-chart only contains values that are allowed to be shown.
// DOM is touched with textContent/attributes only; JSON.parse is the only parsing; no eval, no HTML strings.
(function () {
  'use strict';
  var boxes = document.querySelectorAll('[data-teacher-chart]');
  Array.prototype.forEach.call(boxes, function (box) {
    var state = box.querySelector('[data-chart-state]');
    var canvas = box.querySelector('canvas');
    var fail = function () {
      if (!state) { return; }
      state.className = 'chart-state is-error';
      state.textContent = 'The chart could not be drawn. The same figures are in the table for this section.';
      state.hidden = false;
    };
    try {
      var spec = JSON.parse(canvas.getAttribute('data-chart') || '{}');
      if (!window.Chart || !spec.labels || !spec.labels.length) { fail(); return; }
      var kind = canvas.getAttribute('data-kind') === 'line' ? 'line' : 'bar';
      var css = getComputedStyle(document.documentElement);
      var color = css.getPropertyValue('--chart-1').trim() || '#27c8f5';
      var unit = spec.unit || '';
      // Long labels wrap onto several lines instead of being rotated or cut off (full text is in the table).
      var wrap = function (text, width) {
        var lines = [], line = '';
        String(text).split(' ').forEach(function (w) {
          if (line && (line + ' ' + w).length > width) { lines.push(line); line = w; } else { line = line ? line + ' ' + w : w; }
        });
        if (line) { lines.push(line); }
        return lines;
      };
      var narrow = box.clientWidth < 420;
      var labels = spec.labels.map(function (l) { return wrap(l, spec.horizontal ? (narrow ? 14 : 28) : (narrow ? 5 : 14)); });
      var horizontal = !!spec.horizontal;
      var valueAxis = { beginAtZero: true, ticks: { precision: 0, callback: function (v) { return unit === '%' ? v + '%' : v; } } };
      if (typeof spec.max === 'number') { valueAxis.max = spec.max; }
      var scales = horizontal ? { x: valueAxis, y: { ticks: { autoSkip: false } } } : { y: valueAxis, x: { ticks: { autoSkip: false, maxRotation: 0 } } };
      new window.Chart(canvas, {
        type: kind,
        data: {
          labels: labels,
          datasets: spec.datasets.map(function (d) {
            return { label: d.label, data: d.data, borderColor: color, backgroundColor: color, spanGaps: false,
                     tension: 0.3, pointRadius: kind === 'line' ? 4 : 0, borderRadius: kind === 'bar' ? 4 : 0, maxBarThickness: 44 };
          })
        },
        options: {
          indexAxis: horizontal ? 'y' : 'x',
          maintainAspectRatio: false,
          scales: scales,
          plugins: { legend: { display: false },
                     tooltip: { callbacks: { label: function (item) { return item.formattedValue + (unit === '%' ? '%' : unit); } } } }
        }
      });
      if (state) { state.hidden = true; }
    } catch (e) { fail(); }
  });
})();
