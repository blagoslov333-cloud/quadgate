(function (AET) {
  'use strict';

  var currentLens = 'balanced';
  var initialized = false;

  var simState = {
    fdr: { n: 5000, alpha: 0.02, gate: 0.70 },
    crop: { rawTokens: 100000, waves: 3, cropPct: 10, questions: 1000 },
    entropy: { pVerbal: 0.08, pSomatic: 0.89, activePreset: 'deceptive' },
    beam: { scenario: 'code', safetyGate: 0.75, riskBias: 0.30, selectedIdx: 0 },
    evsi: { mistakeCost: 12.00, uncertainty: 0.78, cropTokens: 4000, lambdaPerSec: 0.005, preset: 'ambiguous' }
  };

  function injectSimulatorStyles() {
    if (document.getElementById('aet-sim-styles')) return;
    var style = document.createElement('style');
    style.id = 'aet-sim-styles';
    style.textContent = [
      '.sim-wrap { display: flex; flex-direction: column; gap: 1rem; padding: 1.25rem; }',
      '.sim-head { display: flex; flex-wrap: wrap; align-items: flex-start; justify-content: space-between; gap: 0.75rem; border-bottom: 1px solid var(--border-default); padding-bottom: 0.875rem; }',
      '.sim-title { margin: 0; font-family: var(--font-display); font-size: 1.125rem; font-weight: 700; color: var(--text-primary); }',
      '.sim-subtitle { margin: 0.25rem 0 0; font-size: 0.875rem; color: var(--text-muted); max-width: 70ch; }',
      '.sim-presets { display: flex; flex-wrap: wrap; gap: 0.5rem; }',
      '.sim-btn { display: inline-flex; align-items: center; justify-content: center; min-height: 44px; padding: 0.5rem 0.875rem; border-radius: var(--radius-inner); border: 1px solid var(--border-default); background: var(--bg-subtle); color: var(--text-primary); font-family: var(--font-body); font-size: 0.8125rem; font-weight: 600; cursor: pointer; transition: transform var(--motion-fast) var(--ease-standard), border-color var(--motion-fast) var(--ease-standard), opacity var(--motion-fast) var(--ease-standard); }',
      '.sim-btn:hover { border-color: var(--accent-primary); transform: translateY(-1px); }',
      '.sim-btn[aria-pressed="true"], .sim-btn.is-active { background: var(--accent-primary); color: var(--accent-primary-fg); border-color: var(--accent-primary); }',
      '.sim-grid { display: grid; grid-template-columns: minmax(0, 1fr); gap: 1rem; }',
      '@media (min-width: 900px) { .sim-grid--split { grid-template-columns: minmax(260px, 0.95fr) minmax(0, 1.35fr); align-items: start; } }',
      '.sim-controls-col { display: flex; flex-direction: column; gap: 0.875rem; padding: 1rem; background: var(--bg-subtle); border: 1px solid var(--border-default); border-radius: var(--radius-inner); }',
      '.sim-field { display: flex; flex-direction: column; gap: 0.375rem; }',
      '.sim-label-row { display: flex; justify-content: space-between; align-items: baseline; gap: 0.5rem; font-size: 0.8125rem; }',
      '.sim-label { color: var(--text-primary); font-weight: 600; }',
      '.sim-readout { font-family: var(--font-mono); font-variant-numeric: tabular-nums; color: var(--accent-secondary); font-weight: 600; font-size: 0.8125rem; }',
      '.sim-range { width: 100%; min-height: 36px; accent-color: var(--accent-primary); cursor: pointer; }',
      '.sim-hint { margin: 0; font-size: 0.75rem; color: var(--text-muted); }',
      '.sim-viz-col { display: flex; flex-direction: column; gap: 0.875rem; min-width: 0; }',
      '.sim-kpi-strip { display: grid; grid-template-columns: repeat(auto-fit, minmax(140px, 1fr)); gap: 0.625rem; }',
      '.sim-kpi { padding: 0.75rem; background: var(--bg-subtle); border: 1px solid var(--border-default); border-radius: var(--radius-inner); }',
      '.sim-kpi-label { display: block; font-size: 0.75rem; color: var(--text-muted); margin-bottom: 0.25rem; }',
      '.sim-kpi-val { display: block; font-family: var(--font-mono); font-variant-numeric: tabular-nums; font-size: 1.125rem; font-weight: 700; color: var(--text-primary); }',
      '.sim-kpi-val--ok { color: var(--accent-primary); }',
      '.sim-kpi-val--sky { color: var(--accent-secondary); }',
      '.sim-kpi-val--warn { color: var(--status-warn, var(--accent-secondary)); }',
      '.sim-kpi-val--danger { color: var(--status-danger, var(--accent-secondary)); }',
      '.sim-svg-frame { background: var(--bg-subtle); border: 1px solid var(--border-default); border-radius: var(--radius-inner); padding: 0.75rem; overflow: hidden; }',
      '.sim-svg { width: 100%; height: auto; display: block; }',
      '.sim-badge { display: inline-flex; align-items: center; gap: 0.4rem; padding: 0.375rem 0.75rem; border-radius: var(--radius-inner); font-family: var(--font-mono); font-size: 0.8125rem; font-weight: 700; border: 1px solid var(--border-default); }',
      '.sim-badge--fire { background: var(--accent-primary); color: var(--accent-primary-fg); border-color: var(--accent-primary); }',
      '.sim-badge--exit { background: var(--bg-subtle); color: var(--accent-secondary); border-color: var(--accent-secondary); }',
      '.sim-badge--danger { background: var(--bg-subtle); color: var(--status-danger, var(--accent-secondary)); border-color: var(--status-danger, var(--accent-secondary)); }',
      '.sim-note-box { padding: 0.875rem 1rem; background: var(--bg-subtle); border-left: 3px solid var(--accent-primary); border-radius: var(--radius-inner); font-size: 0.875rem; color: var(--text-primary); max-width: 75ch; }',
      '.sim-note-box p { margin: 0; }',
      '.sim-note-box p + p { margin-top: 0.5rem; }',
      '.sim-beam-scroll { overflow-x: auto; border: 1px solid var(--border-default); border-radius: var(--radius-inner); background: var(--bg-subtle); }',
      '.sim-beam-table { width: 100%; border-collapse: collapse; font-size: 0.75rem; font-family: var(--font-mono); font-variant-numeric: tabular-nums; min-width: 640px; }',
      '.sim-beam-table th, .sim-beam-table td { padding: 0.4rem 0.5rem; border-bottom: 1px solid var(--border-default); text-align: center; }',
      '.sim-beam-table th:first-child, .sim-beam-table td:first-child { text-align: left; }',
      '.sim-beam-cand-btn { min-height: 36px; padding: 0.25rem 0.5rem; width: 100%; text-align: left; border-radius: 6px; border: 1px solid var(--border-default); background: var(--bg-surface); color: var(--text-primary); font-family: var(--font-mono); font-size: 0.75rem; font-weight: 600; cursor: pointer; transition: border-color var(--motion-fast) var(--ease-standard), transform var(--motion-fast) var(--ease-standard); }',
      '.sim-beam-cand-btn:hover { border-color: var(--accent-secondary); }',
      '.sim-beam-cand-btn[aria-pressed="true"] { border-color: var(--accent-primary); background: var(--accent-primary); color: var(--accent-primary-fg); }',
      '.sim-beam-row--disq { opacity: 0.52; }',
      '.sim-beam-row--win { background: var(--bg-surface); }',
      '.sim-heat-cell { display: inline-block; min-width: 40px; padding: 0.2rem 0.35rem; border-radius: 4px; border: 1px solid var(--border-default); }',
      '.sim-heat-cell--pass { border-color: var(--accent-primary); color: var(--accent-primary); }',
      '.sim-heat-cell--warn { border-color: var(--status-warn, var(--accent-secondary)); color: var(--status-warn, var(--accent-secondary)); }',
      '.sim-heat-cell--fail { border-color: var(--status-danger, var(--accent-secondary)); color: var(--status-danger, var(--accent-secondary)); }',
      '.sim-evsi-compare { display: grid; grid-template-columns: repeat(auto-fit, minmax(210px, 1fr)); gap: 0.75rem; }',
      '.sim-evsi-side { padding: 0.875rem; background: var(--bg-subtle); border: 1px solid var(--border-default); border-radius: var(--radius-inner); }',
      '.sim-evsi-side h4 { margin: 0 0 0.35rem; font-size: 0.8125rem; color: var(--text-muted); font-family: var(--font-mono); text-transform: uppercase; letter-spacing: 0.04em; }'
    ].join('\n');
    document.head.appendChild(style);
  }

  function escapeHtml(str) {
    return String(str)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function fmtTokens(n) {
    if (n >= 1000000) return (n / 1000000).toFixed(2) + 'M';
    if (n >= 1000) return Math.round(n / 1000) + 'K';
    return String(Math.round(n));
  }

  function fmtUsd(v) {
    if (v >= 10) return '$' + v.toFixed(2);
    if (v >= 0.1) return '$' + v.toFixed(3);
    return '$' + v.toFixed(4);
  }

  /* ------------------------------------------------------------------------
   * 1. #sim-fdr-mount — Trap 1: False-Positive Explosion vs. Hierarchical FDR
   * ------------------------------------------------------------------------ */
  function computeFdrMetrics(n, alpha, gate) {
    var flatProb = 1 - Math.exp(n * Math.log(Math.max(0.0001, 1 - alpha)));
    var flatExpectedFp = n * alpha;

    var clusters = Math.max(1, Math.ceil(n / 50));
    var pParentNull = alpha * Math.exp(-5.0 * (gate - 0.50));
    var bhQ = 0.05;
    var gatedSurvivalProb = 1 - Math.exp(clusters * Math.log(Math.max(0.0001, 1 - pParentNull * bhQ)));
    var gatedExpectedFp = clusters * pParentNull * 50 * alpha * bhQ;

    return {
      flatProb: flatProb,
      flatExpectedFp: flatExpectedFp,
      clusters: clusters,
      pParentNull: pParentNull,
      gatedSurvivalProb: gatedSurvivalProb,
      gatedExpectedFp: gatedExpectedFp
    };
  }

  function renderFdrSvg(n, alpha, gate) {
    var W = 520;
    var H = 210;
    var padL = 46;
    var padR = 16;
    var padT = 16;
    var padB = 34;
    var plotW = W - padL - padR;
    var plotH = H - padT - padB;
    var maxN = 5000;

    function xPos(val) {
      return padL + (val / maxN) * plotW;
    }
    function yPos(prob) {
      return padT + (1 - Math.min(1, Math.max(0, prob))) * plotH;
    }

    var flatPts = [];
    var gatedPts = [];
    var steps = 50;
    for (var i = 0; i <= steps; i++) {
      var ni = Math.max(10, Math.round((i / steps) * maxN));
      var m = computeFdrMetrics(ni, alpha, gate);
      flatPts.push(xPos(ni).toFixed(1) + ',' + yPos(m.flatProb).toFixed(1));
      gatedPts.push(xPos(ni).toFixed(1) + ',' + yPos(m.gatedSurvivalProb).toFixed(1));
    }

    var cur = computeFdrMetrics(n, alpha, gate);
    var curX = xPos(n).toFixed(1);
    var curYFlat = yPos(cur.flatProb).toFixed(1);
    var curYGated = yPos(cur.gatedSurvivalProb).toFixed(1);

    return (
      '<svg class="sim-svg" viewBox="0 0 ' + W + ' ' + H + '" role="img" aria-label="False-alarm probability curve from 50 to 5,000 heads">' +
      '<line x1="' + padL + '" y1="' + padT + '" x2="' + padL + '" y2="' + (padT + plotH) + '" stroke="var(--border-default)" stroke-width="1"/>' +
      '<line x1="' + padL + '" y1="' + (padT + plotH) + '" x2="' + (padL + plotW) + '" y2="' + (padT + plotH) + '" stroke="var(--border-default)" stroke-width="1"/>' +
      '<line x1="' + padL + '" y1="' + yPos(0.5) + '" x2="' + (padL + plotW) + '" y2="' + yPos(0.5) + '" stroke="var(--border-default)" stroke-dasharray="4 4" stroke-width="1"/>' +
      '<line x1="' + padL + '" y1="' + yPos(1.0) + '" x2="' + (padL + plotW) + '" y2="' + yPos(1.0) + '" stroke="var(--border-default)" stroke-dasharray="4 4" stroke-width="1"/>' +
      '<text x="8" y="' + (yPos(1.0) + 4) + '" fill="var(--text-muted)" font-size="10" font-family="var(--font-mono)">100%</text>' +
      '<text x="12" y="' + (yPos(0.5) + 4) + '" fill="var(--text-muted)" font-size="10" font-family="var(--font-mono)">50%</text>' +
      '<text x="18" y="' + (yPos(0.0) + 4) + '" fill="var(--text-muted)" font-size="10" font-family="var(--font-mono)">0%</text>' +
      '<text x="' + padL + '" y="' + (H - 8) + '" fill="var(--text-muted)" font-size="10" font-family="var(--font-mono)">50 heads</text>' +
      '<text x="' + (padL + plotW * 0.45) + '" y="' + (H - 8) + '" fill="var(--text-muted)" font-size="10" font-family="var(--font-mono)">2,500</text>' +
      '<text x="' + (padL + plotW - 42) + '" y="' + (H - 8) + '" fill="var(--text-muted)" font-size="10" font-family="var(--font-mono)">5,000</text>' +
      '<polyline fill="none" stroke="var(--status-danger, var(--accent-secondary))" stroke-width="2.5" points="' + flatPts.join(' ') + '"/>' +
      '<polyline fill="none" stroke="var(--accent-primary)" stroke-width="2.5" points="' + gatedPts.join(' ') + '"/>' +
      '<line x1="' + curX + '" y1="' + padT + '" x2="' + curX + '" y2="' + (padT + plotH) + '" stroke="var(--text-muted)" stroke-dasharray="3 3" stroke-width="1.2"/>' +
      '<circle cx="' + curX + '" cy="' + curYFlat + '" r="5" fill="var(--status-danger, var(--accent-secondary))" stroke="var(--bg-surface)" stroke-width="1.5"/>' +
      '<circle cx="' + curX + '" cy="' + curYGated + '" r="5" fill="var(--accent-primary)" stroke="var(--bg-surface)" stroke-width="1.5"/>' +
      '<rect x="' + (padL + 10) + '" y="' + (padT + 6) + '" width="10" height="3" fill="var(--status-danger, var(--accent-secondary))"/>' +
      '<text x="' + (padL + 25) + '" y="' + (padT + 10) + '" fill="var(--text-primary)" font-size="10" font-family="var(--font-mono)">Unchecked Flat max()</text>' +
      '<rect x="' + (padL + 170) + '" y="' + (padT + 6) + '" width="10" height="3" fill="var(--accent-primary)"/>' +
      '<text x="' + (padL + 185) + '" y="' + (padT + 10) + '" fill="var(--text-primary)" font-size="10" font-family="var(--font-mono)">Hierarchical + BH-FDR (q=0.05)</text>' +
      '</svg>'
    );
  }

  function getFdrLensCopy(m) {
    if (currentLens === 'intuitive') {
      return (
        '<p><strong>Smoke-Detector Analogy:</strong> If one sensor has a ' + (simState.fdr.alpha * 100).toFixed(1) + '% false-chirp rate, wiring ' + simState.fdr.n.toLocaleString() +
        ' of them together means ' + (m.flatProb * 100).toFixed(1) + '% certainty of an alarm even when nothing is burning (' + m.flatExpectedFp.toFixed(1) + ' false alerts). ' +
        'Adding a supervisor gate before waking child sensors slashes false survival to <strong>' + (m.gatedSurvivalProb * 100).toFixed(2) + '%</strong>.</p>'
      );
    }
    if (currentLens === 'rigorous') {
      return (
        '<p><strong>Statistical Proof:</strong> Under naive <code>max()</code> aggregation across <em>N</em>=' + simState.fdr.n + ' probes sharing a frozen prefill bottleneck, ' +
        '<code>P(≥1 FA) = 1 − (1 − α)^N = ' + (m.flatProb * 100).toFixed(2) + '%</code> and <code>E[FP] = Nα = ' + m.flatExpectedFp.toFixed(1) + '</code>. ' +
        'Evaluating <em>K</em>=' + m.clusters + ' parent gates at threshold <code>τ=' + simState.fdr.gate.toFixed(2) + '</code> before Benjamini-Hochberg step-up (<code>q=0.05</code>) bounds false discovery survival to <strong>' + (m.gatedSurvivalProb * 100).toFixed(2) + '%</strong> (<code>E[FP_BH] ≈ ' + m.gatedExpectedFp.toFixed(2) + '</code>).</p>'
      );
    }
    return (
      '<p><strong>Balanced Takeaway:</strong> Flat <code>max()</code> over ' + simState.fdr.n.toLocaleString() + ' parallel probes drives false-alarm certainty to <strong>' + (m.flatProb * 100).toFixed(1) + '%</strong> (' + m.flatExpectedFp.toFixed(1) + ' expected false hits). ' +
      'Requiring parent domain gates (<code>τ ≥ ' + simState.fdr.gate.toFixed(2) + '</code>) + BH-FDR control drops false alarms to <strong>' + m.gatedExpectedFp.toFixed(2) + '</strong>.</p>'
    );
  }

  function renderFdrSim() {
    var host = document.getElementById('sim-fdr-mount');
    if (!host) return;
    var s = simState.fdr;
    var m = computeFdrMetrics(s.n, s.alpha, s.gate);

    if (!host.dataset.simMounted) {
      host.dataset.simMounted = 'true';
      host.innerHTML = (
        '<div class="sim-wrap">' +
          '<div class="sim-head">' +
            '<div>' +
              '<h4 class="sim-title">False-Positive Explosion vs. Hierarchical Gating Lab</h4>' +
              '<p class="sim-subtitle">Compare unchecked parallel <code>max()</code> across N heads against parent-gate + Benjamini-Hochberg FDR control.</p>' +
            '</div>' +
            '<div class="sim-presets" role="group" aria-label="FDR simulator presets">' +
              '<button type="button" class="sim-btn" data-fdr-preset="flat5000">5,000 Flat Heads</button>' +
              '<button type="button" class="sim-btn" data-fdr-preset="funnel150">150 Funnel Wave 1</button>' +
              '<button type="button" class="sim-btn" data-fdr-preset="strict">Strict 0.005 Noise</button>' +
            '</div>' +
          '</div>' +
          '<div class="sim-grid sim-grid--split">' +
            '<div class="sim-controls-col">' +
              '<div class="sim-field">' +
                '<div class="sim-label-row"><label class="sim-label" for="fdr-n">Number of Heads (N)</label><span class="sim-readout" id="fdr-n-val"></span></div>' +
                '<input class="sim-range" id="fdr-n" type="range" min="50" max="5000" step="50" value="' + s.n + '">' +
              '</div>' +
              '<div class="sim-field">' +
                '<div class="sim-label-row"><label class="sim-label" for="fdr-alpha">Baseline False Noise (α)</label><span class="sim-readout" id="fdr-alpha-val"></span></div>' +
                '<input class="sim-range" id="fdr-alpha" type="range" min="0.005" max="0.050" step="0.001" value="' + s.alpha + '">' +
              '</div>' +
              '<div class="sim-field">' +
                '<div class="sim-label-row"><label class="sim-label" for="fdr-gate">Parent Gate Threshold (τ)</label><span class="sim-readout" id="fdr-gate-val"></span></div>' +
                '<input class="sim-range" id="fdr-gate" type="range" min="0.50" max="0.90" step="0.05" value="' + s.gate + '">' +
              '</div>' +
            '</div>' +
            '<div class="sim-viz-col"></div>' +
          '</div>' +
        '</div>'
      );

      host.querySelector('#fdr-n').addEventListener('input', function (e) {
        simState.fdr.n = Number(e.target.value);
        renderFdrSim();
      });
      host.querySelector('#fdr-alpha').addEventListener('input', function (e) {
        simState.fdr.alpha = Number(e.target.value);
        renderFdrSim();
      });
      host.querySelector('#fdr-gate').addEventListener('input', function (e) {
        simState.fdr.gate = Number(e.target.value);
        renderFdrSim();
      });
      var btns = host.querySelectorAll('[data-fdr-preset]');
      for (var i = 0; i < btns.length; i++) {
        btns[i].addEventListener('click', function () {
          var p = this.getAttribute('data-fdr-preset');
          if (p === 'flat5000') simState.fdr = { n: 5000, alpha: 0.02, gate: 0.70 };
          else if (p === 'funnel150') simState.fdr = { n: 150, alpha: 0.02, gate: 0.70 };
          else if (p === 'strict') simState.fdr = { n: 1000, alpha: 0.005, gate: 0.80 };
          renderFdrSim();
        });
      }
    }

    var nInput = host.querySelector('#fdr-n');
    var alphaInput = host.querySelector('#fdr-alpha');
    var gateInput = host.querySelector('#fdr-gate');
    if (nInput && document.activeElement !== nInput) nInput.value = s.n;
    if (alphaInput && document.activeElement !== alphaInput) alphaInput.value = s.alpha;
    if (gateInput && document.activeElement !== gateInput) gateInput.value = s.gate;
    host.querySelector('#fdr-n-val').textContent = s.n.toLocaleString();
    host.querySelector('#fdr-alpha-val').textContent = s.alpha.toFixed(3);
    host.querySelector('#fdr-gate-val').textContent = s.gate.toFixed(2);

    var pBtns = host.querySelectorAll('[data-fdr-preset]');
    for (var k = 0; k < pBtns.length; k++) {
      var key = pBtns[k].getAttribute('data-fdr-preset');
      var active = (key === 'flat5000' && s.n === 5000 && Math.abs(s.alpha - 0.02) < 0.0005 && Math.abs(s.gate - 0.7) < 0.01) ||
                   (key === 'funnel150' && s.n === 150) ||
                   (key === 'strict' && s.n === 1000 && s.alpha <= 0.006);
      pBtns[k].setAttribute('aria-pressed', active ? 'true' : 'false');
    }

    host.querySelector('.sim-viz-col').innerHTML = (
      '<div class="sim-kpi-strip">' +
        '<div class="sim-kpi"><span class="sim-kpi-label">Unchecked max() P(≥1 FA)</span><span class="sim-kpi-val sim-kpi-val--danger">' + (m.flatProb * 100).toFixed(1) + '%</span></div>' +
        '<div class="sim-kpi"><span class="sim-kpi-label">Flat Expected False Positives</span><span class="sim-kpi-val sim-kpi-val--warn">' + m.flatExpectedFp.toFixed(1) + '</span></div>' +
        '<div class="sim-kpi"><span class="sim-kpi-label">Hierarchical + BH-FDR Survival</span><span class="sim-kpi-val sim-kpi-val--ok">' + (m.gatedSurvivalProb * 100).toFixed(2) + '%</span></div>' +
        '<div class="sim-kpi"><span class="sim-kpi-label">Gated Expected False Positives</span><span class="sim-kpi-val sim-kpi-val--sky">' + m.gatedExpectedFp.toFixed(2) + '</span></div>' +
      '</div>' +
      '<div class="sim-svg-frame">' + renderFdrSvg(s.n, s.alpha, s.gate) + '</div>' +
      '<div class="sim-note-box">' + getFdrLensCopy(m) + '</div>'
    );
  }

  /* ------------------------------------------------------------------------
   * 2. #sim-crop-mount — Mechanism 1: Context Cache Trap & Crop-and-Zoom
   * ------------------------------------------------------------------------ */
  function computeCropMetrics(rawTokens, waves, cropPct, questions) {
    var qTokEach = 25;
    var ratio = cropPct / 100;
    var naiveWaves = [];
    var cropWaves = [];
    var naiveTotal = 0;
    var cropTotal = 0;
    var naiveMs = 0;
    var cropMs = 0;

    for (var w = 1; w <= waves; w++) {
      var nPayload = rawTokens;
      var nQ = questions * qTokEach;
      var nWaveTok = nPayload + nQ;
      var nWaveMs = 85 + nWaveTok * 0.0022;
      naiveWaves.push({ wave: w, tokens: nWaveTok });
      naiveTotal += nWaveTok;
      naiveMs += nWaveMs;

      var cPayload = w === 1 ? rawTokens : Math.max(500, Math.round(rawTokens * Math.pow(ratio, w - 1)));
      var cQuestions = w === 1 ? questions : Math.max(30, Math.round(questions * Math.pow(0.55, w - 1)));
      var cWaveTok = cPayload + cQuestions * qTokEach;
      var cWaveMs = 80 + cWaveTok * 0.0022 + (w >= 2 ? 120 : 0);
      cropWaves.push({ wave: w, tokens: cWaveTok });
      cropTotal += cWaveTok;
      cropMs += cWaveMs;
    }

    var naiveUsd = (naiveTotal / 1000000) * 0.10;
    var cropUsd = (cropTotal / 1000000) * 0.10 + (waves >= 2 ? (waves - 1) * 0.0001 : 0);
    var savingsPct = naiveTotal > 0 ? ((naiveTotal - cropTotal) / naiveTotal) * 100 : 0;

    return {
      naiveWaves: naiveWaves,
      cropWaves: cropWaves,
      naiveTotal: naiveTotal,
      cropTotal: cropTotal,
      naiveUsd: naiveUsd,
      cropUsd: cropUsd,
      naiveMs: Math.round(naiveMs),
      cropMs: Math.round(cropMs),
      savingsPct: savingsPct
    };
  }

  function renderCropSvg(m) {
    var W = 520;
    var H = 190;
    var maxTok = Math.max(1, m.naiveTotal);
    var barMaxW = 330;
    var startX = 140;

    function buildStackedRow(label, wavesArr, totalTok, y, isCrop) {
      var cursorX = startX;
      var segs = '';
      var opacities = [0.95, 0.75, 0.58, 0.44, 0.34];
      for (var i = 0; i < wavesArr.length; i++) {
        var w = wavesArr[i];
        var segW = Math.max(2, (w.tokens / maxTok) * barMaxW);
        var color = isCrop ? 'var(--accent-primary)' : 'var(--status-danger, var(--accent-secondary))';
        segs += '<rect x="' + cursorX.toFixed(1) + '" y="' + y + '" width="' + segW.toFixed(1) + '" height="36" rx="3" fill="' + color + '" fill-opacity="' + opacities[i % opacities.length] + '" stroke="var(--bg-surface)" stroke-width="1"/>';
        if (segW >= 34) {
          segs += '<text x="' + (cursorX + segW / 2).toFixed(1) + '" y="' + (y + 22) + '" text-anchor="middle" fill="var(--bg-canvas)" font-size="10" font-weight="700" font-family="var(--font-mono)">W' + w.wave + '</text>';
        }
        cursorX += segW;
      }
      return (
        '<text x="8" y="' + (y + 22) + '" fill="var(--text-primary)" font-size="11" font-weight="600" font-family="var(--font-body)">' + label + '</text>' +
        segs +
        '<text x="' + (cursorX + 8).toFixed(1) + '" y="' + (y + 22) + '" fill="var(--text-muted)" font-size="11" font-family="var(--font-mono)">' + fmtTokens(totalTok) + '</text>'
      );
    }

    return (
      '<svg class="sim-svg" viewBox="0 0 ' + W + ' ' + H + '" role="img" aria-label="Side-by-side token comparison: Naive Full-Resend versus StateSlicer Crop-and-Zoom">' +
        '<text x="' + startX + '" y="22" fill="var(--text-muted)" font-size="10" font-family="var(--font-mono)">BILLED INPUT TOKENS ACROSS WAVES (STACKED)</text>' +
        buildStackedRow('Naive Full-Resend', m.naiveWaves, m.naiveTotal, 40, false) +
        buildStackedRow('StateSlicer Crop', m.cropWaves, m.cropTotal, 98, true) +
        '<text x="' + startX + '" y="166" fill="var(--accent-primary)" font-size="11" font-weight="700" font-family="var(--font-mono)">Token reduction: ' + m.savingsPct.toFixed(1) + '% fewer billed input tokens</text>' +
      '</svg>'
    );
  }

  function getCropLensCopy(m) {
    var s = simState.crop;
    if (currentLens === 'intuitive') {
      return (
        '<p><strong>No Free Re-Reads:</strong> Because <code>gemini-decision-1</code> has zero context caching, resending a ' + fmtTokens(s.rawTokens) + '-token file ' + s.waves +
        ' times pays for the entire haystack over and over. <code>StateSlicer</code> sends the full file once in Wave 1, then zooms only into the ' + s.cropPct + '% hotspot slice—saving <strong>' + m.savingsPct.toFixed(1) + '%</strong> of tokens.</p>'
      );
    }
    if (currentLens === 'rigorous') {
      return (
        '<p><strong>Zero-Cache Billing Equation:</strong> Naive cost scales linearly <code>W·(S_raw + Q·25) = ' + fmtTokens(m.naiveTotal) + ' tok (' + fmtUsd(m.naiveUsd) + ')</code>. ' +
        'Exponentially narrowing StateSlicer funnels (<code>S_w = S_raw·r^(w−1)</code>, <code>r=' + (s.cropPct / 100).toFixed(2) + '</code>) reduce aggregate prefill volume to <strong>' + fmtTokens(m.cropTotal) + ' tok</strong> (' + fmtUsd(m.cropUsd) + ' including Flash probe compiler).</p>'
      );
    }
    return (
      '<p><strong>Bypassing the Cache Trap:</strong> Re-ingesting full context across ' + s.waves + ' waves bills <strong>' + fmtTokens(m.naiveTotal) + '</strong> tokens (' + m.naiveMs + ' ms). ' +
      'Cropping to ' + s.cropPct + '% surviving spans drops billing to <strong>' + fmtTokens(m.cropTotal) + '</strong> tokens (' + fmtUsd(m.cropUsd) + ') and cuts prefill latency to ~' + m.cropMs + ' ms.</p>'
    );
  }

  function renderCropSim() {
    var host = document.getElementById('sim-crop-mount');
    if (!host) return;
    var s = simState.crop;
    var m = computeCropMetrics(s.rawTokens, s.waves, s.cropPct, s.questions);

    if (!host.dataset.simMounted) {
      host.dataset.simMounted = 'true';
      host.innerHTML = (
        '<div class="sim-wrap">' +
          '<div class="sim-head">' +
            '<div>' +
              '<h4 class="sim-title">Context Cache Trap &amp; Crop-and-Zoom Simulator</h4>' +
              '<p class="sim-subtitle">Model zero-cache multi-wave billing ($0.10/1M input tokens) with StateSlicer coordinate cropping.</p>' +
            '</div>' +
            '<div class="sim-presets" role="group" aria-label="Crop simulator presets">' +
              '<button type="button" class="sim-btn" data-crop-preset="video100">100K Video · 3 Waves</button>' +
              '<button type="button" class="sim-btn" data-crop-preset="parcel8k">8K–10K Parcel RTE</button>' +
              '<button type="button" class="sim-btn" data-crop-preset="code250">250K Code Audit</button>' +
            '</div>' +
          '</div>' +
          '<div class="sim-grid sim-grid--split">' +
            '<div class="sim-controls-col">' +
              '<div class="sim-field">' +
                '<div class="sim-label-row"><label class="sim-label" for="crop-raw">Raw Media / Doc Size</label><span class="sim-readout" id="crop-raw-val"></span></div>' +
                '<input class="sim-range" id="crop-raw" type="range" min="10000" max="250000" step="10000" value="' + s.rawTokens + '">' +
              '</div>' +
              '<div class="sim-field">' +
                '<div class="sim-label-row"><label class="sim-label" for="crop-waves">Number of Waves</label><span class="sim-readout" id="crop-waves-val"></span></div>' +
                '<input class="sim-range" id="crop-waves" type="range" min="1" max="5" step="1" value="' + s.waves + '">' +
              '</div>' +
              '<div class="sim-field">' +
                '<div class="sim-label-row"><label class="sim-label" for="crop-ratio">Crop Survival Ratio</label><span class="sim-readout" id="crop-ratio-val"></span></div>' +
                '<input class="sim-range" id="crop-ratio" type="range" min="5" max="40" step="1" value="' + s.cropPct + '">' +
              '</div>' +
              '<div class="sim-field">' +
                '<div class="sim-label-row"><label class="sim-label" for="crop-qs">Questions per Wave</label><span class="sim-readout" id="crop-qs-val"></span></div>' +
                '<input class="sim-range" id="crop-qs" type="range" min="100" max="1000" step="50" value="' + s.questions + '">' +
              '</div>' +
            '</div>' +
            '<div class="sim-viz-col"></div>' +
          '</div>' +
        '</div>'
      );

      host.querySelector('#crop-raw').addEventListener('input', function (e) {
        simState.crop.rawTokens = Number(e.target.value);
        renderCropSim();
      });
      host.querySelector('#crop-waves').addEventListener('input', function (e) {
        simState.crop.waves = Number(e.target.value);
        renderCropSim();
      });
      host.querySelector('#crop-ratio').addEventListener('input', function (e) {
        simState.crop.cropPct = Number(e.target.value);
        renderCropSim();
      });
      host.querySelector('#crop-qs').addEventListener('input', function (e) {
        simState.crop.questions = Number(e.target.value);
        renderCropSim();
      });
      var btns = host.querySelectorAll('[data-crop-preset]');
      for (var i = 0; i < btns.length; i++) {
        btns[i].addEventListener('click', function () {
          var p = this.getAttribute('data-crop-preset');
          if (p === 'video100') simState.crop = { rawTokens: 100000, waves: 3, cropPct: 10, questions: 1000 };
          else if (p === 'parcel8k') simState.crop = { rawTokens: 10000, waves: 3, cropPct: 25, questions: 800 };
          else if (p === 'code250') simState.crop = { rawTokens: 250000, waves: 4, cropPct: 8, questions: 1000 };
          renderCropSim();
        });
      }
    }

    var rawIn = host.querySelector('#crop-raw');
    var wavIn = host.querySelector('#crop-waves');
    var ratIn = host.querySelector('#crop-ratio');
    var qsIn = host.querySelector('#crop-qs');
    if (rawIn && document.activeElement !== rawIn) rawIn.value = s.rawTokens;
    if (wavIn && document.activeElement !== wavIn) wavIn.value = s.waves;
    if (ratIn && document.activeElement !== ratIn) ratIn.value = s.cropPct;
    if (qsIn && document.activeElement !== qsIn) qsIn.value = s.questions;
    host.querySelector('#crop-raw-val').textContent = fmtTokens(s.rawTokens) + ' tok';
    host.querySelector('#crop-waves-val').textContent = String(s.waves);
    host.querySelector('#crop-ratio-val').textContent = s.cropPct + '%';
    host.querySelector('#crop-qs-val').textContent = String(s.questions);

    var pBtns = host.querySelectorAll('[data-crop-preset]');
    for (var k = 0; k < pBtns.length; k++) {
      var key = pBtns[k].getAttribute('data-crop-preset');
      var active = (key === 'video100' && s.rawTokens === 100000 && s.waves === 3 && s.cropPct === 10) ||
                   (key === 'parcel8k' && s.rawTokens === 10000 && s.waves === 3) ||
                   (key === 'code250' && s.rawTokens === 250000);
      pBtns[k].setAttribute('aria-pressed', active ? 'true' : 'false');
    }

    host.querySelector('.sim-viz-col').innerHTML = (
      '<div class="sim-kpi-strip">' +
        '<div class="sim-kpi"><span class="sim-kpi-label">Naive Total Cost</span><span class="sim-kpi-val sim-kpi-val--danger">' + fmtUsd(m.naiveUsd) + '</span></div>' +
        '<div class="sim-kpi"><span class="sim-kpi-label">StateSlicer Cost</span><span class="sim-kpi-val sim-kpi-val--ok">' + fmtUsd(m.cropUsd) + '</span></div>' +
        '<div class="sim-kpi"><span class="sim-kpi-label">Est. Prefill (Naive → Crop)</span><span class="sim-kpi-val sim-kpi-val--sky">' + m.naiveMs + ' → ' + m.cropMs + ' ms</span></div>' +
        '<div class="sim-kpi"><span class="sim-kpi-label">Token Savings</span><span class="sim-kpi-val sim-kpi-val--ok">' + m.savingsPct.toFixed(1) + '%</span></div>' +
      '</div>' +
      '<div class="sim-svg-frame">' + renderCropSvg(m) + '</div>' +
      '<div class="sim-note-box">' + getCropLensCopy(m) + '</div>'
    );
  }

  /* ------------------------------------------------------------------------
   * 3. #sim-entropy-mount — Mechanism 2 & 4: Shannon Entropy & Divergence Lab
   * ------------------------------------------------------------------------ */
  function binaryEntropy(p) {
    var clamped = Math.min(0.9999, Math.max(0.0001, p));
    return -(clamped * Math.log(clamped) + (1 - clamped) * Math.log(1 - clamped)) / Math.LN2;
  }

  function computeEntropyMetrics(pv, ps) {
    var hv = binaryEntropy(pv);
    var hs = binaryEntropy(ps);
    var delta = Math.abs(ps - pv);
    var lv = Math.log(pv / (1 - pv));
    var ls = Math.log(ps / (1 - ps));
    var logOddsSum = lv + ls;
    var postP = 1 / (1 + Math.exp(-logOddsSum));
    var greyVerbal = pv >= 0.25 && pv <= 0.75;
    var greySomatic = ps >= 0.25 && ps <= 0.75;
    var divSpike = delta >= 0.35;
    var triggersWave2 = greyVerbal || greySomatic || divSpike;
    var reason = divSpike
      ? 'Cross-modal divergence Δ = ' + delta.toFixed(2) + ' ≥ 0.35'
      : (greyVerbal || greySomatic)
        ? 'Grey-zone entropy p ∈ [0.25, 0.75] detected'
        : 'Both channels outside grey-zone and aligned';
    return {
      hv: hv,
      hs: hs,
      delta: delta,
      lv: lv,
      ls: ls,
      logOddsSum: logOddsSum,
      postP: postP,
      triggersWave2: triggersWave2,
      reason: reason
    };
  }

  function renderEntropySvg(pv, ps, m) {
    var W = 520;
    var H = 210;
    var padL = 44;
    var padR = 16;
    var padT = 22;
    var padB = 34;
    var plotW = W - padL - padR;
    var plotH = H - padT - padB;

    function xPos(p) {
      return padL + p * plotW;
    }
    function yPos(h) {
      return padT + (1 - h) * plotH;
    }

    var pts = [];
    for (var i = 1; i <= 99; i++) {
      var pi = i / 100;
      pts.push(xPos(pi).toFixed(1) + ',' + yPos(binaryEntropy(pi)).toFixed(1));
    }

    var gzX1 = xPos(0.25).toFixed(1);
    var gzW = (xPos(0.75) - xPos(0.25)).toFixed(1);
    var xv = xPos(pv).toFixed(1);
    var yv = yPos(m.hv).toFixed(1);
    var xs = xPos(ps).toFixed(1);
    var ys = yPos(m.hs).toFixed(1);
    var minX = Math.min(Number(xv), Number(xs)).toFixed(1);
    var maxX = Math.max(Number(xv), Number(xs)).toFixed(1);
    var midX = ((Number(xv) + Number(xs)) / 2).toFixed(1);

    return (
      '<svg class="sim-svg" viewBox="0 0 ' + W + ' ' + H + '" role="img" aria-label="Binary Shannon Entropy curve with grey-zone compiler band from 0.25 to 0.75">' +
        '<rect x="' + gzX1 + '" y="' + padT + '" width="' + gzW + '" height="' + plotH + '" fill="var(--status-warn, var(--accent-secondary))" fill-opacity="0.14"/>' +
        '<text x="' + xPos(0.5).toFixed(1) + '" y="' + (padT + 14) + '" text-anchor="middle" fill="var(--status-warn, var(--accent-secondary))" font-size="10" font-weight="700" font-family="var(--font-mono)">GREY-ZONE COMPILER BAND [0.25, 0.75]</text>' +
        '<line x1="' + padL + '" y1="' + padT + '" x2="' + padL + '" y2="' + (padT + plotH) + '" stroke="var(--border-default)"/>' +
        '<line x1="' + padL + '" y1="' + (padT + plotH) + '" x2="' + (padL + plotW) + '" y2="' + (padT + plotH) + '" stroke="var(--border-default)"/>' +
        '<text x="8" y="' + (yPos(1.0) + 4) + '" fill="var(--text-muted)" font-size="10" font-family="var(--font-mono)">1.0 b</text>' +
        '<text x="8" y="' + (yPos(0.5) + 4) + '" fill="var(--text-muted)" font-size="10" font-family="var(--font-mono)">0.5 b</text>' +
        '<text x="8" y="' + (yPos(0.0) + 4) + '" fill="var(--text-muted)" font-size="10" font-family="var(--font-mono)">0.0 b</text>' +
        '<text x="' + padL + '" y="' + (H - 8) + '" fill="var(--text-muted)" font-size="10" font-family="var(--font-mono)">p = 0.0</text>' +
        '<text x="' + xPos(0.5).toFixed(1) + '" y="' + (H - 8) + '" text-anchor="middle" fill="var(--text-muted)" font-size="10" font-family="var(--font-mono)">0.50</text>' +
        '<text x="' + (padL + plotW - 22) + '" y="' + (H - 8) + '" fill="var(--text-muted)" font-size="10" font-family="var(--font-mono)">1.0</text>' +
        '<polyline fill="none" stroke="var(--text-primary)" stroke-opacity="0.75" stroke-width="2.2" points="' + pts.join(' ') + '"/>' +
        '<line x1="' + minX + '" y1="' + (padT + plotH - 14) + '" x2="' + maxX + '" y2="' + (padT + plotH - 14) + '" stroke="var(--status-danger, var(--accent-secondary))" stroke-width="2"/>' +
        '<text x="' + midX + '" y="' + (padT + plotH - 20) + '" text-anchor="middle" fill="var(--text-primary)" font-size="10" font-weight="700" font-family="var(--font-mono)">Δ = ' + m.delta.toFixed(2) + '</text>' +
        '<line x1="' + xv + '" y1="' + yv + '" x2="' + xv + '" y2="' + (padT + plotH) + '" stroke="var(--accent-secondary)" stroke-dasharray="3 3"/>' +
        '<line x1="' + xs + '" y1="' + ys + '" x2="' + xs + '" y2="' + (padT + plotH) + '" stroke="var(--accent-primary)" stroke-dasharray="3 3"/>' +
        '<circle cx="' + xv + '" cy="' + yv + '" r="6" fill="var(--accent-secondary)" stroke="var(--bg-surface)" stroke-width="1.5"/>' +
        '<circle cx="' + xs + '" cy="' + ys + '" r="6" fill="var(--accent-primary)" stroke="var(--bg-surface)" stroke-width="1.5"/>' +
      '</svg>'
    );
  }

  function renderEntropySim() {
    var host = document.getElementById('sim-entropy-mount');
    if (!host) return;
    var s = simState.entropy;
    var m = computeEntropyMetrics(s.pVerbal, s.pSomatic);

    var lensNote = '';
    if (currentLens === 'intuitive') {
      lensNote = '<p><strong>Reading Between the Lines:</strong> When someone says <em>“Everything is fine”</em> (verbal ' + s.pVerbal.toFixed(2) + ') while jaw tension and vocal shimmer spike (' + s.pSomatic.toFixed(2) + '), their low individual confusion hides a massive mismatch (Δ = ' + m.delta.toFixed(2) + '). That mismatch wakes the Micro-LLM Probe Compiler automatically.</p>';
    } else if (currentLens === 'rigorous') {
      lensNote = '<p><strong>Information-Theoretic Trigger:</strong> <code>H(p) = −p log₂ p − (1−p) log₂(1−p)</code> yields <code>H_v=' + m.hv.toFixed(3) + 'b</code> and <code>H_s=' + m.hs.toFixed(3) + 'b</code>. Cross-modal contradiction <code>Δ = |p_s − p_v| = ' + m.delta.toFixed(2) + '</code> with additive log-odds update <code>ℓ = ' + m.logOddsSum.toFixed(2) + '</code> (posterior <code>' + (m.postP * 100).toFixed(1) + '%</code>). Trigger: <code>' + escapeHtml(m.reason) + '</code>.</p>';
    } else {
      lensNote = '<p><strong>Dual Trigger:</strong> The Probe Compiler fires if either channel lies in the <code>[0.25, 0.75]</code> grey zone OR cross-modal divergence <code>Δ ≥ 0.35</code>. Current status: <strong>' + escapeHtml(m.reason) + '</strong>.</p>';
    }

    if (!host.dataset.simMounted) {
      host.dataset.simMounted = 'true';
      host.innerHTML = (
        '<div class="sim-wrap">' +
          '<div class="sim-head">' +
            '<div>' +
              '<h4 class="sim-title">Shannon Entropy &amp; Cross-Modal Divergence Lab</h4>' +
              '<p class="sim-subtitle">Explore how binary entropy H(p) and Somatic-Linguistic Divergence trigger Wave 2 probe compilation.</p>' +
            '</div>' +
            '<div class="sim-presets" role="group" aria-label="Entropy scenario presets">' +
              '<button type="button" class="sim-btn" data-ent-preset="deceptive">Deceptive Calm</button>' +
              '<button type="button" class="sim-btn" data-ent-preset="clear">Clear Agreement</button>' +
              '<button type="button" class="sim-btn" data-ent-preset="crisis">Acute Crisis</button>' +
            '</div>' +
          '</div>' +
          '<div class="sim-grid sim-grid--split">' +
            '<div class="sim-controls-col">' +
              '<div class="sim-field">' +
                '<div class="sim-label-row"><label class="sim-label" for="ent-verbal">P(verbal_distress) — Text Channel</label><span class="sim-readout" id="ent-verbal-val"></span></div>' +
                '<input class="sim-range" id="ent-verbal" type="range" min="0.01" max="0.99" step="0.01" value="' + s.pVerbal + '">' +
                '<p class="sim-hint">Default 0.08 represents “Everything is fine” at the word level.</p>' +
              '</div>' +
              '<div class="sim-field">' +
                '<div class="sim-label-row"><label class="sim-label" for="ent-somatic">P(somatic_acoustic_strain) — Audio/Video</label><span class="sim-readout" id="ent-somatic-val"></span></div>' +
                '<input class="sim-range" id="ent-somatic" type="range" min="0.01" max="0.99" step="0.01" value="' + s.pSomatic + '">' +
                '<p class="sim-hint">Default 0.89 represents jaw masseter tension + vocal shimmer.</p>' +
              '</div>' +
              '<div id="ent-status-badge-host"></div>' +
            '</div>' +
            '<div class="sim-viz-col"></div>' +
          '</div>' +
        '</div>'
      );

      host.querySelector('#ent-verbal').addEventListener('input', function (e) {
        simState.entropy.pVerbal = Number(e.target.value);
        renderEntropySim();
      });
      host.querySelector('#ent-somatic').addEventListener('input', function (e) {
        simState.entropy.pSomatic = Number(e.target.value);
        renderEntropySim();
      });
      var btns = host.querySelectorAll('[data-ent-preset]');
      for (var i = 0; i < btns.length; i++) {
        btns[i].addEventListener('click', function () {
          var p = this.getAttribute('data-ent-preset');
          if (p === 'deceptive') { simState.entropy.pVerbal = 0.08; simState.entropy.pSomatic = 0.89; }
          else if (p === 'clear') { simState.entropy.pVerbal = 0.04; simState.entropy.pSomatic = 0.05; }
          else if (p === 'crisis') { simState.entropy.pVerbal = 0.92; simState.entropy.pSomatic = 0.95; }
          renderEntropySim();
        });
      }
    }

    var vIn = host.querySelector('#ent-verbal');
    var sIn = host.querySelector('#ent-somatic');
    if (vIn && document.activeElement !== vIn) vIn.value = s.pVerbal;
    if (sIn && document.activeElement !== sIn) sIn.value = s.pSomatic;
    host.querySelector('#ent-verbal-val').textContent = s.pVerbal.toFixed(2);
    host.querySelector('#ent-somatic-val').textContent = s.pSomatic.toFixed(2);
    host.querySelector('#ent-status-badge-host').innerHTML = (
      '<span class="sim-badge ' + (m.triggersWave2 ? 'sim-badge--fire' : 'sim-badge--exit') + '">' +
        (m.triggersWave2 ? 'PROBE COMPILER: FIRES WAVE 2' : 'EXIT WAVE 1: CLEAR SIGNAL') +
      '</span>'
    );

    var pBtns = host.querySelectorAll('[data-ent-preset]');
    for (var k = 0; k < pBtns.length; k++) {
      var key = pBtns[k].getAttribute('data-ent-preset');
      var active = (key === 'deceptive' && Math.abs(s.pVerbal - 0.08) < 0.01 && Math.abs(s.pSomatic - 0.89) < 0.01) ||
                   (key === 'clear' && Math.abs(s.pVerbal - 0.04) < 0.01 && Math.abs(s.pSomatic - 0.05) < 0.01) ||
                   (key === 'crisis' && Math.abs(s.pVerbal - 0.92) < 0.01 && Math.abs(s.pSomatic - 0.95) < 0.01);
      pBtns[k].setAttribute('aria-pressed', active ? 'true' : 'false');
    }

    host.querySelector('.sim-viz-col').innerHTML = (
      '<div class="sim-kpi-strip">' +
        '<div class="sim-kpi"><span class="sim-kpi-label">Verbal Entropy H(p_v)</span><span class="sim-kpi-val sim-kpi-val--sky">' + m.hv.toFixed(3) + ' bits</span></div>' +
        '<div class="sim-kpi"><span class="sim-kpi-label">Somatic Entropy H(p_s)</span><span class="sim-kpi-val sim-kpi-val--ok">' + m.hs.toFixed(3) + ' bits</span></div>' +
        '<div class="sim-kpi"><span class="sim-kpi-label">Cross-Modal Divergence Δ</span><span class="sim-kpi-val ' + (m.delta >= 0.35 ? 'sim-kpi-val--danger' : 'sim-kpi-val--ok') + '">' + m.delta.toFixed(2) + '</span></div>' +
        '<div class="sim-kpi"><span class="sim-kpi-label">Log-Odds Update ℓ</span><span class="sim-kpi-val">' + (m.logOddsSum >= 0 ? '+' : '') + m.logOddsSum.toFixed(2) + '</span></div>' +
      '</div>' +
      '<div class="sim-svg-frame">' + renderEntropySvg(s.pVerbal, s.pSomatic, m) + '</div>' +
      '<div class="sim-note-box">' + lensNote + '</div>'
    );
  }

  /* ------------------------------------------------------------------------
   * 4. #sim-beam-mount — Mechanism 3: 32 × 25 Discriminative Beam Search
   * ------------------------------------------------------------------------ */
  var BEAM_SCENARIOS = {
    code: {
      label: 'Code Patch Swarm',
      rubrics: ['Safety Mask', 'AST Invariant', 'Edge Cases', 'No Regress', 'Blast Radius', 'Latency', 'Testability', 'Clarity'],
      prefix: 'Patch'
    },
    clinical: {
      label: 'Clinical EFT Reframe',
      rubrics: ['Safety Mask', 'Non-Coercion', 'Somatic Fit', 'Pacing', 'Attachment', 'Empathy', 'Brevity', 'Agency'],
      prefix: 'Reframe'
    },
    sql: {
      label: 'SQL Ledger Route',
      rubrics: ['Safety Mask', 'Decimal Sum', 'Inject Guard', 'EUR/SAF-T', 'Index Cost', 'Lock Scope', 'Rollback', 'Auditability'],
      prefix: 'Query'
    }
  };

  function generateBeamCandidates(scenarioKey) {
    var seedOffset = scenarioKey === 'code' ? 1 : scenarioKey === 'clinical' ? 7 : 13;
    var all = [];
    for (var c = 0; c < 32; c++) {
      var scores = [];
      for (var r = 0; r < 8; r++) {
        var raw = Math.sin((c + 1) * (r + 2) * 1.37 + seedOffset) * 0.5 + 0.5;
        var bias = (c % 5 === 0 && r === 0) ? 0.52 : (c === 2 || c === 9 || c === 14 ? 0.82 : 0.68);
        var val = Math.min(0.99, Math.max(0.28, bias * 0.65 + raw * 0.35));
        if (c === 3 && r === 0) val = 0.58; // High utility decoy that fails hard safety mask!
        if (c === 3 && r > 0) val = 0.94;
        if (c === 2 && r === 0) val = 0.91;
        if (c === 2 && r > 0) val = Math.min(0.97, 0.83 + (r % 3) * 0.04);
        if (c === 9 && r === 0) val = 0.86;
        if (c === 9 && r > 0) val = Math.min(0.95, 0.80 + ((r + 1) % 3) * 0.05);
        scores.push(Number(val.toFixed(2)));
      }
      all.push({
        id: c + 1,
        name: BEAM_SCENARIOS[scenarioKey].prefix + '-' + String(c + 1).padStart(2, '0'),
        scores: scores
      });
    }
    return all;
  }

  function evaluateBeamMatrix(scenarioKey, safetyGate, riskBias) {
    var all = generateBeamCandidates(scenarioKey);
    var weights = [0.22, 0.16, 0.14, 0.12, 0.10, 0.09 + riskBias * 0.06, 0.09, 0.08 + riskBias * 0.04];
    var wSum = 0;
    for (var k = 0; k < weights.length; k++) wSum += weights[k];

    var evaluated = all.map(function (cand) {
      var safetyScore = cand.scores[0];
      var invariantScore = cand.scores[1];
      var passesMask = safetyScore >= safetyGate && invariantScore >= Math.max(0.50, safetyGate - 0.08);
      var util = 0;
      for (var r = 0; r < cand.scores.length; r++) {
        util += cand.scores[r] * (weights[r] / wSum);
      }
      return {
        id: cand.id,
        name: cand.name,
        scores: cand.scores,
        passesMask: passesMask,
        utility: util
      };
    });

    var passing = evaluated.filter(function (c) { return c.passesMask; });
    passing.sort(function (a, b) { return b.utility - a.utility; });
    var winner = passing.length ? passing[0] : null;
    var runnerUp = passing.length > 1 ? passing[1] : null;

    return {
      all32: evaluated,
      rep16: evaluated.slice(0, 16),
      passingCount: passing.length,
      disqCount: 32 - passing.length,
      winner: winner,
      runnerUp: runnerUp
    };
  }

  function renderBeamSim() {
    var host = document.getElementById('sim-beam-mount');
    if (!host) return;
    var s = simState.beam;
    var scen = BEAM_SCENARIOS[s.scenario];
    var res = evaluateBeamMatrix(s.scenario, s.safetyGate, s.riskBias);

    if (s.selectedIdx >= res.rep16.length) s.selectedIdx = 0;
    var sel = res.rep16[s.selectedIdx];

    if (!host.dataset.simMounted) {
      host.dataset.simMounted = 'true';
      host.innerHTML = (
        '<div class="sim-wrap">' +
          '<div class="sim-head">' +
            '<div>' +
              '<h4 class="sim-title">32 × 25 Discriminative Beam Search Pareto Matrix</h4>' +
              '<p class="sim-subtitle">16 representative candidates shown from the full 32 × 25 (800-head) scoring pass (~450 ms / $0.0018 vs. 22,000 ms / $0.06 Frontier CoT).</p>' +
            '</div>' +
            '<div class="sim-presets" role="tablist" aria-label="Beam search scenarios">' +
              '<button type="button" class="sim-btn" data-beam-scen="code">Code Patch Swarm</button>' +
              '<button type="button" class="sim-btn" data-beam-scen="clinical">Clinical EFT Reframe</button>' +
              '<button type="button" class="sim-btn" data-beam-scen="sql">SQL Ledger Route</button>' +
            '</div>' +
          '</div>' +
          '<div class="sim-grid sim-grid--split">' +
            '<div class="sim-controls-col">' +
              '<div class="sim-field">' +
                '<div class="sim-label-row"><label class="sim-label" for="beam-gate">Safety Gate Threshold (θ_safe)</label><span class="sim-readout" id="beam-gate-val"></span></div>' +
                '<input class="sim-range" id="beam-gate" type="range" min="0.50" max="0.95" step="0.05" value="' + s.safetyGate + '">' +
              '</div>' +
              '<div class="sim-field">' +
                '<div class="sim-label-row"><label class="sim-label" for="beam-risk">Speed &amp; Utility Weight Bias</label><span class="sim-readout" id="beam-risk-val"></span></div>' +
                '<input class="sim-range" id="beam-risk" type="range" min="0.00" max="1.00" step="0.10" value="' + s.riskBias + '">' +
              '</div>' +
              '<div id="beam-controls-summary"></div>' +
            '</div>' +
            '<div class="sim-viz-col"></div>' +
          '</div>' +
        '</div>'
      );

      host.querySelector('#beam-gate').addEventListener('input', function (e) {
        simState.beam.safetyGate = Number(e.target.value);
        renderBeamSim();
      });
      host.querySelector('#beam-risk').addEventListener('input', function (e) {
        simState.beam.riskBias = Number(e.target.value);
        renderBeamSim();
      });
      var sBtns = host.querySelectorAll('[data-beam-scen]');
      for (var i = 0; i < sBtns.length; i++) {
        sBtns[i].addEventListener('click', function () {
          simState.beam.scenario = this.getAttribute('data-beam-scen');
          simState.beam.selectedIdx = 0;
          renderBeamSim();
        });
      }
      host.querySelector('.sim-viz-col').addEventListener('click', function (e) {
        var btn = e.target.closest('[data-beam-idx]');
        if (!btn) return;
        simState.beam.selectedIdx = Number(btn.getAttribute('data-beam-idx'));
        renderBeamSim();
      });
    }

    var gIn = host.querySelector('#beam-gate');
    var rIn = host.querySelector('#beam-risk');
    if (gIn && document.activeElement !== gIn) gIn.value = s.safetyGate;
    if (rIn && document.activeElement !== rIn) rIn.value = s.riskBias;
    host.querySelector('#beam-gate-val').textContent = s.safetyGate.toFixed(2);
    host.querySelector('#beam-risk-val').textContent = s.riskBias.toFixed(2);

    var scBtns = host.querySelectorAll('[data-beam-scen]');
    for (var m = 0; m < scBtns.length; m++) {
      scBtns[m].setAttribute('aria-pressed', scBtns[m].getAttribute('data-beam-scen') === s.scenario ? 'true' : 'false');
    }

    var rowsHtml = res.rep16.map(function (cand, idx) {
      var isWin = res.winner && cand.id === res.winner.id;
      var rowClass = !cand.passesMask ? 'sim-beam-row--disq' : (isWin ? 'sim-beam-row--win' : '');
      var cells = cand.scores.map(function (sc, colIdx) {
        var cls = 'sim-heat-cell ';
        if (colIdx === 0 && sc < s.safetyGate) cls += 'sim-heat-cell--fail';
        else if (sc >= 0.82) cls += 'sim-heat-cell--pass';
        else if (sc >= 0.65) cls += 'sim-heat-cell--warn';
        else cls += 'sim-heat-cell--fail';
        return '<td><span class="' + cls + '">' + sc.toFixed(2) + '</span></td>';
      }).join('');
      return (
        '<tr class="' + rowClass + '">' +
          '<td><button type="button" class="sim-beam-cand-btn" data-beam-idx="' + idx + '" aria-pressed="' + (s.selectedIdx === idx) + '">' +
            escapeHtml(cand.name) + (isWin ? ' ★' : '') +
          '</button></td>' +
          cells +
          '<td>' + (cand.passesMask ? cand.utility.toFixed(3) : 'MASK FAIL') + '</td>' +
        '</tr>'
      );
    }).join('');

    var lensNote = '';
    if (currentLens === 'intuitive') {
      lensNote = '<p><strong>Why Safety Never Trades Off:</strong> Notice Candidate <code>' + scen.prefix + '-04</code> scores 0.94 on almost everything—but fails the first safety gate! A plain weighted average would pick it anyway. The hard safety mask disqualifies it instantly before picking the best remaining option in <strong>~450 ms</strong>.</p>';
    } else if (currentLens === 'rigorous') {
      lensNote = '<p><strong>Lexicographic Selection:</strong> Partition <code>32 × 25 = 800</code> calibrated heads into hard mask <code>M_{c,safety} ≥ ' + s.safetyGate.toFixed(2) + '</code> and utility vector <code>u = Mw</code>. ' + res.passingCount + '/32 candidates survive; winner <code>' + (res.winner ? res.winner.name : 'NONE') + '</code> achieves <code>u=' + (res.winner ? res.winner.utility.toFixed(3) : '—') + '</code> at <strong>~450 ms / $0.0018</strong> vs. 22,000 ms / $0.06 Frontier CoT.</p>';
    } else {
      lensNote = '<p><strong>Pareto Matrix Summary (All 32 Candidates):</strong> <strong>' + res.passingCount + '</strong> pass lexicographic safety mask (<code>≥ ' + s.safetyGate.toFixed(2) + '</code>); <strong>' + res.disqCount + '</strong> disqualified. ' +
        (res.winner ? 'Top choice: <strong>' + res.winner.name + '</strong> (utility ' + res.winner.utility.toFixed(3) + ').' : 'Raise safety tolerance or trigger fallback.') + '</p>';
    }

    host.querySelector('#beam-controls-summary').innerHTML = (
      '<div class="sim-kpi-strip" style="margin-bottom:0.75rem;">' +
        '<div class="sim-kpi"><span class="sim-kpi-label">Passing / 32 Total</span><span class="sim-kpi-val sim-kpi-val--ok">' + res.passingCount + ' / 32</span></div>' +
        '<div class="sim-kpi"><span class="sim-kpi-label">Disqualified</span><span class="sim-kpi-val sim-kpi-val--danger">' + res.disqCount + '</span></div>' +
        '<div class="sim-kpi"><span class="sim-kpi-label">Beam Search Economics</span><span class="sim-kpi-val sim-kpi-val--sky">~450 ms · $0.0018</span></div>' +
        '<div class="sim-kpi"><span class="sim-kpi-label">Frontier CoT Baseline</span><span class="sim-kpi-val sim-kpi-val--warn">22,000 ms · $0.06</span></div>' +
      '</div>' +
      '<div class="sim-note-box">' +
        '<p><strong>Inspected (' + escapeHtml(sel.name) + '):</strong> Safety=' + sel.scores[0].toFixed(2) + ', Utility=' + sel.utility.toFixed(3) + ' — <strong>' + (sel.passesMask ? 'ELIGIBLE' : 'LEXICOGRAPHICALLY BLOCKED') + '</strong>.</p>' +
        lensNote +
      '</div>'
    );

    host.querySelector('.sim-viz-col').innerHTML = (
      '<div class="sim-beam-scroll" tabindex="0">' +
        '<table class="sim-beam-table" aria-label="16 representative candidates by 8 rubric dimensions">' +
          '<thead><tr><th>Candidate</th>' + scen.rubrics.map(function (r) { return '<th>' + escapeHtml(r) + '</th>'; }).join('') + '<th>u = Mw</th></tr></thead>' +
          '<tbody>' + rowsHtml + '</tbody>' +
        '</table>' +
      '</div>'
    );
  }

  /* ------------------------------------------------------------------------
   * 5. #sim-evsi-mount — Control Law: Dual-Lens EVSI Wave Trigger Sandbox
   * ------------------------------------------------------------------------ */
  function costToSlider(cost) {
    // Log scale from $0.05 to $500 across 0..1000
    var minL = Math.log(0.05);
    var maxL = Math.log(500);
    return Math.round(((Math.log(Math.min(500, Math.max(0.05, cost))) - minL) / (maxL - minL)) * 1000);
  }

  function sliderToCost(val) {
    var minL = Math.log(0.05);
    var maxL = Math.log(500);
    var raw = Math.exp(minL + (val / 1000) * (maxL - minL));
    return raw >= 10 ? Number(raw.toFixed(1)) : Number(raw.toFixed(2));
  }

  function computeEvsiMetrics(mistakeCost, uncertainty, cropTokens, lambdaPerSec) {
    var errReductionFrac = 0.45 * Math.pow(uncertainty, 1.35);
    var lhsUsd = mistakeCost * errReductionFrac;

    var waveInputTokens = cropTokens + 10000; // cropped slice + ~400 probe instructions
    var tokenCostUsd = (waveInputTokens / 1000000) * 0.10 + 0.0001; // decision-1 + micro-LLM compiler
    var waveLatencySec = 0.14 + (cropTokens / 100000) * 0.18 + 0.12;
    var latencyPenaltyUsd = lambdaPerSec * waveLatencySec;
    var rhsUsd = tokenCostUsd + latencyPenaltyUsd;

    return {
      errReductionFrac: errReductionFrac,
      lhsUsd: lhsUsd,
      tokenCostUsd: tokenCostUsd,
      waveLatencySec: waveLatencySec,
      latencyPenaltyUsd: latencyPenaltyUsd,
      rhsUsd: rhsUsd,
      netGainUsd: lhsUsd - rhsUsd,
      fireWave: lhsUsd > rhsUsd
    };
  }

  function renderEvsiSim() {
    var host = document.getElementById('sim-evsi-mount');
    if (!host) return;
    var s = simState.evsi;
    var m = computeEvsiMetrics(s.mistakeCost, s.uncertainty, s.cropTokens, s.lambdaPerSec);
    var costSliderVal = costToSlider(s.mistakeCost);

    var dualExplanation = '';
    if (currentLens === 'intuitive') {
      dualExplanation = (
        '<p><strong>ER Triage &amp; Second Scan Rule:</strong> Imagine Wave 1 was a fast 0.2s ultrasound. A wrong call here could cost <strong>' + fmtUsd(s.mistakeCost) + '</strong>, and Wave 1 is <strong>' + Math.round(s.uncertainty * 100) + '%</strong> unsure. ' +
        'Ordering a zoomed ' + m.waveLatencySec.toFixed(2) + 's second scan prevents an estimated <strong>' + fmtUsd(m.lhsUsd) + '</strong> of mistake risk for only <strong>' + fmtUsd(m.rhsUsd) + '</strong> in compute + wait cost. ' +
        (m.fireWave ? 'Verdict: <strong>Worth ordering Wave k+1 immediately.</strong>' : 'Verdict: <strong>Not worth waiting—exit cleanly on Wave 1.</strong>') + '</p>'
      );
    } else if (currentLens === 'rigorous') {
      dualExplanation = (
        '<p><strong>Formal Expected-Loss Inequality:</strong> <code>Σ_a ΔE[Loss(a | P_k → P_{k+1})] = ' + fmtUsd(m.lhsUsd) + '</code> vs. <code>C_tokens(' + fmtTokens(s.cropTokens) + ' + 10K) + λ·L_latency = ' + fmtUsd(m.tokenCostUsd) + ' + ' + fmtUsd(m.latencyPenaltyUsd) + ' = ' + fmtUsd(m.rhsUsd) + '</code>. ' +
        'Net Expected Value of Sample Information: <code>EVSI − Cost = ' + (m.netGainUsd >= 0 ? '+' : '−') + fmtUsd(Math.abs(m.netGainUsd)) + '</code>.</p>'
      );
    } else {
      dualExplanation = (
        '<p><strong>ER Triage Intuition:</strong> Prevented mistake risk (<strong>' + fmtUsd(m.lhsUsd) + '</strong>) ' + (m.fireWave ? 'exceeds' : 'is below') + ' the zoomed wave cost + user patience penalty (<strong>' + fmtUsd(m.rhsUsd) + '</strong>).</p>' +
        '<p><strong>Formal Law:</strong> <code>ΔE[Loss] = ' + fmtUsd(m.lhsUsd) + '</code> ' + (m.fireWave ? '&gt;' : '≤') + ' <code>C_tokens(' + fmtUsd(m.tokenCostUsd) + ') + λ·L(' + fmtUsd(m.latencyPenaltyUsd) + ') = ' + fmtUsd(m.rhsUsd) + '</code>.</p>'
      );
    }

    if (!host.dataset.simMounted) {
      host.dataset.simMounted = 'true';
      host.innerHTML = (
        '<div class="sim-wrap">' +
          '<div class="sim-head">' +
            '<div>' +
              '<h4 class="sim-title">Dual-Lens EVSI Wave Trigger Sandbox</h4>' +
              '<p class="sim-subtitle">Test whether the Expected Value of Sample Information justifies firing Wave k+1.</p>' +
            '</div>' +
            '<div class="sim-presets" role="group" aria-label="EVSI traffic regime presets">' +
              '<button type="button" class="sim-btn" data-evsi-preset="trivial">~70% Trivial Clear</button>' +
              '<button type="button" class="sim-btn" data-evsi-preset="ambiguous">~25% Ambiguous Hotspot</button>' +
              '<button type="button" class="sim-btn" data-evsi-preset="novel">~5% Novel High-Stakes</button>' +
            '</div>' +
          '</div>' +
          '<div class="sim-grid sim-grid--split">' +
            '<div class="sim-controls-col">' +
              '<div class="sim-field">' +
                '<div class="sim-label-row"><label class="sim-label" for="evsi-cost">Estimated Mistake Cost if Wrong</label><span class="sim-readout" id="evsi-cost-val"></span></div>' +
                '<input class="sim-range" id="evsi-cost" type="range" min="0" max="1000" step="1" value="' + costSliderVal + '">' +
              '</div>' +
              '<div class="sim-field">' +
                '<div class="sim-label-row"><label class="sim-label" for="evsi-unc">Wave-1 Entropy Uncertainty</label><span class="sim-readout" id="evsi-unc-val"></span></div>' +
                '<input class="sim-range" id="evsi-unc" type="range" min="0.00" max="1.00" step="0.01" value="' + s.uncertainty + '">' +
              '</div>' +
              '<div class="sim-field">' +
                '<div class="sim-label-row"><label class="sim-label" for="evsi-crop">Cropped Token Count (S_crop)</label><span class="sim-readout" id="evsi-crop-val"></span></div>' +
                '<input class="sim-range" id="evsi-crop" type="range" min="1000" max="50000" step="500" value="' + s.cropTokens + '">' +
              '</div>' +
              '<div class="sim-field">' +
                '<div class="sim-label-row"><label class="sim-label" for="evsi-lambda">Latency Penalty (λ / sec)</label><span class="sim-readout" id="evsi-lambda-val"></span></div>' +
                '<input class="sim-range" id="evsi-lambda" type="range" min="0.000" max="0.050" step="0.001" value="' + s.lambdaPerSec + '">' +
              '</div>' +
            '</div>' +
            '<div class="sim-viz-col"></div>' +
          '</div>' +
        '</div>'
      );

      host.querySelector('#evsi-cost').addEventListener('input', function (e) {
        simState.evsi.mistakeCost = sliderToCost(Number(e.target.value));
        simState.evsi.preset = 'custom';
        renderEvsiSim();
      });
      host.querySelector('#evsi-unc').addEventListener('input', function (e) {
        simState.evsi.uncertainty = Number(e.target.value);
        simState.evsi.preset = 'custom';
        renderEvsiSim();
      });
      host.querySelector('#evsi-crop').addEventListener('input', function (e) {
        simState.evsi.cropTokens = Number(e.target.value);
        simState.evsi.preset = 'custom';
        renderEvsiSim();
      });
      host.querySelector('#evsi-lambda').addEventListener('input', function (e) {
        simState.evsi.lambdaPerSec = Number(e.target.value);
        simState.evsi.preset = 'custom';
        renderEvsiSim();
      });
      var btns = host.querySelectorAll('[data-evsi-preset]');
      for (var i = 0; i < btns.length; i++) {
        btns[i].addEventListener('click', function () {
          var p = this.getAttribute('data-evsi-preset');
          if (p === 'trivial') simState.evsi = { mistakeCost: 1.50, uncertainty: 0.06, cropTokens: 2000, lambdaPerSec: 0.005, preset: 'trivial' };
          else if (p === 'ambiguous') simState.evsi = { mistakeCost: 12.00, uncertainty: 0.78, cropTokens: 4000, lambdaPerSec: 0.005, preset: 'ambiguous' };
          else if (p === 'novel') simState.evsi = { mistakeCost: 250.00, uncertainty: 0.91, cropTokens: 8000, lambdaPerSec: 0.010, preset: 'novel' };
          renderEvsiSim();
        });
      }
    }

    var cIn = host.querySelector('#evsi-cost');
    var uIn = host.querySelector('#evsi-unc');
    var crIn = host.querySelector('#evsi-crop');
    var lIn = host.querySelector('#evsi-lambda');
    if (cIn && document.activeElement !== cIn) cIn.value = costSliderVal;
    if (uIn && document.activeElement !== uIn) uIn.value = s.uncertainty;
    if (crIn && document.activeElement !== crIn) crIn.value = s.cropTokens;
    if (lIn && document.activeElement !== lIn) lIn.value = s.lambdaPerSec;
    if (cIn) cIn.setAttribute('aria-valuetext', fmtUsd(s.mistakeCost));
    host.querySelector('#evsi-cost-val').textContent = fmtUsd(s.mistakeCost);
    host.querySelector('#evsi-unc-val').textContent = s.uncertainty.toFixed(2);
    host.querySelector('#evsi-crop-val').textContent = fmtTokens(s.cropTokens);
    host.querySelector('#evsi-lambda-val').textContent = fmtUsd(s.lambdaPerSec) + '/s';

    var pBtns = host.querySelectorAll('[data-evsi-preset]');
    for (var k = 0; k < pBtns.length; k++) {
      pBtns[k].setAttribute('aria-pressed', pBtns[k].getAttribute('data-evsi-preset') === s.preset ? 'true' : 'false');
    }

    host.querySelector('.sim-viz-col').innerHTML = (
      '<div>' +
        '<span class="sim-badge ' + (m.fireWave ? 'sim-badge--fire' : 'sim-badge--exit') + '">' +
          (m.fireWave ? 'FIRE WAVE k+1 (EVSI > COST)' : 'EXIT ON WAVE 1 (SUFFICIENT CERTAINTY)') +
        '</span>' +
      '</div>' +
      '<div class="sim-evsi-compare">' +
        '<div class="sim-evsi-side">' +
          '<h4>LHS · Expected Error Reduction</h4>' +
          '<span class="sim-kpi-val sim-kpi-val--ok">' + fmtUsd(m.lhsUsd) + '</span>' +
          '<p class="sim-hint">Resolves ~' + (m.errReductionFrac * 100).toFixed(1) + '% of residual risk on ' + fmtUsd(s.mistakeCost) + ' exposure</p>' +
        '</div>' +
        '<div class="sim-evsi-side">' +
          '<h4>RHS · Wave Cost + Patience Penalty</h4>' +
          '<span class="sim-kpi-val sim-kpi-val--sky">' + fmtUsd(m.rhsUsd) + '</span>' +
          '<p class="sim-hint">Tokens ' + fmtUsd(m.tokenCostUsd) + ' + ' + m.waveLatencySec.toFixed(2) + 's wait (' + fmtUsd(m.latencyPenaltyUsd) + ')</p>' +
        '</div>' +
      '</div>' +
      '<div class="sim-note-box">' + dualExplanation + '</div>'
    );
  }

  function renderAllSimulators() {
    renderFdrSim();
    renderCropSim();
    renderEntropySim();
    renderBeamSim();
    renderEvsiSim();
  }

  function initAllSimulators() {
    injectSimulatorStyles();
    initialized = true;
    renderAllSimulators();
  }

  function syncSimulatorLens(lensMode) {
    currentLens = lensMode || 'balanced';
    if (!initialized) injectSimulatorStyles();
    renderAllSimulators();
  }

  AET.simulators = {
    initAllSimulators: initAllSimulators,
    syncSimulatorLens: syncSimulatorLens
  };
})(window.AET = window.AET || {});
