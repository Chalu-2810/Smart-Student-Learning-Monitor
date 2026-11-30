// Student pages: quiz progress counter and the score-trend chart. Progressive enhancement: the quiz form and the
// data table work without this script. DOM is built with textContent/attributes only (no HTML strings, no eval); chart data comes from a data attribute (JSON.parse).
(function () {
  'use strict';

  /* ---------- Quiz progress ---------- */
  var form = document.getElementById('quizForm');
  if (form) {
    var total = parseInt(form.getAttribute('data-total'), 10) || 0;
    var out = document.getElementById('quizAnswered');
    var bar = document.getElementById('quizBar');
    var hint = document.getElementById('quizHint');
    var update = function () {
      var answered = 0;
      Array.prototype.forEach.call(form.querySelectorAll('fieldset.quiz-q'), function (fs) {
        var done = !!fs.querySelector('input[type="radio"]:checked');
        if (done) { answered += 1; fs.classList.remove('is-unanswered'); var m = fs.querySelector('.q-missing'); if (m) { m.hidden = true; } }
      });
      if (out) { out.textContent = String(answered); }
      if (bar) {
        bar.setAttribute('aria-valuenow', String(answered));
        var fill = bar.firstElementChild;
        if (fill) { fill.style.width = (total ? Math.round(answered * 100 / total) : 0) + '%'; }
      }
      if (hint) { hint.textContent = answered === total && total ? 'All answered. Ready to submit' : 'Select one option per question'; }
    };
    form.addEventListener('change', update);
    update();
    var firstMissing = form.querySelector('fieldset.is-unanswered');
    if (firstMissing) { firstMissing.scrollIntoView({ block: 'center' }); }
  }

  /* ---------- Score trend chart ---------- */
  var box = document.querySelector('[data-score-trend]');
  if (box) {
    var state = box.querySelector('[data-chart-state]');
    var fail = function () {
      if (!state) { return; }
      state.className = 'chart-state is-error';
      state.textContent = 'The chart could not be drawn. Your scores are listed in the table for this section.';
      state.hidden = false;
    };
    try {
      var canvas = box.querySelector('canvas');
      var points = JSON.parse(canvas.getAttribute('data-points') || '[]');
      if (!window.Chart || !points.length) { fail(); return; }
      var css = getComputedStyle(document.documentElement);
      var line = css.getPropertyValue('--chart-1').trim() || '#27c8f5';
      new window.Chart(canvas, {
        type: 'line',
        data: {
          labels: points.map(function (p) { return p.when; }),
          datasets: [{ label: 'Score (%)', data: points.map(function (p) { return p.percentage; }), borderColor: line, backgroundColor: line,
                       pointRadius: 4, pointHoverRadius: 6, tension: 0.3, fill: false }]
        },
        options: {
          maintainAspectRatio: false,
          scales: { y: { min: 0, max: 100, ticks: { callback: function (v) { return v + '%'; } } } },
          plugins: { legend: { display: false },
                     tooltip: { callbacks: { title: function (items) { var p = points[items[0].dataIndex]; return p.title; },
                                             label: function (item) { var p = points[item.dataIndex]; return p.when + ': ' + p.score + '/' + p.total + ' (' + p.percentage + '%)'; } } } }
        }
      });
      if (state) { state.hidden = true; }
    } catch (e) { fail(); }
  }
})();
