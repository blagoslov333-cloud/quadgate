(function (AET) {
  'use strict';

  var STORAGE_KEY = 'aet_today_sprint_v1';
  var currentLens = 'balanced';
  var tableState = {
    filter: 'all',
    sortKey: 'decisionIndex',
    sortDir: 'desc',
    selectedModelId: null
  };
  var selectedAxisNodeId = null;

  function injectRenderStyles() {
    if (document.getElementById('aet-render-styles')) return;
    var style = document.createElement('style');
    style.id = 'aet-render-styles';
    style.textContent = [
      '.aet-kpi-val { display: block; font-family: var(--font-display); font-size: clamp(1.45rem, 2.2vw, 1.95rem); font-weight: 700; color: var(--text-primary); letter-spacing: -0.02em; margin: 0.35rem 0 0.2rem; }',
      '.aet-kpi-label { display: block; font-family: var(--font-mono); font-size: 0.75rem; color: var(--text-muted); text-transform: uppercase; letter-spacing: 0.05em; }',
      '.aet-kpi-hint { margin: 0.5rem 0 0; font-size: 0.84rem; color: var(--text-muted); }',
      '.aet-card-top { display: flex; align-items: center; justify-content: space-between; gap: 0.5rem; margin-bottom: 0.65rem; flex-wrap: wrap; }',
      '.aet-card-title { margin: 0 0 0.5rem; font-family: var(--font-display); font-size: 1.08rem; font-weight: 700; color: var(--text-primary); }',
      '.aet-card-body { margin: 0 0 0.75rem; font-size: 0.9rem; color: var(--text-primary); line-height: 1.55; }',
      '.aet-card-muted { margin: 0 0 0.65rem; font-size: 0.86rem; color: var(--text-muted); line-height: 1.5; }',
      '.aet-stack-sm { display: flex; flex-direction: column; gap: 0.625rem; }',
      '.aet-kv-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(190px, 1fr)); gap: 0.625rem; }',
      '.aet-toolbar { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 0.75rem; margin-bottom: 0.875rem; }',
      '.aet-pill-group { display: flex; flex-wrap: wrap; gap: 0.5rem; align-items: center; }',
      '.aet-row-selected { background-color: var(--accent-primary-tint); }',
      '.aet-model-btn { width: 100%; justify-content: space-between; text-align: left; }',
      '.aet-milestone-list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 0.625rem; }',
      '.aet-milestone-item { padding: 0.75rem; background: var(--bg-subtle); border: 1px solid var(--border-default); border-radius: var(--radius-inner); display: flex; flex-direction: column; gap: 0.45rem; }',
      '.aet-milestone-btn { width: 100%; justify-content: space-between; text-align: left; }',
      '.aet-milestone-btn[aria-pressed="true"] { background-color: var(--accent-primary-tint); border-color: var(--accent-primary); color: var(--accent-primary); }',
      '.aet-progress-track { width: 100%; height: 10px; background: var(--bg-subtle); border: 1px solid var(--border-default); border-radius: 999px; overflow: hidden; margin: 0.5rem 0; }',
      '.aet-progress-fill { height: 100%; background: var(--accent-primary); border-radius: 999px; transition: width var(--motion-base) var(--ease-standard); }',
      '.aet-check-list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 0.75rem; }',
      '.aet-check-item { padding: 0.875rem; background: var(--bg-subtle); border: 1px solid var(--border-default); border-radius: var(--radius-inner); }',
      '.aet-check-label { display: flex; align-items: flex-start; gap: 0.75rem; cursor: pointer; font-weight: 600; color: var(--text-primary); min-height: 44px; }',
      '.aet-check-meta { display: flex; flex-wrap: wrap; gap: 0.5rem; margin-top: 0.35rem; padding-left: 2rem; font-size: 0.82rem; color: var(--text-muted); }',
      '.aet-ul { margin: 0.4rem 0 0; padding-left: 1.2rem; color: var(--text-muted); font-size: 0.85rem; }',
      '.aet-ul li + li { margin-top: 0.25rem; }',
      '.aet-lens-highlight { border-left: 3px solid var(--accent-primary); }'
    ].join('\n');
    document.head.appendChild(style);
  }

  function esc(val) {
    if (val === null || val === undefined) return '';
    return String(val)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function parseNum(val, fallback) {
    if (typeof val === 'number' && !isNaN(val)) return val;
    if (typeof val === 'string') {
      var cleaned = val.replace(/,/g, '');
      var matches = cleaned.match(/-?\d+(\.\d+)?/g);
      if (matches && matches.length) {
        if (matches.length >= 2 && (cleaned.indexOf('–') !== -1 || cleaned.indexOf('-') > 0)) {
          var a = parseFloat(matches[0]);
          var b = parseFloat(matches[1]);
          if (!isNaN(a) && !isNaN(b) && b >= a) return (a + b) / 2;
        }
        var n = parseFloat(matches[0]);
        if (!isNaN(n)) return n;
      }
    }
    return fallback !== undefined ? fallback : 0;
  }

  function listOrText(val) {
    if (Array.isArray(val)) return val.map(esc).join(', ');
    return esc(val || '—');
  }

  function fmtUsdVal(val) {
    if (typeof val === 'number' && !isNaN(val)) return '$' + val.toFixed(4);
    var str = String(val || '');
    return str.charAt(0) === '$' ? esc(str) : ('$' + esc(str));
  }

  function showIntuitive() {
    return currentLens === 'intuitive' || currentLens === 'balanced';
  }

  function showRigorous() {
    return currentLens === 'rigorous' || currentLens === 'balanced';
  }

  /* ------------------------------------------------------------------------
   * 1. #hero-kpis & #bridge-comparison-mount
   * ------------------------------------------------------------------------ */
  function renderHeroAndBridge(data) {
    var kpiHost = document.getElementById('hero-kpis');
    if (kpiHost && data.meta && Array.isArray(data.meta.heroStats)) {
      kpiHost.innerHTML = data.meta.heroStats.map(function (st) {
        return (
          '<article class="surface-card kpi-card">' +
            '<span class="aet-kpi-label">' + esc(st.label) + '</span>' +
            '<span class="aet-kpi-val tabular-nums">' + esc(st.value) + '</span>' +
            (st.delta ? '<span class="badge badge--emerald">' + esc(st.delta) + '</span>' : '') +
            (st.hint ? '<p class="aet-kpi-hint">' + esc(st.hint) + '</p>' : '') +
          '</article>'
        );
      }).join('');
    }

    var bridgeHost = document.getElementById('bridge-comparison-mount');
    if (bridgeHost && data.bridge) {
      var b = data.bridge;
      var leadHtml = '';
      if (showIntuitive() && b.plainAnalogy) {
        leadHtml += (
          '<div class="bento-band aet-lens-highlight">' +
            '<span class="badge badge--emerald">Plain Intuition</span>' +
            '<p class="aet-card-body" style="margin-top:0.45rem;margin-bottom:0;">' + esc(b.plainAnalogy) + '</p>' +
          '</div>'
        );
      }
      if (showRigorous() && b.thesis) {
        leadHtml += (
          '<div class="bento-band">' +
            '<span class="badge badge--sky">Unified Technical Thesis</span>' +
            '<p class="aet-card-body" style="margin-top:0.45rem;margin-bottom:0;">' + esc(b.thesis) + '</p>' +
          '</div>'
        );
      }

      var rows = Array.isArray(b.comparison) ? b.comparison.map(function (row) {
        return (
          '<tr>' +
            '<td><strong>' + esc(row.dimension) + '</strong></td>' +
            '<td>' + esc(row.uliae) + '</td>' +
            '<td>' + esc(row.quadgate) + '</td>' +
            '<td><span class="badge badge--emerald" style="white-space:normal;">' + esc(row.unified) + '</span></td>' +
          '</tr>'
        );
      }).join('') : '';

      bridgeHost.innerHTML = (
        '<div class="surface-card bento-card aet-stack-sm">' +
          leadHtml +
          '<div class="table-scroll" tabindex="0">' +
            '<table aria-label="ULIAE v3.2 versus QuadGate v0.1 unified Semantic ADC mapping">' +
              '<thead><tr><th>Dimension</th><th>ULIAE v3.2 (Human Cortex)</th><th>QuadGate v0.1 (Execution Cortex)</th><th>Unified Semantic ADC</th></tr></thead>' +
              '<tbody>' + rows + '</tbody>' +
            '</table>' +
          '</div>' +
        '</div>'
      );
    }
  }

  /* ------------------------------------------------------------------------
   * 2. #principles-grid
   * ------------------------------------------------------------------------ */
  function renderPrinciples(data) {
    var host = document.getElementById('principles-grid');
    if (!host || !Array.isArray(data.principles)) return;

    host.innerHTML = data.principles.map(function (p) {
      return (
        '<article class="surface-card bento-card aet-stack-sm">' +
          '<div class="aet-card-top">' +
            '<span class="badge badge--sky">Principle ' + esc(p.num) + '</span>' +
            (p.axiomTag ? '<span class="badge badge--emerald">' + esc(p.axiomTag) + '</span>' : '') +
          '</div>' +
          '<h3 class="aet-card-title">' + esc(p.title) + '</h3>' +
          (showIntuitive() && p.plainSummary ? '<p class="aet-card-body">' + esc(p.plainSummary) + '</p>' : '') +
          (showRigorous() && p.technicalSpec ? '<p class="aet-card-muted">' + esc(p.technicalSpec) + '</p>' : '') +
          '<div class="aet-kv-grid">' +
            '<div class="bento-band"><span class="badge">ULIAE</span><p class="aet-card-muted" style="margin:0.35rem 0 0;">' + esc(p.uliaeImplementation) + '</p></div>' +
            '<div class="bento-band"><span class="badge">QuadGate</span><p class="aet-card-muted" style="margin:0.35rem 0 0;">' + esc(p.quadgateImplementation) + '</p></div>' +
          '</div>' +
          (showRigorous() && p.formula ? '<pre class="formula-block">' + esc(p.formula) + '</pre>' : '') +
        '</article>'
      );
    }).join('');
  }

  /* ------------------------------------------------------------------------
   * 3. #physics-grid
   * ------------------------------------------------------------------------ */
  function renderPhysics(data) {
    var host = document.getElementById('physics-grid');
    if (!host || !data.decision1Physics) return;
    var dp = data.decision1Physics;

    var capsHtml = Array.isArray(dp.capabilities) ? dp.capabilities.map(function (c) {
      return (
        '<div class="bento-band">' +
          '<span class="aet-kpi-label">' + esc(c.label) + '</span>' +
          '<strong class="font-mono tabular-nums" style="display:block;font-size:1.05rem;color:var(--accent-primary);margin:0.2rem 0;">' + esc(c.value) + '</strong>' +
          '<p class="aet-card-muted" style="margin:0;">' + esc(c.detail) + '</p>' +
        '</div>'
      );
    }).join('') : '';

    var primsHtml = Array.isArray(dp.primitives) ? dp.primitives.map(function (pr) {
      return (
        '<article class="surface-card bento-card aet-stack-sm">' +
          '<div class="aet-card-top">' +
            '<code style="font-size:1rem;font-weight:700;">' + esc(pr.name) + '</code>' +
            '<span class="badge badge--sky">' + esc(pr.range) + '</span>' +
          '</div>' +
          '<p class="aet-card-body" style="margin:0;"><strong>Output:</strong> ' + esc(pr.output) + '</p>' +
          '<p class="aet-card-muted" style="margin:0;"><strong>Use Case:</strong> ' + esc(pr.useCase) + '</p>' +
        '</article>'
      );
    }).join('') : '';

    var trapsHtml = Array.isArray(dp.traps) ? dp.traps.map(function (tr, i) {
      var sev = String(tr.severity || 'HIGH').toUpperCase();
      var sevClass = sev.indexOf('CRIT') !== -1 ? 'badge--danger' : 'badge--warn';
      return (
        '<div class="bento-band">' +
          '<div class="aet-card-top">' +
            '<strong>' + (i + 1) + '. ' + esc(tr.title) + '</strong>' +
            '<span class="badge ' + sevClass + '">' + esc(sev) + '</span>' +
          '</div>' +
          '<p class="aet-card-muted" style="margin:0.2rem 0;">' + esc(tr.reality) + '</p>' +
          '<p class="aet-card-body" style="margin:0.35rem 0 0;color:var(--accent-primary);"><strong>Fix:</strong> ' + esc(tr.workaround) + '</p>' +
        '</div>'
      );
    }).join('') : '';

    host.innerHTML = (
      '<article class="surface-card bento-card aet-stack-sm">' +
        '<p class="aet-card-body" style="margin:0;">' + esc(dp.summary) + '</p>' +
        '<div class="bento-grid bento-grid--4">' + capsHtml + '</div>' +
      '</article>' +
      '<div class="bento-grid bento-grid--3">' + primsHtml + '</div>' +
      '<article class="surface-card bento-card aet-stack-sm">' +
        '<div class="aet-card-top"><h3 class="aet-card-title" style="margin:0;">7 Critical Hardware Traps &amp; Engineering Workarounds</h3><span class="badge badge--warn">Design-Around Rules</span></div>' +
        '<div class="bento-grid bento-grid--2">' + trapsHtml + '</div>' +
      '</article>'
    );
  }

  /* ------------------------------------------------------------------------
   * 4. #models-table-mount — 9-Model Table + Filter/Sort + AET.viz3d.focusModel
   * ------------------------------------------------------------------------ */
  function matchesModelFilter(model, filterKey) {
    if (filterKey === 'all') return true;
    var cat = (model.coords3d && model.coords3d.category) ? model.coords3d.category : '';
    if (filterKey === 'cloud-omnimodal') {
      return cat === 'cloud-omnimodal' || (cat === 'cloud-precision' && String(model.modalities).toLowerCase().indexOf('audio') !== -1);
    }
    if (filterKey === 'precision-edge') {
      return cat === 'cloud-precision' || cat === 'open-edge';
    }
    if (filterKey === 'local-airgap') {
      return cat === 'local-airgap' || cat === 'fallback' || model.airGapSafe === true;
    }
    return true;
  }

  function getModelSortValue(model, sortKey) {
    if (sortKey === 'cost') return parseNum(model.inputCostPer1M, 999);
    if (sortKey === 'latency') return parseNum(model.medianLatencyMs, 999);
    if (sortKey === 'decisionIndex') return parseNum(model.decisionIndex, 0);
    if (sortKey === 'maxHeads') return parseNum(model.maxHeads, 0);
    return 0;
  }

  function renderModelsTable(data) {
    var host = document.getElementById('models-table-mount');
    if (!host || !Array.isArray(data.models)) return;

    var allModels = data.models.slice();
    var filtered = allModels.filter(function (m) {
      return matchesModelFilter(m, tableState.filter);
    });

    filtered.sort(function (a, b) {
      var va = getModelSortValue(a, tableState.sortKey);
      var vb = getModelSortValue(b, tableState.sortKey);
      return tableState.sortDir === 'asc' ? va - vb : vb - va;
    });

    var cAll = allModels.length;
    var cOmni = allModels.filter(function (m) { return matchesModelFilter(m, 'cloud-omnimodal'); }).length;
    var cEdge = allModels.filter(function (m) { return matchesModelFilter(m, 'precision-edge'); }).length;
    var cAir = allModels.filter(function (m) { return matchesModelFilter(m, 'local-airgap'); }).length;

    function sortArrow(key) {
      if (tableState.sortKey !== key) return '';
      return tableState.sortDir === 'asc' ? ' ↑' : ' ↓';
    }

    var rowsHtml = filtered.map(function (m) {
      var isSel = tableState.selectedModelId === m.id;
      var costStr = typeof m.inputCostPer1M === 'number' ? '$' + m.inputCostPer1M.toFixed(3).replace(/0$/, '') : esc(m.inputCostPer1M);
      var latStr = typeof m.medianLatencyMs === 'number' ? m.medianLatencyMs + ' ms' : esc(m.medianLatencyMs);
      var diStr = m.decisionIndex !== null && m.decisionIndex !== undefined && m.decisionIndex !== '' ? esc(m.decisionIndex) : '—';
      var airBadge = m.airGapSafe
        ? '<span class="badge badge--emerald">Air-Gap Safe</span>'
        : '<span class="badge">Cloud</span>';

      return (
        '<tr class="' + (isSel ? 'aet-row-selected' : '') + '">' +
          '<td>' +
            '<button type="button" class="aet-model-btn" data-model-focus="' + esc(m.id) + '" aria-pressed="' + isSel + '">' +
              '<span><strong>' + esc(m.name) + '</strong><br><small style="color:var(--text-muted);">' + esc(m.provider) + ' · ' + esc(m.license) + '</small></span>' +
              '<span class="badge badge--sky">3D</span>' +
            '</button>' +
          '</td>' +
          '<td class="tabular-nums font-mono">' + costStr + '<br><small style="color:var(--text-muted);">Out: ' + esc(m.outputCost || '$0') + '</small></td>' +
          '<td class="tabular-nums font-mono">' + latStr + '<br><small style="color:var(--text-muted);">DI: ' + diStr + (m.ece ? ' · ECE ' + esc(m.ece) : '') + '</small></td>' +
          '<td class="tabular-nums font-mono">' + esc(m.maxHeads) + '<br><small style="color:var(--text-muted);">' + esc(m.contextWindow) + '</small></td>' +
          '<td>' + listOrText(m.modalities) + '<br><small style="color:var(--accent-secondary);">' + listOrText(m.primitives) + '</small></td>' +
          '<td>' + airBadge + '<br><small style="color:var(--text-muted);">' + esc(m.cacheSupport || 'No cache') + '</small></td>' +
          '<td><strong>' + esc(m.roleTag || '') + '</strong><p class="aet-card-muted" style="margin:0.25rem 0 0;">' + esc(m.superpower) + '</p></td>' +
        '</tr>'
      );
    }).join('');

    host.innerHTML = (
      '<div class="aet-toolbar">' +
        '<div class="aet-pill-group" role="group" aria-label="Filter models by tier">' +
          '<button type="button" data-model-filter="all" aria-pressed="' + (tableState.filter === 'all') + '">All (' + cAll + ')</button>' +
          '<button type="button" data-model-filter="cloud-omnimodal" aria-pressed="' + (tableState.filter === 'cloud-omnimodal') + '">Cloud Omnimodal (' + cOmni + ')</button>' +
          '<button type="button" data-model-filter="precision-edge" aria-pressed="' + (tableState.filter === 'precision-edge') + '">Precision / Edge (' + cEdge + ')</button>' +
          '<button type="button" data-model-filter="local-airgap" aria-pressed="' + (tableState.filter === 'local-airgap') + '">Local Air-Gap (' + cAir + ')</button>' +
        '</div>' +
        '<div class="aet-pill-group" role="group" aria-label="Sort models by metric">' +
          '<button type="button" data-model-sort="cost" aria-pressed="' + (tableState.sortKey === 'cost') + '">Cost' + sortArrow('cost') + '</button>' +
          '<button type="button" data-model-sort="latency" aria-pressed="' + (tableState.sortKey === 'latency') + '">Latency' + sortArrow('latency') + '</button>' +
          '<button type="button" data-model-sort="decisionIndex" aria-pressed="' + (tableState.sortKey === 'decisionIndex') + '">Decision Index' + sortArrow('decisionIndex') + '</button>' +
          '<button type="button" data-model-sort="maxHeads" aria-pressed="' + (tableState.sortKey === 'maxHeads') + '">Max Heads' + sortArrow('maxHeads') + '</button>' +
        '</div>' +
      '</div>' +
      '<div class="table-scroll" tabindex="0">' +
        '<table aria-label="9-model classifier landscape comparison">' +
          '<thead><tr>' +
            '<th>Model (Focus 3D)</th>' +
            '<th>Input / 1M</th>' +
            '<th>Latency &amp; Index</th>' +
            '<th>Heads &amp; Context</th>' +
            '<th>Modalities &amp; Primitives</th>' +
            '<th>Privacy &amp; Cache</th>' +
            '<th>Role &amp; Superpower</th>' +
          '</tr></thead>' +
          '<tbody>' + rowsHtml + '</tbody>' +
        '</table>' +
      '</div>'
    );

    var filterBtns = host.querySelectorAll('[data-model-filter]');
    for (var i = 0; i < filterBtns.length; i++) {
      filterBtns[i].addEventListener('click', function () {
        tableState.filter = this.getAttribute('data-model-filter');
        renderModelsTable(data);
      });
    }
    var sortBtns = host.querySelectorAll('[data-model-sort]');
    for (var j = 0; j < sortBtns.length; j++) {
      sortBtns[j].addEventListener('click', function () {
        var key = this.getAttribute('data-model-sort');
        if (tableState.sortKey === key) {
          tableState.sortDir = tableState.sortDir === 'asc' ? 'desc' : 'asc';
        } else {
          tableState.sortKey = key;
          tableState.sortDir = (key === 'cost' || key === 'latency') ? 'asc' : 'desc';
        }
        renderModelsTable(data);
      });
    }
    var rowBtns = host.querySelectorAll('[data-model-focus]');
    for (var k = 0; k < rowBtns.length; k++) {
      rowBtns[k].addEventListener('click', function () {
        var modelId = this.getAttribute('data-model-focus');
        tableState.selectedModelId = modelId;
        renderModelsTable(data);
        if (AET.viz3d && typeof AET.viz3d.focusModel === 'function') {
          AET.viz3d.focusModel(modelId);
        }
      });
    }
  }

  /* ------------------------------------------------------------------------
   * 5. #audit-grid
   * ------------------------------------------------------------------------ */
  function renderAuditTraps(data) {
    var host = document.getElementById('audit-grid');
    if (!host || !Array.isArray(data.auditTraps)) return;

    host.innerHTML = data.auditTraps.map(function (t, idx) {
      var spanClass = (idx === data.auditTraps.length - 1 && data.auditTraps.length % 2 === 1) ? ' bento-span-2' : '';
      return (
        '<article class="surface-card bento-card aet-stack-sm' + spanClass + '">' +
          '<div class="aet-card-top">' +
            '<span class="badge badge--danger">Trap ' + esc(t.num) + '</span>' +
            '<span class="badge badge--warn">Audited Premise</span>' +
          '</div>' +
          '<h3 class="aet-card-title">“' + esc(t.flawedPremise) + '”</h3>' +
          (showIntuitive() && t.intuitiveWhyItFails ? '<p class="aet-card-body">' + esc(t.intuitiveWhyItFails) + '</p>' : '') +
          (showRigorous() && t.mathematicalReality ? '<p class="aet-card-muted">' + esc(t.mathematicalReality) + '</p>' : '') +
          (showRigorous() && t.formula ? '<pre class="formula-block">' + esc(t.formula) + '</pre>' : '') +
          '<div class="bento-band"><span class="badge badge--emerald">Architectural Constraint</span><p class="aet-card-body" style="margin:0.35rem 0 0;">' + esc(t.architecturalConstraint) + '</p></div>' +
        '</article>'
      );
    }).join('');
  }

  /* ------------------------------------------------------------------------
   * 6. #proactive-grid — Step 0.1 Limits, 8K Benchmark, 6 RTE Stages, 4 Proactive
   * ------------------------------------------------------------------------ */
  function renderTomographyAndProactive(data) {
    var host = document.getElementById('proactive-grid');
    if (!host || !data.tomography) return;
    var tom = data.tomography;
    var html = '';

    if (tom.benchmarkComparison) {
      var bc = tom.benchmarkComparison;
      var fc = bc.frontierCoT || {};
      var rte = bc.rteStack || {};
      var wavesRows = Array.isArray(rte.waves) ? rte.waves.map(function (w) {
        return (
          '<tr>' +
            '<td><strong>' + esc(w.wave) + '</strong></td>' +
            '<td><code>' + esc(w.model) + '</code></td>' +
            '<td class="tabular-nums font-mono">' + esc(w.heads) + '</td>' +
            '<td class="tabular-nums font-mono">' + esc(w.latencyMs) + ' ms</td>' +
            '<td class="tabular-nums font-mono">' + fmtUsdVal(w.costUsd) + '</td>' +
            '<td>' + esc(w.role) + '</td>' +
          '</tr>'
        );
      }).join('') : '';

      html += (
        '<article class="surface-card bento-card aet-stack-sm bento-span-2">' +
          '<div class="aet-card-top">' +
            '<h3 class="aet-card-title" style="margin:0;">8,000-Token Multimodal Parcel Benchmark</h3>' +
            '<span class="badge badge--emerald">' + esc(rte.speedupFactor || '~29× faster') + ' · ' + esc(rte.costFactor || '~10× cheaper') + '</span>' +
          '</div>' +
          '<p class="aet-card-muted" style="margin:0;">' + esc(bc.parcelSpec) + '</p>' +
          '<div class="aet-kv-grid">' +
            '<div class="bento-band">' +
              '<span class="badge badge--danger">Frontier Serial CoT</span>' +
              '<strong class="font-mono tabular-nums" style="display:block;font-size:1.1rem;margin:0.35rem 0;">' + esc(fc.latencyMs) + ' ms · ' + (fc.costDisplay ? esc(fc.costDisplay) : fmtUsdVal(fc.costUsd)) + '</strong>' +
              '<p class="aet-card-muted" style="margin:0;">' + esc(fc.outputNature) + (fc.reliabilityNote ? ' — ' + esc(fc.reliabilityNote) : '') + '</p>' +
            '</div>' +
            '<div class="bento-band aet-lens-highlight">' +
              '<span class="badge badge--emerald">3-Wave RTE Stack</span>' +
              '<strong class="font-mono tabular-nums" style="display:block;font-size:1.1rem;margin:0.35rem 0;">' + esc(rte.totalLatencyMs) + ' ms · ' + (rte.costDisplay ? esc(rte.costDisplay) : fmtUsdVal(rte.totalCostUsd)) + '</strong>' +
              '<p class="aet-card-body" style="margin:0;">' + esc(rte.distributionsExtracted) + ' calibrated orthogonal probability distributions before any frontier LLM speaks.</p>' +
            '</div>' +
          '</div>' +
          (wavesRows ? '<div class="table-scroll" tabindex="0"><table aria-label="3-Wave RTE breakdown"><thead><tr><th>Wave</th><th>Model</th><th>Heads</th><th>Latency</th><th>Cost</th><th>Role</th></tr></thead><tbody>' + wavesRows + '</tbody></table></div>' : '') +
        '</article>'
      );
    }

    if (Array.isArray(tom.step01Limitations)) {
      var lims = tom.step01Limitations.map(function (l, i) {
        return (
          '<div class="bento-band">' +
            '<strong>' + (i + 1) + '. ' + esc(l.title) + '</strong>' +
            '<p class="aet-card-muted" style="margin:0.25rem 0;">' + esc(l.limitation) + '</p>' +
            '<p class="aet-card-body" style="margin:0;color:var(--accent-primary);"><strong>Unlocked:</strong> ' + esc(l.unlockedParadigm) + '</p>' +
          '</div>'
        );
      }).join('');
      html += (
        '<article class="surface-card bento-card aet-stack-sm bento-span-2">' +
          '<div class="aet-card-top"><h3 class="aet-card-title" style="margin:0;">Why ULIAE v3.2 &amp; QuadGate v0.1 Were Step 0.1</h3><span class="badge badge--warn">4 Structural Limits</span></div>' +
          '<div class="bento-grid bento-grid--2">' + lims + '</div>' +
        '</article>'
      );
    }

    if (Array.isArray(tom.rteStages)) {
      var stages = tom.rteStages.map(function (st) {
        var text = currentLens === 'intuitive' ? st.plainRole : (currentLens === 'rigorous' ? st.technicalRole : (st.plainRole + ' — ' + st.technicalRole));
        return (
          '<div class="bento-band">' +
            '<div class="aet-card-top"><span class="badge badge--sky">' + esc(st.stageId) + '</span><span class="font-mono" style="font-size:0.78rem;color:var(--accent-primary);">' + esc(st.latency) + ' · ' + esc(st.cost) + '</span></div>' +
            '<strong style="display:block;margin-bottom:0.25rem;">' + esc(st.name) + '</strong>' +
            '<p class="aet-card-muted" style="margin:0;">' + esc(text) + '</p>' +
          '</div>'
        );
      }).join('');
      html += (
        '<article class="surface-card bento-card aet-stack-sm bento-span-2">' +
          '<div class="aet-card-top"><h3 class="aet-card-title" style="margin:0;">6-Stage Recursive Tomographic Engine (Stage 0 → Stage 5)</h3><span class="badge badge--emerald">Control Pipeline</span></div>' +
          '<div class="bento-grid bento-grid--3">' + stages + '</div>' +
        '</article>'
      );
    }

    if (Array.isArray(tom.proactiveCapabilities)) {
      html += tom.proactiveCapabilities.map(function (pc, idx) {
        return (
          '<article class="surface-card bento-card aet-stack-sm">' +
            '<div class="aet-card-top"><span class="badge badge--violet">Proactive 0' + (idx + 1) + '</span><span class="badge">' + esc(pc.trigger) + '</span></div>' +
            '<h3 class="aet-card-title">' + esc(pc.title) + '</h3>' +
            (showIntuitive() && pc.plainBenefit ? '<p class="aet-card-body">' + esc(pc.plainBenefit) + '</p>' : '') +
            (showRigorous() && pc.mechanism ? '<p class="aet-card-muted">' + esc(pc.mechanism) + '</p>' : '') +
            (pc.safeguards ? '<div class="bento-band"><span class="badge badge--emerald">Safeguards</span><p class="aet-card-muted" style="margin:0.3rem 0 0;">' + esc(pc.safeguards) + '</p></div>' : '') +
          '</article>'
        );
      }).join('');
    }

    host.innerHTML = html;
  }

  /* ------------------------------------------------------------------------
   * 7. #mech-1-mount .. #mech-4-mount
   * ------------------------------------------------------------------------ */
  function renderMechanisms(data) {
    if (!data.mechanisms) return;
    var mechs = data.mechanisms;

    // Mechanism 1
    var m1Host = document.getElementById('mech-1-mount');
    if (m1Host && mechs.m1) {
      var m1 = mechs.m1;
      var steps1 = Array.isArray(m1.steps) ? m1.steps.map(function (st) {
        return '<div class="bento-band"><strong>' + esc(st.label) + '</strong><p class="aet-card-muted" style="margin:0.25rem 0 0;">' + esc(st.detail) + '</p></div>';
      }).join('') : '';
      m1Host.innerHTML = (
        '<div class="aet-stack-sm">' +
          '<div class="aet-card-top"><span class="badge badge--emerald">Mechanism ' + esc(m1.num) + '</span><span class="badge badge--sky">' + esc(m1.tokenSavingsRange) + '</span></div>' +
          '<h3 class="aet-card-title">' + esc(m1.title) + '</h3>' +
          '<p class="aet-card-muted">' + esc(m1.subtitle) + '</p>' +
          (showIntuitive() ? '<p class="aet-card-body">' + esc(m1.plainExplanation) + '</p>' : '') +
          (showRigorous() ? '<p class="aet-card-muted">' + esc(m1.technicalFlow) + '</p>' : '') +
          (m1.sliceRule ? '<pre class="formula-block">' + esc(m1.sliceRule) + '</pre>' : '') +
          steps1 +
        '</div>'
      );
    }

    // Mechanism 2 (Full mathematical formula cards + plain-English translations)
    var m2Host = document.getElementById('mech-2-mount');
    if (m2Host && mechs.m2) {
      var m2 = mechs.m2;
      var eqsHtml = Array.isArray(m2.equations) ? m2.equations.map(function (eq) {
        return (
          '<div class="bento-band aet-stack-sm">' +
            '<div class="aet-card-top"><strong>' + esc(eq.name) + '</strong><span class="badge badge--sky">Math Card</span></div>' +
            (showRigorous() ? '<pre class="formula-block">' + esc(eq.readableMath || eq.latexText) + '</pre>' : '') +
            (showIntuitive() ? '<p class="aet-card-body" style="margin:0;">' + esc(eq.plainMeaning) + '</p>' : '') +
            (showRigorous() && eq.variables ? '<p class="aet-card-muted" style="margin:0;"><strong>Variables:</strong> ' + listOrText(eq.variables) + '</p>' : '') +
          '</div>'
        );
      }).join('') : '';

      m2Host.innerHTML = (
        '<div class="aet-stack-sm">' +
          '<div class="aet-card-top"><span class="badge badge--emerald">Mechanism ' + esc(m2.num) + '</span><span class="badge badge--warn">Role Inversion</span></div>' +
          '<h3 class="aet-card-title">' + esc(m2.title) + '</h3>' +
          '<p class="aet-card-muted">' + esc(m2.subtitle) + '</p>' +
          (showIntuitive() ? '<p class="aet-card-body">' + esc(m2.plainExplanation) + '</p>' : '') +
          (showRigorous() ? '<p class="aet-card-muted">' + esc(m2.technicalFlow) + '</p>' : '') +
          eqsHtml +
          (m2.exampleDigest ? '<pre class="formula-block">' + esc(typeof m2.exampleDigest === 'string' ? m2.exampleDigest : JSON.stringify(m2.exampleDigest, null, 2)) + '</pre>' : '') +
        '</div>'
      );
    }

    // Mechanism 3
    var m3Host = document.getElementById('mech-3-mount');
    if (m3Host && mechs.m3) {
      var m3 = mechs.m3;
      var bs = m3.beamSpecs || {};
      m3Host.innerHTML = (
        '<div class="aet-stack-sm">' +
          '<div class="aet-card-top"><span class="badge badge--emerald">Mechanism ' + esc(m3.num) + '</span><span class="badge badge--sky">' + esc(bs.totalHeads || '800') + ' Parallel Heads</span></div>' +
          '<h3 class="aet-card-title">' + esc(m3.title) + '</h3>' +
          '<p class="aet-card-muted">' + esc(m3.subtitle) + '</p>' +
          (showIntuitive() ? '<p class="aet-card-body">' + esc(m3.plainExplanation) + '</p>' : '') +
          (showRigorous() ? '<p class="aet-card-muted">' + esc(m3.technicalFlow) + '</p>' : '') +
          '<div class="aet-kv-grid">' +
            '<div class="bento-band"><span class="aet-kpi-label">Workers × Candidates</span><strong class="font-mono">' + esc(bs.workers) + ' → ' + esc(bs.candidates) + '</strong></div>' +
            '<div class="bento-band"><span class="aet-kpi-label">Matrix Size</span><strong class="font-mono">' + esc(bs.candidates) + ' × ' + esc(bs.rubricChecks) + ' = ' + esc(bs.totalHeads) + '</strong></div>' +
            '<div class="bento-band"><span class="aet-kpi-label">Latency &amp; Cost</span><strong class="font-mono" style="color:var(--accent-primary);">' + esc(bs.totalLatencyMs) + ' ms · ' + fmtUsdVal(bs.totalCostUsd) + '</strong></div>' +
          '</div>' +
          (m3.selectionEquation ? '<pre class="formula-block">' + esc(m3.selectionEquation) + '</pre>' : '') +
        '</div>'
      );
    }

    // Mechanism 4
    var m4Host = document.getElementById('mech-4-mount');
    if (m4Host && mechs.m4) {
      var m4 = mechs.m4;
      var cf = m4.clinicalFusion || {};
      var sf = m4.swarmFusion || {};
      var chHtml = Array.isArray(cf.channels) ? cf.channels.map(function (ch) {
        return (
          '<div class="bento-band">' +
            '<div class="aet-card-top"><strong>' + esc(ch.name) + '</strong><span class="badge badge--sky">' + esc(ch.heads) + ' heads</span></div>' +
            '<p class="aet-card-muted" style="margin:0;">' + listOrText(ch.signals) + '</p>' +
          '</div>'
        );
      }).join('') : '';

      m4Host.innerHTML = (
        '<div class="aet-stack-sm">' +
          '<div class="aet-card-top"><span class="badge badge--emerald">Mechanism ' + esc(m4.num) + '</span><span class="badge badge--violet">' + esc(cf.totalHeads || '750') + ' Cross-Modal Heads</span></div>' +
          '<h3 class="aet-card-title">' + esc(m4.title) + '</h3>' +
          '<p class="aet-card-muted">' + esc(m4.subtitle) + '</p>' +
          (showIntuitive() ? '<p class="aet-card-body">' + esc(m4.plainExplanation) + '</p>' : '') +
          '<div class="bento-grid bento-grid--3">' + chHtml + '</div>' +
          (cf.divergenceFormula ? '<pre class="formula-block">' + esc(cf.divergenceFormula) + (cf.exampleCase ? '\n' + esc(cf.exampleCase) : '') + '</pre>' : '') +
          '<div class="aet-kv-grid">' +
            '<div class="bento-band"><span class="badge badge--sky">Software Swarm</span><p class="aet-card-muted" style="margin:0.35rem 0 0;">' + esc(sf.softwarePayload) + '</p></div>' +
            '<div class="bento-band"><span class="badge badge--warn">ERP &amp; Supply Chain</span><p class="aet-card-muted" style="margin:0.35rem 0 0;">' + esc(sf.erpPayload) + '</p></div>' +
            '<div class="bento-band"><span class="badge badge--emerald">Gate-4 Oracle</span><p class="aet-card-muted" style="margin:0.35rem 0 0;">' + esc(sf.oracleGate) + '</p></div>' +
          '</div>' +
        '</div>'
      );
    }
  }

  /* ------------------------------------------------------------------------
   * 8. #evsi-lens-mount
   * ------------------------------------------------------------------------ */
  function renderEvsiLens(data) {
    var host = document.getElementById('evsi-lens-mount');
    if (!host || !data.evsi) return;
    var ev = data.evsi;

    var stepsHtml = Array.isArray(ev.stepByStepIntuition) ? ev.stepByStepIntuition.map(function (st) {
      return (
        '<div class="bento-band">' +
          '<strong>' + esc(st.part) + '</strong>' +
          (showIntuitive() ? '<p class="aet-card-body" style="margin:0.25rem 0;">' + esc(st.meaningPlain) + '</p>' : '') +
          (showRigorous() ? '<p class="aet-card-muted font-mono" style="margin:0;">' + esc(st.meaningMath) + '</p>' : '') +
        '</div>'
      );
    }).join('') : '';

    var regimesHtml = Array.isArray(ev.regimes) ? ev.regimes.map(function (rg) {
      var badgeCls = String(rg.sharePct).indexOf('70') !== -1 ? 'badge--emerald' : (String(rg.sharePct).indexOf('25') !== -1 ? 'badge--warn' : 'badge--danger');
      return (
        '<article class="surface-card bento-card aet-stack-sm">' +
          '<div class="aet-card-top"><span class="badge ' + badgeCls + '">' + esc(rg.sharePct) + ' Traffic</span><span class="font-mono" style="font-size:0.8rem;color:var(--accent-secondary);">' + esc(rg.latencyMs) + ' ms · ' + fmtUsdVal(rg.costUsd) + '</span></div>' +
          '<h4 class="aet-card-title" style="margin:0;">' + esc(rg.name) + '</h4>' +
          '<p class="aet-card-muted" style="margin:0;"><strong>Trigger:</strong> ' + esc(rg.trigger) + '</p>' +
          (showIntuitive() ? '<p class="aet-card-body" style="margin:0;">' + esc(rg.actionPlain) + '</p>' : '') +
          (showRigorous() ? '<p class="aet-card-muted" style="margin:0;">' + esc(rg.actionTech) + '</p>' : '') +
        '</article>'
      );
    }).join('') : '';

    var dualCards = '';
    if (showIntuitive()) {
      dualCards += (
        '<article class="surface-card bento-card aet-lens-highlight aet-stack-sm">' +
          '<span class="badge badge--emerald">Plain-English Non-Technical Guide</span>' +
          '<h3 class="aet-card-title" style="margin:0;">' + esc(ev.plainAnalogyTitle) + '</h3>' +
          '<p class="aet-card-body" style="margin:0;">' + esc(ev.plainAnalogyText) + '</p>' +
        '</article>'
      );
    }
    if (showRigorous()) {
      dualCards += (
        '<article class="surface-card bento-card aet-stack-sm">' +
          '<span class="badge badge--sky">Formal Expected-Loss Law</span>' +
          '<pre class="formula-block">' + esc(ev.readableFormula || ev.equationText) + '</pre>' +
          (ev.equationText && ev.readableFormula && ev.equationText !== ev.readableFormula ? '<p class="aet-card-muted font-mono" style="margin:0;">' + esc(ev.equationText) + '</p>' : '') +
        '</article>'
      );
    }

    host.innerHTML = (
      '<div class="bento-grid ' + (currentLens === 'balanced' ? 'bento-grid--2' : '') + '">' + dualCards + '</div>' +
      (stepsHtml ? '<div class="surface-card bento-card aet-stack-sm"><h3 class="aet-card-title" style="margin:0;">Term-by-Term Breakdown</h3><div class="bento-grid bento-grid--2">' + stepsHtml + '</div></div>' : '') +
      '<div class="bento-grid bento-grid--3">' + regimesHtml + '</div>'
    );
  }

  /* ------------------------------------------------------------------------
   * 9. #cortex-tensor-mount & #evolution-axes-mount
   * ------------------------------------------------------------------------ */
  function renderEvolutionAndCortex(data) {
    var ctHost = document.getElementById('cortex-tensor-mount');
    if (ctHost && Array.isArray(data.cortexTensor)) {
      ctHost.innerHTML = data.cortexTensor.map(function (mod, i) {
        return (
          '<article class="surface-card bento-card aet-stack-sm">' +
            '<div class="aet-card-top"><span class="badge badge--emerald">Module 0' + (i + 1) + '</span><span class="badge">Replaces: ' + esc(mod.replaces) + '</span></div>' +
            '<h3 class="aet-card-title">' + esc(mod.name) + '</h3>' +
            '<p class="aet-card-body" style="margin:0;">' + esc(mod.capability) + '</p>' +
            (mod.keyEquationOrContract ? '<pre class="formula-block">' + esc(mod.keyEquationOrContract) + '</pre>' : '') +
          '</article>'
        );
      }).join('');
    }

    var axHost = document.getElementById('evolution-axes-mount');
    if (axHost && data.evolutionAxes && Array.isArray(data.evolutionAxes.axes)) {
      axHost.innerHTML = (
        '<div class="bento-grid bento-grid--3">' +
        data.evolutionAxes.axes.map(function (ax) {
          var badgeCls = ax.id === 'vertical' ? 'badge--emerald' : (ax.id === 'horizontal' ? 'badge--sky' : 'badge--violet');
          var msHtml = Array.isArray(ax.milestones) ? ax.milestones.map(function (ms) {
            var isSel = selectedAxisNodeId === ms.id;
            return (
              '<li class="aet-milestone-item">' +
                '<button type="button" class="aet-milestone-btn" data-axis-node="' + esc(ms.id) + '" aria-pressed="' + isSel + '">' +
                  '<span><strong>' + esc(ms.num) + '. ' + esc(ms.title) + '</strong></span>' +
                  '<span class="badge badge--sky">3D</span>' +
                '</button>' +
                (showIntuitive() && ms.plainSummary ? '<p class="aet-card-body" style="margin:0;font-size:0.84rem;">' + esc(ms.plainSummary) + '</p>' : '') +
                (showRigorous() && ms.technicalDetail ? '<p class="aet-card-muted" style="margin:0;font-size:0.81rem;">' + esc(ms.technicalDetail) + '</p>' : '') +
                (ms.impactMetric ? '<span class="font-mono" style="font-size:0.75rem;color:var(--accent-primary);">' + esc(ms.impactMetric) + '</span>' : '') +
              '</li>'
            );
          }).join('') : '';

          return (
            '<article class="surface-card bento-card aet-stack-sm">' +
              '<div class="aet-card-top"><span class="badge ' + badgeCls + '">' + esc(ax.label) + '</span></div>' +
              '<h3 class="aet-card-title" style="margin:0;">' + esc(ax.subtitle) + '</h3>' +
              '<p class="aet-card-muted" style="margin:0;">' + esc(ax.summary) + '</p>' +
              '<ul class="aet-milestone-list">' + msHtml + '</ul>' +
            '</article>'
          );
        }).join('') +
        '</div>'
      );

      var msBtns = axHost.querySelectorAll('[data-axis-node]');
      for (var i = 0; i < msBtns.length; i++) {
        msBtns[i].addEventListener('click', function () {
          var nodeId = this.getAttribute('data-axis-node');
          selectedAxisNodeId = nodeId;
          renderEvolutionAndCortex(data);
          if (AET.viz3d && typeof AET.viz3d.focusAxisNode === 'function') {
            AET.viz3d.focusAxisNode(nodeId);
          }
        });
      }
    }
  }

  /* ------------------------------------------------------------------------
   * 10. #roadmap-today-mount & #roadmap-future-mount
   * ------------------------------------------------------------------------ */
  function loadChecklistState() {
    try {
      var raw = window.localStorage.getItem(STORAGE_KEY);
      return raw ? JSON.parse(raw) : {};
    } catch (e) {
      return {};
    }
  }

  function saveChecklistState(state) {
    try {
      window.localStorage.setItem(STORAGE_KEY, JSON.stringify(state));
    } catch (e) {
      // Ignore private-mode storage restrictions gracefully
    }
  }

  function renderRoadmap(data) {
    var todayHost = document.getElementById('roadmap-today-mount');
    if (todayHost && data.roadmap && data.roadmap.todaySprint) {
      var sp = data.roadmap.todaySprint;
      var tasks = Array.isArray(sp.tasks) ? sp.tasks : [];
      var checkedMap = loadChecklistState();
      var doneCount = 0;
      var doneMin = 0;
      var totalMin = 0;

      for (var i = 0; i < tasks.length; i++) {
        var dur = parseNum(tasks[i].durationMin, 0);
        totalMin += dur;
        if (checkedMap[tasks[i].id]) {
          doneCount += 1;
          doneMin += dur;
        }
      }
      var pct = totalMin > 0 ? Math.round((doneMin / totalMin) * 100) : 0;

      var tasksHtml = tasks.map(function (tk) {
        var isDone = Boolean(checkedMap[tk.id]);
        var cbId = 'sprint-task-' + esc(tk.id);
        var dels = Array.isArray(tk.deliverables) && tk.deliverables.length
          ? '<ul class="aet-ul">' + tk.deliverables.map(function (d) { return '<li>' + esc(d) + '</li>'; }).join('') + '</ul>'
          : '';
        return (
          '<li class="aet-check-item">' +
            '<label class="aet-check-label" for="' + cbId + '">' +
              '<input type="checkbox" id="' + cbId + '" data-sprint-id="' + esc(tk.id) + '"' + (isDone ? ' checked' : '') + '>' +
              '<span>' + esc(tk.step ? tk.step + '. ' : '') + esc(tk.title) + '</span>' +
            '</label>' +
            '<div class="aet-check-meta">' +
              '<span class="badge badge--sky">' + esc(tk.durationMin) + ' min</span>' +
              '<span class="badge ' + (isDone ? 'badge--emerald' : '') + '">' + (isDone ? 'Completed' : 'Pending') + '</span>' +
            '</div>' +
            dels +
          '</li>'
        );
      }).join('');

      todayHost.innerHTML = (
        '<div class="aet-stack-sm">' +
          '<div class="aet-card-top">' +
            '<span class="badge badge--emerald">6-Hour Anti-Sprawl Sprint</span>' +
            '<button type="button" id="roadmap-reset-btn">Reset Checklist</button>' +
          '</div>' +
          '<h3 class="aet-card-title" style="margin:0;">' + esc(sp.title) + '</h3>' +
          (sp.warning ? '<div class="bento-band"><span class="badge badge--warn">Protocol Guard</span><p class="aet-card-muted" style="margin:0.35rem 0 0;">' + esc(sp.warning) + '</p></div>' : '') +
          '<div>' +
            '<div class="aet-card-top" style="margin-bottom:0.2rem;">' +
              '<span class="font-mono tabular-nums" style="font-size:0.84rem;">Progress: <strong>' + doneCount + ' / ' + tasks.length + '</strong> tasks</span>' +
              '<span class="font-mono tabular-nums" style="font-size:0.84rem;color:var(--accent-primary);"><strong>' + doneMin + ' / ' + totalMin + ' min</strong> (' + pct + '%)</span>' +
            '</div>' +
            '<div class="aet-progress-track" role="progressbar" aria-valuenow="' + pct + '" aria-valuemin="0" aria-valuemax="100" aria-label="6-hour sprint completion">' +
              '<div class="aet-progress-fill" style="width:' + pct + '%;"></div>' +
            '</div>' +
          '</div>' +
          '<ul class="aet-check-list">' + tasksHtml + '</ul>' +
        '</div>'
      );

      var cbs = todayHost.querySelectorAll('[data-sprint-id]');
      for (var c = 0; c < cbs.length; c++) {
        cbs[c].addEventListener('change', function () {
          var id = this.getAttribute('data-sprint-id');
          var next = loadChecklistState();
          next[id] = this.checked;
          saveChecklistState(next);
          renderRoadmap(data);
        });
      }
      var resetBtn = todayHost.querySelector('#roadmap-reset-btn');
      if (resetBtn) {
        resetBtn.addEventListener('click', function () {
          saveChecklistState({});
          renderRoadmap(data);
        });
      }
    }

    var futureHost = document.getElementById('roadmap-future-mount');
    if (futureHost && data.roadmap && Array.isArray(data.roadmap.futureHorizons)) {
      futureHost.innerHTML = data.roadmap.futureHorizons.map(function (fh) {
        var dels = Array.isArray(fh.keyDeliverables)
          ? '<ul class="aet-ul">' + fh.keyDeliverables.map(function (d) { return '<li>' + esc(d) + '</li>'; }).join('') + '</ul>'
          : '';
        return (
          '<article class="surface-card bento-card aet-stack-sm">' +
            '<div class="aet-card-top"><span class="badge badge--violet">' + esc(fh.horizon) + '</span><span class="badge badge--sky">' + esc(fh.timeframe) + '</span></div>' +
            '<h3 class="aet-card-title" style="margin:0;">' + esc(fh.focus) + '</h3>' +
            dels +
            (fh.successCriteria ? '<div class="bento-band"><span class="badge badge--emerald">Exit Criteria</span><p class="aet-card-muted" style="margin:0.3rem 0 0;">' + esc(fh.successCriteria) + '</p></div>' : '') +
          '</article>'
        );
      }).join('');
    }
  }

  function renderAllSections(lensMode) {
    currentLens = lensMode || 'balanced';
    injectRenderStyles();
    var data = AET.data || {};
    renderHeroAndBridge(data);
    renderPrinciples(data);
    renderPhysics(data);
    renderModelsTable(data);
    renderAuditTraps(data);
    renderTomographyAndProactive(data);
    renderMechanisms(data);
    renderEvsiLens(data);
    renderEvolutionAndCortex(data);
    renderRoadmap(data);
  }

  AET.render = {
    renderAllSections: renderAllSections
  };
})(window.AET = window.AET || {});
