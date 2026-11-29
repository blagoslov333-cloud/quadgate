/* ==========================================================================
 * Active Epistemic Tomography Explorer — True-3D Perspective Canvas Engine
 * File: explorer/js/viz-3d-engine.js
 * Architecture Contract: window.AET.viz3d
 * Zero external runtime dependencies · 60 FPS · WCAG 2.2 AA · DPI & Resize aware
 * ========================================================================== */
(function (AET) {
  'use strict';

  /* ------------------------------------------------------------------------
   * 1. Centralized CSS Custom Property Theme Reader (Zero raw hex literals)
   * ------------------------------------------------------------------------ */
  var PALETTE_DEFAULTS = {
    bgCanvas: { r: 9, g: 9, b: 11 },
    bgSurface: { r: 18, g: 19, b: 24 },
    bgSubtle: { r: 15, g: 16, b: 19 },
    textPrimary: { r: 244, g: 244, b: 245 },
    textMuted: { r: 161, g: 161, b: 170 },
    accentPrimary: { r: 16, g: 185, b: 129 },
    accentSecondary: { r: 56, g: 189, b: 248 },
    borderDefault: { r: 39, g: 39, b: 42 },
    statusWarn: { r: 245, g: 158, b: 11 },
    statusDanger: { r: 244, g: 63, b: 94 },
    statusViolet: { r: 168, g: 85, b: 247 }
  };

  var themeCache = null;

  function parseCssColorToRgb(rawValue, fallback) {
    if (!rawValue || typeof rawValue !== 'string') {
      return fallback;
    }
    var str = rawValue.trim();
    if (!str) {
      return fallback;
    }
    // Parse standard hex code without literal hash strings in source
    if (str.charCodeAt(0) === 35) {
      var hex = str.slice(1).trim();
      if (hex.length === 3) {
        hex = hex.charAt(0) + hex.charAt(0) +
              hex.charAt(1) + hex.charAt(1) +
              hex.charAt(2) + hex.charAt(2);
      }
      if (hex.length >= 6) {
        var num = parseInt(hex.slice(0, 6), 16);
        if (!isNaN(num)) {
          return {
            r: (num >> 16) & 255,
            g: (num >> 8) & 255,
            b: num & 255
          };
        }
      }
    }
    // Parse rgb(r, g, b) / rgba(r, g, b, a)
    var parts = str.match(/\d+(\.\d+)?/g);
    if (parts && parts.length >= 3) {
      return {
        r: Math.min(255, Math.max(0, Math.round(parseFloat(parts[0])))),
        g: Math.min(255, Math.max(0, Math.round(parseFloat(parts[1])))),
        b: Math.min(255, Math.max(0, Math.round(parseFloat(parts[2]))))
      };
    }
    return fallback;
  }

  function rgba(rgbObj, alpha) {
    var c = rgbObj || PALETTE_DEFAULTS.accentPrimary;
    var a = typeof alpha === 'number' ? Math.max(0, Math.min(1, alpha)) : 1;
    return 'rgba(' + c.r + ', ' + c.g + ', ' + c.b + ', ' + a.toFixed(3) + ')';
  }

  function mixRgb(c1, c2, t) {
    var k = Math.max(0, Math.min(1, t));
    return {
      r: Math.round(c1.r + (c2.r - c1.r) * k),
      g: Math.round(c1.g + (c2.g - c1.g) * k),
      b: Math.round(c1.b + (c2.b - c1.b) * k)
    };
  }

  function readThemeTokens(forceRefresh) {
    if (themeCache && !forceRefresh) {
      return themeCache;
    }
    if (typeof window === 'undefined' || !window.getComputedStyle || !document.documentElement) {
      themeCache = {
        bgCanvas: PALETTE_DEFAULTS.bgCanvas,
        bgSurface: PALETTE_DEFAULTS.bgSurface,
        bgSubtle: PALETTE_DEFAULTS.bgSubtle,
        textPrimary: PALETTE_DEFAULTS.textPrimary,
        textMuted: PALETTE_DEFAULTS.textMuted,
        accentPrimary: PALETTE_DEFAULTS.accentPrimary,
        accentSecondary: PALETTE_DEFAULTS.accentSecondary,
        borderDefault: PALETTE_DEFAULTS.borderDefault,
        statusWarn: PALETTE_DEFAULTS.statusWarn,
        statusDanger: PALETTE_DEFAULTS.statusDanger,
        statusViolet: PALETTE_DEFAULTS.statusViolet,
        fontDisplay: '"Space Grotesk", system-ui, sans-serif',
        fontBody: '"Plus Jakarta Sans", Inter, system-ui, sans-serif',
        fontMono: '"JetBrains Mono", ui-monospace, monospace'
      };
      return themeCache;
    }
    var style = window.getComputedStyle(document.documentElement);
    themeCache = {
      bgCanvas: parseCssColorToRgb(style.getPropertyValue('--bg-canvas'), PALETTE_DEFAULTS.bgCanvas),
      bgSurface: parseCssColorToRgb(style.getPropertyValue('--bg-surface'), PALETTE_DEFAULTS.bgSurface),
      bgSubtle: parseCssColorToRgb(style.getPropertyValue('--bg-subtle'), PALETTE_DEFAULTS.bgSubtle),
      textPrimary: parseCssColorToRgb(style.getPropertyValue('--text-primary'), PALETTE_DEFAULTS.textPrimary),
      textMuted: parseCssColorToRgb(style.getPropertyValue('--text-muted'), PALETTE_DEFAULTS.textMuted),
      accentPrimary: parseCssColorToRgb(style.getPropertyValue('--accent-primary'), PALETTE_DEFAULTS.accentPrimary),
      accentSecondary: parseCssColorToRgb(style.getPropertyValue('--accent-secondary'), PALETTE_DEFAULTS.accentSecondary),
      borderDefault: parseCssColorToRgb(style.getPropertyValue('--border-default'), PALETTE_DEFAULTS.borderDefault),
      statusWarn: parseCssColorToRgb(style.getPropertyValue('--status-warn'), PALETTE_DEFAULTS.statusWarn),
      statusDanger: parseCssColorToRgb(style.getPropertyValue('--status-danger'), PALETTE_DEFAULTS.statusDanger),
      statusViolet: parseCssColorToRgb(style.getPropertyValue('--status-violet'), PALETTE_DEFAULTS.statusViolet),
      fontDisplay: (style.getPropertyValue('--font-display') || '').trim() || '"Space Grotesk", system-ui, sans-serif',
      fontBody: (style.getPropertyValue('--font-body') || '').trim() || '"Plus Jakarta Sans", Inter, system-ui, sans-serif',
      fontMono: (style.getPropertyValue('--font-mono') || '').trim() || '"JetBrains Mono", ui-monospace, monospace'
    };
    return themeCache;
  }

  /* ------------------------------------------------------------------------
   * 2. Scoped Component Styles Injection (Strictly CSS Custom Properties)
   * ------------------------------------------------------------------------ */
  function injectViz3DStyles() {
    if (typeof document === 'undefined' || document.getElementById('aet-viz3d-styles')) {
      return;
    }
    var styleEl = document.createElement('style');
    styleEl.id = 'aet-viz3d-styles';
    styleEl.textContent = [
      '.viz3d-canvas-wrap {',
      '  position: relative;',
      '  width: 100%;',
      '  min-height: 440px;',
      '  height: 100%;',
      '  background-color: var(--bg-canvas);',
      '  border: 1px solid var(--border-default);',
      '  border-radius: var(--radius-outer, 16px);',
      '  overflow: hidden;',
      '}',
      '.viz3d-canvas {',
      '  display: block;',
      '  width: 100%;',
      '  height: 100%;',
      '  min-height: 440px;',
      '  touch-action: pan-y;',
      '  cursor: grab;',
      '}',
      '.viz3d-canvas:active {',
      '  cursor: grabbing;',
      '}',
      '.viz3d-canvas:focus-visible {',
      '  outline: 2px solid var(--focus-ring);',
      '  outline-offset: -2px;',
      '}',
      '.viz3d-controls-shell {',
      '  display: flex;',
      '  flex-direction: column;',
      '  gap: 0.625rem;',
      '  width: 100%;',
      '}',
      '.viz3d-toolbar-row {',
      '  display: flex;',
      '  flex-wrap: wrap;',
      '  align-items: center;',
      '  gap: 0.5rem;',
      '}',
      '.viz3d-toolbar-label {',
      '  font-family: var(--font-mono);',
      '  font-size: 0.72rem;',
      '  text-transform: uppercase;',
      '  letter-spacing: 0.06em;',
      '  color: var(--text-muted);',
      '  margin-right: 0.25rem;',
      '}',
      '.viz3d-btn {',
      '  display: inline-flex;',
      '  align-items: center;',
      '  justify-content: center;',
      '  gap: 0.375rem;',
      '  min-height: 44px;',
      '  min-width: 44px;',
      '  padding: 0.45rem 0.8rem;',
      '  background-color: var(--bg-subtle);',
      '  color: var(--text-primary);',
      '  border: 1px solid var(--border-default);',
      '  border-radius: var(--radius-inner, 10px);',
      '  font-family: var(--font-body);',
      '  font-size: 0.8125rem;',
      '  font-weight: 500;',
      '  line-height: 1.2;',
      '  cursor: pointer;',
      '  transition: transform var(--motion-fast, 140ms) var(--ease-standard, cubic-bezier(0.22, 1, 0.36, 1)),',
      '              opacity var(--motion-fast, 140ms) var(--ease-standard, cubic-bezier(0.22, 1, 0.36, 1)),',
      '              border-color var(--motion-fast, 140ms) var(--ease-standard, cubic-bezier(0.22, 1, 0.36, 1));',
      '}',
      '.viz3d-btn:hover {',
      '  transform: translateY(-1px);',
      '  border-color: var(--accent-primary);',
      '}',
      '.viz3d-btn[aria-pressed="true"], .viz3d-btn.is-active {',
      '  background-color: var(--accent-primary);',
      '  color: var(--accent-primary-fg);',
      '  border-color: var(--accent-primary);',
      '  font-weight: 600;',
      '}',
      '.viz3d-btn-secondary[aria-pressed="true"], .viz3d-btn-secondary.is-active {',
      '  background-color: var(--accent-secondary);',
      '  color: var(--bg-canvas);',
      '  border-color: var(--accent-secondary);',
      '  font-weight: 600;',
      '}',
      '.viz3d-btn-compact {',
      '  padding: 0.4rem 0.65rem;',
      '  font-family: var(--font-mono);',
      '  font-size: 0.75rem;',
      '}',
      '.viz3d-inspector-shell {',
      '  display: flex;',
      '  flex-direction: column;',
      '  gap: 0.875rem;',
      '  color: var(--text-primary);',
      '}',
      '.viz3d-inspector-header {',
      '  display: flex;',
      '  flex-wrap: wrap;',
      '  align-items: flex-start;',
      '  justify-content: space-between;',
      '  gap: 0.5rem;',
      '  padding-bottom: 0.75rem;',
      '  border-bottom: 1px solid var(--border-default);',
      '}',
      '.viz3d-inspector-title {',
      '  margin: 0;',
      '  font-family: var(--font-display);',
      '  font-size: 1.125rem;',
      '  font-weight: 700;',
      '  color: var(--text-primary);',
      '}',
      '.viz3d-inspector-sub {',
      '  margin: 0.2rem 0 0 0;',
      '  font-family: var(--font-mono);',
      '  font-size: 0.75rem;',
      '  color: var(--text-muted);',
      '}',
      '.viz3d-badge {',
      '  display: inline-flex;',
      '  align-items: center;',
      '  gap: 0.35rem;',
      '  padding: 0.25rem 0.6rem;',
      '  border-radius: 999px;',
      '  font-family: var(--font-mono);',
      '  font-size: 0.72rem;',
      '  font-weight: 600;',
      '  border: 1px solid var(--border-default);',
      '  background-color: var(--bg-subtle);',
      '  color: var(--text-primary);',
      '}',
      '.viz3d-badge-emerald { border-color: var(--accent-primary); color: var(--accent-primary); }',
      '.viz3d-badge-cyan { border-color: var(--accent-secondary); color: var(--accent-secondary); }',
      '.viz3d-badge-warn { border-color: var(--status-warn, var(--accent-primary)); color: var(--status-warn, var(--accent-primary)); }',
      '.viz3d-badge-danger { border-color: var(--status-danger, var(--accent-secondary)); color: var(--status-danger, var(--accent-secondary)); }',
      '.viz3d-badge-violet { border-color: var(--status-violet, var(--accent-secondary)); color: var(--status-violet, var(--accent-secondary)); }',
      '.viz3d-kv-grid {',
      '  display: grid;',
      '  grid-template-columns: repeat(auto-fit, minmax(135px, 1fr));',
      '  gap: 0.5rem;',
      '  padding: 0.65rem 0;',
      '  border-bottom: 1px solid var(--border-default);',
      '}',
      '.viz3d-kv-item {',
      '  padding: 0.45rem 0.6rem;',
      '  background-color: var(--bg-subtle);',
      '  border-radius: var(--radius-inner, 10px);',
      '}',
      '.viz3d-kv-label {',
      '  display: block;',
      '  font-family: var(--font-mono);',
      '  font-size: 0.68rem;',
      '  text-transform: uppercase;',
      '  letter-spacing: 0.04em;',
      '  color: var(--text-muted);',
      '}',
      '.viz3d-kv-val {',
      '  display: block;',
      '  margin-top: 0.15rem;',
      '  font-family: var(--font-mono);',
      '  font-size: 0.86rem;',
      '  font-weight: 600;',
      '  font-variant-numeric: tabular-nums;',
      '  color: var(--text-primary);',
      '}',
      '.viz3d-meter-group {',
      '  display: flex;',
      '  flex-direction: column;',
      '  gap: 0.4rem;',
      '  padding-bottom: 0.65rem;',
      '  border-bottom: 1px solid var(--border-default);',
      '}',
      '.viz3d-meter-row {',
      '  display: grid;',
      '  grid-template-columns: 120px 1fr 42px;',
      '  align-items: center;',
      '  gap: 0.5rem;',
      '  font-size: 0.75rem;',
      '}',
      '.viz3d-meter-track {',
      '  height: 6px;',
      '  background-color: var(--bg-subtle);',
      '  border-radius: 999px;',
      '  overflow: hidden;',
      '}',
      '.viz3d-meter-fill {',
      '  height: 100%;',
      '  background-color: var(--accent-primary);',
      '  border-radius: 999px;',
      '}',
      '.viz3d-meter-fill-cyan { background-color: var(--accent-secondary); }',
      '.viz3d-meter-fill-violet { background-color: var(--status-violet, var(--accent-secondary)); }',
      '.viz3d-section-block {',
      '  display: flex;',
      '  flex-direction: column;',
      '  gap: 0.35rem;',
      '}',
      '.viz3d-section-heading {',
      '  font-family: var(--font-mono);',
      '  font-size: 0.72rem;',
      '  text-transform: uppercase;',
      '  letter-spacing: 0.05em;',
      '  color: var(--accent-secondary);',
      '  margin: 0;',
      '}',
      '.viz3d-body-copy {',
      '  margin: 0;',
      '  font-size: 0.875rem;',
      '  line-height: 1.55;',
      '  color: var(--text-primary);',
      '  max-width: 72ch;',
      '}',
      '.viz3d-math-band {',
      '  padding: 0.55rem 0.75rem;',
      '  background-color: var(--bg-subtle);',
      '  border-left: 2px solid var(--accent-primary);',
      '  border-radius: 0 var(--radius-inner, 10px) var(--radius-inner, 10px) 0;',
      '  font-family: var(--font-mono);',
      '  font-size: 0.78rem;',
      '  color: var(--text-primary);',
      '  overflow-x: auto;',
      '}',
      '.viz3d-pill-list {',
      '  display: flex;',
      '  flex-wrap: wrap;',
      '  gap: 0.35rem;',
      '}',
      '.viz3d-pill {',
      '  padding: 0.18rem 0.5rem;',
      '  background-color: var(--bg-subtle);',
      '  border: 1px solid var(--border-default);',
      '  border-radius: 6px;',
      '  font-family: var(--font-mono);',
      '  font-size: 0.72rem;',
      '  color: var(--text-muted);',
      '}',
      '@media (max-width: 640px) {',
      '  .viz3d-canvas-wrap, .viz3d-canvas { min-height: 360px; }',
      '  .viz3d-meter-row { grid-template-columns: 96px 1fr 36px; }',
      '}'
    ].join('\n');
    document.head.appendChild(styleEl);
  }

  /* ------------------------------------------------------------------------
   * 3. Canonical Fallback Data (Merged with window.AET.data at runtime)
   * ------------------------------------------------------------------------ */
  var FALLBACK_MODELS = [
    {
      id: 'gemini-decision-1',
      aliases: ['gemini-decision-1', 'decision-1', 'gemini_decision_1', 'gemini'],
      name: 'gemini-decision-1',
      provider: 'Google DeepMind',
      license: 'Proprietary API',
      inputCostPer1M: '$0.10',
      outputCost: '$0.00 (0 tok)',
      contextWindow: '262,144 tok',
      maxHeads: 1000,
      modalities: ['Text', 'Image', 'Audio', 'Video', 'PDF', 'CSV'],
      primitives: ['noul', 'choice', 'score'],
      medianLatencyMs: '150–250 ms',
      decisionIndex: 66.0,
      ece: '0.0250',
      cacheSupport: 'None (requires StateSlicer crop)',
      airGapSafe: false,
      roleTag: 'Wave 1 Omnimodal Sweeper & 800-Head MCTS Evaluator',
      superpower: 'Native Video + raw Audio + PDF + 262K shared-input amortization across 1,000 parallel heads at $0 output cost.',
      coords3d: { x: 68, y: 96, z: 92, radius: 19, category: 'cloud-omnimodal' }
    },
    {
      id: 'liquid-d1.2-ultra',
      aliases: ['liquid-d1.2-ultra', 'liquid-d1-2-ultra', 'd1.2-ultra', 'd1_2_ultra', 'liquid-ultra'],
      name: 'Liquid d1.2-ultra',
      provider: 'Liquid AI',
      license: 'Proprietary API',
      inputCostPer1M: '$0.042',
      outputCost: '$0.00 (0 tok)',
      contextWindow: 'High-Density Crop',
      maxHeads: 512,
      modalities: ['Text', 'Image', 'Audio'],
      primitives: ['noul', 'choice', 'multi-label', 'span', 'box', 'boxes', 'ranged-number', 'exact-value'],
      medianLatencyMs: '180–560 ms',
      decisionIndex: 75.0,
      ece: '0.0190',
      cacheSupport: 'Stateless sub-crop passes',
      airGapSafe: false,
      roleTag: 'Wave 2 Surgical Visual BBox & Typed Value Extractor',
      superpower: '#1 Decision Index (75) with spatial bounding boxes, exact-value, and ranged-number extraction at 42% Gemini cost.',
      coords3d: { x: 84, y: 88, z: 76, radius: 17, category: 'cloud-precision' }
    },
    {
      id: 'liquid-d1.2',
      aliases: ['liquid-d1.2', 'liquid-d1-2', 'd1.2', 'd1_2', 'liquid'],
      name: 'Liquid d1.2',
      provider: 'Liquid AI',
      license: 'Proprietary API',
      inputCostPer1M: '$0.020',
      outputCost: '$0.00 (0 tok)',
      contextWindow: 'Sub-Crop Window',
      maxHeads: 512,
      modalities: ['Text', 'Image', 'Audio'],
      primitives: ['noul', 'choice', 'multi-label', 'span', 'box', 'boxes', 'ranged-number', 'exact-value'],
      medianLatencyMs: '~150 ms',
      decisionIndex: 70.4,
      ece: '0.0230',
      cacheSupport: 'Stateless sub-crop passes',
      airGapSafe: false,
      roleTag: 'High-Volume Ultra-Cheap Cropped Triage',
      superpower: '1/5th Gemini price ($0.020/1M) with full structural primitives (span, box, exact-value) for rapid Wave-2 sub-crops.',
      coords3d: { x: 92, y: 82, z: 82, radius: 15, category: 'cloud-precision' }
    },
    {
      id: 'typesafe-jev-1.14',
      aliases: ['typesafe-jev-1.14', 'typesafe-jev-1-14', 'jev-1.14', 'jev_1_14', 'jev'],
      name: 'TypeSafe Jev 1.14',
      provider: 'TypeSafe AI',
      license: 'Cloud / vLLM Commercial',
      inputCostPer1M: '$0.042',
      outputCost: '$0.00 (0 tok)',
      contextWindow: '64K tok',
      maxHeads: 800,
      modalities: ['Text', 'JSON'],
      primitives: ['noul', 'choice', 'score'],
      medianLatencyMs: '150–220 ms',
      decisionIndex: 66.2,
      ece: '0.0210 (RLCD/Brier)',
      cacheSupport: 'vLLM prefix cache ready',
      airGapSafe: false,
      roleTag: 'Calibrated Text/JSON Knowledge & Schema Router',
      superpower: 'System-1 API pioneer trained with RLCD/Brier post-training for sharp calibrated epistemic text & JSON scoring.',
      coords3d: { x: 82, y: 58, z: 85, radius: 15, category: 'cloud-precision' }
    },
    {
      id: 'cloudflare-clef-flash',
      aliases: ['cloudflare-clef-flash', 'clef-flash', 'clef_flash', 'clef-9b', 'clef-flash-9b'],
      name: 'Cloudflare Clef-flash (9B)',
      provider: 'Cloudflare',
      license: 'Apache 2.0 (Open Weight)',
      inputCostPer1M: '$0.09 ($0 self-hosted)',
      outputCost: '$0.00 (0 tok)',
      contextWindow: '32K tok',
      maxHeads: 256,
      modalities: ['Text', 'JSON'],
      primitives: ['noul', 'choice', 'score'],
      medianLatencyMs: '38.8 ms',
      decisionIndex: 61.5,
      ece: '0.0290',
      cacheSupport: 'Workers AI / Local Ollama',
      airGapSafe: false,
      roleTag: 'Sub-40ms Edge Webhook & Live Stream Gate',
      superpower: 'Blistering 38.8 ms median latency with Apache 2.0 weights and RL LoRA tunability for sedimentary crystallization.',
      coords3d: { x: 74, y: 52, z: 96, radius: 15, category: 'open-edge' }
    },
    {
      id: 'cloudflare-clef-27b',
      aliases: ['cloudflare-clef-27b', 'cloudflare-clef', 'clef-27b', 'clef_27b', 'clef'],
      name: 'Cloudflare Clef (27B)',
      provider: 'Cloudflare',
      license: 'Apache 2.0 (Open Weight)',
      inputCostPer1M: '$0.24 ($0 self-hosted)',
      outputCost: '$0.00 (0 tok)',
      contextWindow: '64K tok',
      maxHeads: 512,
      modalities: ['Text', 'JSON'],
      primitives: ['noul', 'choice', 'score'],
      medianLatencyMs: '209.3 ms',
      decisionIndex: 65.8,
      ece: '0.0240',
      cacheSupport: 'Self-hosted vLLM prefix cache',
      airGapSafe: false,
      roleTag: 'Private GPU Cluster High-Precision Classifier',
      superpower: 'Open-weight 27B Jev-compatible classifier delivering frontier calibration inside private enterprise VPC clusters.',
      coords3d: { x: 46, y: 56, z: 66, radius: 15, category: 'open-edge' }
    },
    {
      id: 'local-modernbert-int8',
      aliases: ['local-modernbert-int8', 'modernbert', 'modernbert-int8', 'onnx_local', 'local_onnx', 'layaa'],
      name: 'Local ModernBERT INT8 ONNX',
      provider: 'Local Runtime (ONNX / Layaa)',
      license: 'Apache 2.0 (100% Offline)',
      inputCostPer1M: '$0.00',
      outputCost: '$0.00',
      contextWindow: '8,192 tok',
      maxHeads: 32,
      modalities: ['Text Pairs', 'AST Clauses'],
      primitives: ['noul (PAVA / Temp-Scaled logits)'],
      medianLatencyMs: '< 50 ms (CPU)',
      decisionIndex: 58.0,
      ece: '0.0310 (PAVA Isotonic)',
      cacheSupport: 'In-memory ONNX session',
      airGapSafe: true,
      roleTag: 'Mandatory Tier-1 Air-Gap Privacy Latch Driver',
      superpower: 'Zero cloud egress (cloud_egress_allowed = False) for HIPAA clinical notes, legal redlines, and .env secrets.',
      coords3d: { x: 98, y: 36, z: 72, radius: 16, category: 'local-airgap' }
    },
    {
      id: 'zerodep-driver',
      aliases: ['zerodep-driver', 'zerodep', 'zero-dep', 'zero_dep', 'zerodepdriver'],
      name: 'ZeroDepDriver',
      provider: 'QuadGate Core',
      license: 'Apache 2.0 (Pure Python Stdlib)',
      inputCostPer1M: '$0.00',
      outputCost: '$0.00',
      contextWindow: 'Unlimited local stream',
      maxHeads: 256,
      modalities: ['Text', 'AST Gists', 'File Paths'],
      primitives: ['TF-IDF + BM25 + Deterministic Heuristics'],
      medianLatencyMs: '< 5 ms',
      decisionIndex: 49.0,
      ece: '0.0480',
      cacheSupport: 'SQLite FTS5 / Trigram index',
      airGapSafe: true,
      roleTag: 'Pass-0 Fail-Safe Offline Baseline & Security Shim',
      superpower: 'Executes in < 5 ms offline with zero external packages; unbreakable fallback when networks or GPUs drop.',
      coords3d: { x: 100, y: 32, z: 90, radius: 14, category: 'local-airgap' }
    },
    {
      id: 'logprob-fallback-driver',
      aliases: ['logprob-fallback-driver', 'logprob-fallback', 'logprob_fallback', 'logprobfallbackdriver', 'logprob'],
      name: 'LogprobFallbackDriver',
      provider: 'OpenAI / Gemini Bridge',
      license: 'Adapter Bridge',
      inputCostPer1M: '$0.15–$0.30',
      outputCost: 'max_tokens=1',
      contextWindow: '128K tok',
      maxHeads: 64,
      modalities: ['Text'],
      primitives: ['Log-sum-exp softmax P(YES)'],
      medianLatencyMs: '250–600 ms',
      decisionIndex: 54.0,
      ece: '0.0450',
      cacheSupport: 'Provider prompt cache',
      airGapSafe: false,
      roleTag: 'Universal Legacy Endpoint Compatibility Bridge',
      superpower: 'Extracts calibrated P(YES) via max_tokens=1 top-logprobs when native Decision APIs are unreachable.',
      coords3d: { x: 26, y: 24, z: 30, radius: 13, category: 'fallback' }
    }
  ];

  var FALLBACK_ARBITRAGE = [
    {
      id: 'arb-omnimodal',
      workload: 'Video / Audio 256K',
      recommendedModelId: 'gemini-decision-1',
      backupModelId: 'liquid-d1.2-ultra',
      dockCoords: { x: -120, y: 92, z: 75 },
      reason: 'Only gemini-decision-1 ingests raw Video + Audio + PDF up to 262,144 tokens with 1,000 shared-input heads in 200 ms.'
    },
    {
      id: 'arb-bbox',
      workload: 'BBox / Exact Value',
      recommendedModelId: 'liquid-d1.2-ultra',
      backupModelId: 'liquid-d1.2',
      dockCoords: { x: -120, y: 60, z: 30 },
      reason: 'Liquid d1.2-ultra ranks #1 (Decision Index 75) and natively emits spatial box/boxes, span, and exact-value at $0.042/1M.'
    },
    {
      id: 'arb-edge',
      workload: 'Sub-40ms Edge',
      recommendedModelId: 'cloudflare-clef-flash',
      backupModelId: 'typesafe-jev-1.14',
      dockCoords: { x: -120, y: 15, z: 95 },
      reason: 'Cloudflare Clef-flash (9B) delivers 38.8 ms median latency for live webhook triage and RL LoRA crystallization.'
    },
    {
      id: 'arb-airgap',
      workload: 'Tier-1 Private Air-Gap',
      recommendedModelId: 'local-modernbert-int8',
      backupModelId: 'zerodep-driver',
      dockCoords: { x: -120, y: -55, z: 65 },
      reason: 'When Gate-1 latches cloud_egress_allowed = False (.env, HIPAA, legal), traffic locks to local ONNX + ZeroDepDriver at $0.00.'
    }
  ];

  var FALLBACK_AXES_NODES = [
    {
      id: 'step01-origin',
      aliases: ['step01-origin', 'origin', 'step01', 'step-0.1', 'step01origin', 'uliae-quadgate'],
      num: '0.1',
      axisId: 'origin',
      axisLabel: 'Step 0.1 Prototype Origin',
      title: 'Step 0.1 Origin: ULIAE v3.2 + QuadGate v0.1',
      impactMetric: 'Pass@1 88.6% → 100.0% · Cost -76.9% · 3.95× Speedup',
      plainSummary: 'Our proven foundation: ULIAE (80-sensor human boundary cortex) and QuadGate (4-gate agent execution cortex) proved that decoupling System-1 classification from System-2 generation slashes cost by 77% while driving task success to 99.8%–100%.',
      technicalDetail: 'Static 1-pass Semantic ADC mapping S → [0,1]^K with PAVA/Temperature calibration (ECE ≤ 0.05), Stage-2A <2ms fail-closed security, Turn-1 KV-cache preservation (93.2% hit rate), and <800ms Gate-4 Truth Oracles.',
      coords3d: { x: 0, y: 0, z: 0 }
    },
    {
      id: 'cortex-hub',
      aliases: ['cortex-hub', 'hub', 'cortex', 'cortexhub', 'cortex-tensor', 'decision-fabric', 'state-slicer', 'entropy-sieve', 'belief-graph'],
      num: 'HUB',
      axisId: 'hub',
      axisLabel: 'Cortex-Tensor v0.1 Convergence Hub',
      title: 'Cortex-Tensor v0.1 Hub (4 Merging Kernel Modules)',
      impactMetric: '680 ms 3-Wave RTE · 2,500 Distributions · $0.0063/parcel',
      plainSummary: 'The unified kernel where ULIAE and QuadGate merge into an active tomographic scanner: DecisionFabric (multi-provider driver), StateSlicer (80–95% coordinate cropper), EntropySieve + ProbeCompiler, and Persistent BeliefGraph.',
      technicalDetail: 'Unifies google-genai >= 3.2 decisions endpoint, positive-phrasing 1-p normalization, hierarchical FDR parent-child gating, <2ms Shannon/contradiction sieve, <150ms Flash abductive compiler, and decaying log-odds SQLite+NumPy state tensor.',
      coords3d: { x: 24, y: 24, z: 24 }
    },
    {
      id: 'm1',
      aliases: ['m1', '1', '01', 'axis-a-1', 'vertical-1', 'logarithmic-funnels', 'funnels'],
      num: '01',
      axisId: 'vertical',
      axisLabel: 'Axis A: Vertical (Depth & Compilation)',
      title: 'Logarithmic Epistemic Funnels',
      impactMetric: '80–95% Token Drop · ~30× Faster than Frontier CoT',
      plainSummary: 'Instead of firing thousands of blind questions or re-sending large files, each wave narrows like a microscope: Pass-0 (<4ms, $0) → Wave 1 coarse scan (180ms) → 80-token micro-compiler → Wave 2 zoomed crop (130ms).',
      technicalDetail: 'Solves the zero-context-cache trap via exponentially narrowing head budgets (150 → 30 heads) paired with StateSlicer temporal/spatial/AST coordinate cropping gated strictly by EVSI > Cost + λ·Latency.',
      coords3d: { x: 28, y: 54, z: 26 }
    },
    {
      id: 'm2',
      aliases: ['m2', '2', '02', 'axis-a-2', 'vertical-2', 'discriminative-mcts', 'mcts'],
      num: '02',
      axisId: 'vertical',
      axisLabel: 'Axis A: Vertical (Depth & Compilation)',
      title: 'Discriminative MCTS (Tree-of-Thought Without CoT)',
      impactMetric: '32 × 25 = 800 Heads in ~450 ms · < $0.002 total',
      plainSummary: 'Replaces 20-second serial reasoning chains by generating 32 short candidate plans concurrently and grading all 32 across 25 safety and quality checks inside a single 200ms Decision matrix read.',
      technicalDetail: '4–8 parallel Hydrogen/Flash-Lite workers emit 32 candidates (50–100 tok in 220ms); 1 gemini-decision-1 call evaluates M ∈ [0,1]^{32×25}; lexicographic safety mask M_{c,safe} ≥ θ_safe + Pareto utility u = M·w selects winner.',
      coords3d: { x: 32, y: 80, z: 22 }
    },
    {
      id: 'm3',
      aliases: ['m3', '3', '03', 'axis-a-3', 'vertical-3', 'sedimentary-crystallization', 'crystallization'],
      num: '03',
      axisId: 'vertical',
      axisLabel: 'Axis A: Vertical (Depth & Compilation)',
      title: 'Downward Sedimentary Crystallization',
      impactMetric: '$0.06 Frontier → $0.0005 Cloud → $0.00 <1ms Local Rule',
      plainSummary: 'Every novel ambiguity solved today becomes a cheap cloud probe tomorrow, then compiles into a local sub-40ms edge model after 500 receipts, and finally hardens into a <1ms zero-cost deterministic AST/regex rule.',
      technicalDetail: 'Automated distillation pipeline over canonical append-only crystallization JSONL receipts ({trace_id, input_sha256, wave1_entropy_heads, wave2_dynamic_probes, oracle_verdict, resolved_label}) into Clef-flash LoRA / INT8 ONNX / Pass-0.',
      coords3d: { x: 24, y: 104, z: 18 }
    },
    {
      id: 'm4',
      aliases: ['m4', '4', '04', 'axis-b-1', 'horizontal-1', 'arbitrage-fabric', 'arbitrage'],
      num: '04',
      axisId: 'horizontal',
      axisLabel: 'Axis B: Horizontal (Modalities & Markets)',
      title: 'Multi-Provider Decision Arbitrage Fabric',
      impactMetric: '50–80% Lower Classifier Spend · Zero Vendor Lock-In',
      plainSummary: 'Routes every wave to the best physical engine: Gemini Decision-1 for 256K video/audio/PDF, Liquid d1.2-ultra for #1 accuracy & visual bounding boxes at $0.042/1M, Clef-flash for 38.8ms edge, and local ONNX for air-gap.',
      technicalDetail: 'Capability-and-cost router inside DecisionFabric normalizing heterogeneous primitives (noul, choice, score, box, exact-value) behind unified PAVA calibration and automatic provider failover.',
      coords3d: { x: 56, y: 26, z: 28 }
    },
    {
      id: 'm5',
      aliases: ['m5', '5', '05', 'axis-b-2', 'horizontal-2', 'multimodal-field-ops', 'field-ops'],
      num: '05',
      axisId: 'horizontal',
      axisLabel: 'Axis B: Horizontal (Modalities & Markets)',
      title: 'Zero-Transcription Multimodal Field Ops',
      impactMetric: '|P(somatic) - P(verbal)| = 0.81 Live Delta in 200 ms',
      plainSummary: 'Scores raw voice acoustics and video posture directly without waiting for text transcripts—catching unspoken clinical distress or verifying physical warehouse photos + PDF invoices + Bulgarian voice orders in one pass.',
      technicalDetail: '750-head cross-modal sweep (250 visual + 250 raw acoustic + 250 linguistic) computing somatic-linguistic divergence online, plus ERP SAF-T/EUR compliance gated by QuadGate verify_double_entry_sum (≤ 0.0001).',
      coords3d: { x: 82, y: 30, z: 22 }
    },
    {
      id: 'm6',
      aliases: ['m6', '6', '06', 'axis-b-3', 'horizontal-3', 'cartridge-registry', 'cartridges'],
      num: '06',
      axisId: 'horizontal',
      axisLabel: 'Axis B: Horizontal (Modalities & Markets)',
      title: 'Signed, Auditable Cartridge Registry',
      impactMetric: 'Cryptographic Auditability · < 800 ms Exit Truth Oracles',
      plainSummary: 'Packages domain expertise for clinics, accounting firms, legal teams, and grain supply chains into plug-and-play signed cartridges containing calibrated sensor banks, gold test suites, and deterministic verification oracles.',
      technicalDetail: 'Immutable CartridgeSpec + calibration_gold.jsonl + deterministic Gate-4 Truth Oracles ensuring ECE ≤ 0.05 and non-compensatory lexicographic safety invariants before any regulated workflow executes.',
      coords3d: { x: 106, y: 22, z: 16 }
    },
    {
      id: 'm7',
      aliases: ['m7', '7', '07', 'axis-c-1', 'lateral-1', 'swarm-telepathy', 'telepathy'],
      num: '07',
      axisId: 'lateral',
      axisLabel: 'Axis C: Lateral (Post-Chatbot Paradigm)',
      title: 'Zero-Language Swarm Telepathy',
      impactMetric: '512-Byte State Tensors · > 95% Token Drop · 0% Injection',
      plainSummary: 'Agents stop chatting with each other in slow, expensive English paragraphs. Instead, they exchange compact 512-byte calibrated probability tensors—eliminating 95% of swarm tokens and making inter-agent prompt injection impossible.',
      technicalDetail: '128-float calibrated epistemic state packets transmitted over shared memory / BeliefGraph bus, replacing untrusted natural-language peer handoffs with bounded algebraic belief updates.',
      coords3d: { x: 26, y: 20, z: 54 }
    },
    {
      id: 'm8',
      aliases: ['m8', '8', '08', 'axis-c-2', 'lateral-2', 'reactive-software', '5hz-hud'],
      num: '08',
      axisId: 'lateral',
      axisLabel: 'Axis C: Lateral (Post-Chatbot Paradigm)',
      title: 'Generator-Free 5-Hz Reactive Software',
      impactMetric: '200–250 ms Ambient Loop · 0% Generative Hallucination',
      plainSummary: 'Software that senses and adapts 5 times per second as you type or speak—lighting up relevant [[Wiki-Links]], surfacing conflicting clauses, and reorganizing your workspace HUD without invoking a text generator.',
      technicalDetail: 'Continuous 5-Hz Decision scoring over local SQLite FTS5/trigram gists updating spatial UI state deterministically via actionability A = p_dir · (1 - p_cf) and EVSI thresholds.',
      coords3d: { x: 20, y: 34, z: 72 }
    },
    {
      id: 'm9',
      aliases: ['m9', '9', '09', 'axis-c-3', 'lateral-3', 'epistemic-search', 'interrogation-search'],
      num: '09',
      axisId: 'lateral',
      axisLabel: 'Axis C: Lateral (Post-Chatbot Paradigm)',
      title: 'Epistemic Interrogation Search (Beyond RAG)',
      impactMetric: '600 Notes Falsified in 204 ms · Causal vs. Topical Match',
      plainSummary: 'Replaces fuzzy vector similarity search: FTS5 pulls 600 candidate notes in 4 milliseconds, and a single 600-head Decision call tests which notes actually prove, contradict, or falsify your hypothesis in 200 milliseconds.',
      technicalDetail: 'Two-stage retrieval: <4ms deterministic lexical/AST pre-filter followed by 600 parallel directional entailment & causal falsification noul/score probes in one prefill pass.',
      coords3d: { x: 34, y: 16, z: 86 }
    },
    {
      id: 'm10',
      aliases: ['m10', '10', 'axis-c-4', 'lateral-4', 'persona-premortem', 'premortem'],
      num: '10',
      axisId: 'lateral',
      axisLabel: 'Axis C: Lateral (Post-Chatbot Paradigm)',
      title: 'Single-Pass 50-Persona Pre-Mortem Simulation',
      impactMetric: '50 Personas × 10 Rubrics = 500 Heads in 200 ms (< $0.003)',
      plainSummary: 'Test any pitch deck, contract, video ad, or policy draft against 50 distinct stakeholder personas across 10 failure rubrics simultaneously in 0.2 seconds for less than a third of a cent.',
      technicalDetail: 'Packs 50 parameterized stakeholder priors × 10 orthogonal objection/utility score heads into one 500-head gemini-decision-1 call over multimodal draft payloads.',
      coords3d: { x: 18, y: 28, z: 98 }
    },
    {
      id: 'm11',
      aliases: ['m11', '11', 'axis-c-5', 'lateral-5', 'organizational-radar', 'privacy-radar'],
      num: '11',
      axisId: 'lateral',
      axisLabel: 'Axis C: Lateral (Post-Chatbot Paradigm)',
      title: 'Privacy-Preserving Organizational & Relational Radar',
      impactMetric: 'Zero Raw Transcript Storage · Early Drift & Burnout Detection',
      plainSummary: 'Edge sensors discard raw words and recordings immediately, storing only anonymized 12-dimensional epistemic trajectories (D1–D12) to spot client churn, clinical decompensation, or team burnout weeks before a crisis.',
      technicalDetail: 'On-device projection into anonymized D1–D12 epistemic cartography and decaying log-odds BeliefGraph trajectories with differential privacy guarantees.',
      coords3d: { x: 28, y: 12, z: 110 }
    }
  ];

  var TOMOGRAPHY_WAVES = [
    {
      waveIdx: 0,
      id: 'wave-0',
      shortLabel: 'Wave 0: Pass-0',
      title: 'Stage 0 — Deterministic StateSlicer & Pass-0 Indexer',
      latencyReadout: '< 5 ms (vs. 20,000 ms Serial CoT)',
      costReadout: '$0.0000 (0 neural tokens)',
      headsReadout: 'Deterministic AST + Timecode + Tier-1 Air-Gap Gate',
      evsiStatus: 'Pass-0 Axiom: Never spend neural compute discovering structure deterministic parsers resolve in < 5 ms at $0.',
      plainSummary: 'Before any AI model runs, deterministic code slices the 8,000-token multimodal parcel into addressable timecodes (T_00s–T_60s), PDF page spans, and AST syntax nodes while checking if private data requires local air-gap lock.',
      technicalDetail: 'Executes <2ms Stage-2A regex/path containment, tree-sitter AST gist extraction, SQLite FTS5 trigram lookup, and initializes StateSlicer coordinate handles so subsequent waves can crop 80–95% of the payload.'
    },
    {
      waveIdx: 1,
      id: 'wave-1',
      shortLabel: 'Wave 1: 1,000 Beams',
      title: 'Stage 1 & 2 — Coarse Omnimodal Sweep + <2ms Entropy Sieve',
      latencyReadout: '~200 ms + < 2 ms Sieve',
      costReadout: '$0.0028 (8K shared + 20K probe tok)',
      headsReadout: '1,000 Parallel Orthogonal Heads (250 Visual · 250 Acoustic · 250 Linguistic · 250 Temporal)',
      evsiStatus: '70% Trivial inputs exit here (EVSI ≈ 0). High-entropy hotspots p ∈ [0.25, 0.75] & Δ_contra = 0.81 trigger Wave 2!',
      plainSummary: 'One parallel scan fires 1,000 orthogonal beams across raw video, raw voice acoustics, and text simultaneously in 0.2 seconds. The <2ms Entropy Sieve immediately spots where voice tension (0.89) contradicts calm words (0.08).',
      technicalDetail: 'Computes Shannon entropy H(p) = -p log₂ p - (1-p)log₂(1-p) and Cross-Modal Divergence Δ_contra = |P(acoustic_distress) - P(verbal_distress)| = |0.89 - 0.08| = 0.81 with hierarchical parent-child FDR control.'
    },
    {
      waveIdx: 2,
      id: 'wave-2',
      shortLabel: 'Wave 2: Crop & Compile',
      title: 'Stage 3 & 4 — Micro-LLM Probe Compiler + 5%-Crop Zoomed Laser',
      latencyReadout: '~140 ms Compiler + ~150 ms Cropped Wave 2',
      costReadout: '+$0.0023 ($0.0001 Compiler + $0.0022 Zoomed Sweep)',
      headsReadout: '8 Abductive Hypotheses → 1,000 Forensic Probes on 85%-Cropped Hotspot Slice',
      evsiStatus: 'EVSI ($0.42 risk reduction) ≫ Wave Cost ($0.0023) + λ·Latency → Cropped Zoom Fired!',
      plainSummary: 'Instead of re-sending the entire 8K file (which lacks context caching), StateSlicer crops out 85% of the calm background. A tiny fast Micro-LLM reads a 250-token anomaly digest and compiles sharp forensic probes aimed directly at the 5% hotspot.',
      technicalDetail: 'Inverts the LLM role: gemini-3.8-flash emits ≤ 80–100 output tokens (8 mutually exclusive causal hypotheses + positive noul probes with 1-p inversion) scored against the 2K cropped multimodal slice in 150 ms.'
    },
    {
      waveIdx: 3,
      id: 'wave-3',
      shortLabel: 'Wave 3: MCTS + Bayes',
      title: 'Stage 4 & 5 — 32-Branch Discriminative MCTS + Persistent BeliefGraph & Exit Oracle',
      latencyReadout: '~140 ms Matrix Eval (~680 ms cumulative vs. 20,000 ms CoT)',
      costReadout: '+$0.0012 ($0.0063 total — 10× cheaper, 30× faster)',
      headsReadout: '32 Candidates × 25 Rubrics = 800 Heads → 2,500 Total Calibrated Distributions',
      evsiStatus: 'Entropy collapsed (ECE ≤ 0.025). Lexicographic safety mask & < 800 ms Gate-4 Truth Oracle verified.',
      plainSummary: '32 candidate interventions are scored across 25 safety and quality rubrics in one matrix pass. The Persistent BeliefGraph updates its 5-Hz Bayesian memory lattice and hands a verified 2,500-point MRI state tensor to the action executor.',
      technicalDetail: 'Updates decaying log-odds tensor ℓ_t = γ ℓ_{t-1} + ln(p_t / (1 - p_t)), applies non-compensatory safety mask M_{c,safe} ≥ θ_safe, selects Pareto optimal action u = M·w, and terminates in <800ms deterministic Gate-4 Truth Oracles.'
    }
  ];

  var TOMOGRAPHY_COMPONENTS = {
    'step01-sheet': {
      title: 'Step 0.1 Limitation #1 — Flat 80-Question Static Probe Sheet',
      badge: 'Step 0.1 Static Bottleneck',
      badgeClass: 'viz3d-badge-warn',
      metrics: [
        { label: 'Probe Topology', val: '80 Fixed Static Questions' },
        { label: 'Slot Waste', val: '~80% Irrelevant on Any Input' },
        { label: 'Sensory Input', val: 'Text / Transcript Bottleneck' },
        { label: 'Adaptivity', val: '0 Dynamic Follow-Up Probes' }
      ],
      plain: 'Step 0.1 fires the exact same 80 pre-written questions whether the user is debugging Python, negotiating an invoice, or hiding emotional distress. 80% of question slots are wasted on irrelevant checks while subtle anomalies get zero zoomed resolution.',
      tech: 'Fixed static projection S → [0,1]^{80} following inputTranscription discards raw vocal jitter, shimmer, respiratory cadence, and visual micro-expressions, and cannot synthesize abductive differential hypotheses when grey-zone entropy [0.25, 0.75] spikes.'
    },
    'step01-tower': {
      title: 'Baseline Bottleneck — 20,000 ms Serial Autoregressive CoT Spire',
      badge: 'O(T) Serial Decoding Trap',
      badgeClass: 'viz3d-badge-danger',
      metrics: [
        { label: 'Wall-Clock Latency', val: '20,000 ms (2,000 tok @ 100 tok/s)' },
        { label: 'Cost per Parcel', val: '~$0.0600 (10× RTE Cost)' },
        { label: 'Calibration', val: '1 Uncalibrated Narrative Chain' },
        { label: 'Failure Mode', val: 'Token-40 Drift Rationalization' }
      ],
      plain: 'Traditional reasoning models think out loud one word at a time like a slow single-blade scalpel. Generating 2,000 tokens takes 20 full seconds, costs 6 cents, and if token #40 makes a false assumption, tokens #41 to #2,000 persuasively rationalize the hallucination.',
      tech: 'Autoregressive decoding P(w_t | S, w_{<t}) is memory-bandwidth bound at O(T) serial steps, coupling perception, policy enforcement, and prose synthesis inside a single uncalibrated trajectory with zero epistemic variance bounds.'
    },
    'rte-parcel': {
      title: 'Step 1.0 Core — 8,000-Token Omnimodal Data Parcel + StateSlicer',
      badge: 'Shared-Input Omnimodal Core',
      badgeClass: 'viz3d-badge-emerald',
      metrics: [
        { label: 'Shared Payload', val: '8,000 Tokens (Encoded Once)' },
        { label: 'Substrates', val: 'Video + Raw Audio + Text + AST' },
        { label: 'Pass-0 Slicing', val: '< 5 ms ($0.00 Coordinate Map)' },
        { label: 'Amortization', val: '1–1,000 Heads Share 1 Prefill' }
      ],
      plain: 'The 3D parcel holds raw video frames, raw audio waveforms, text documents, and code AST nodes together. Because gemini-decision-1 encodes the shared input once per pass, asking 1,000 parallel questions costs almost the same time as asking 1.',
      tech: 'StateSlicer indexes addressable coordinate spans (T_00_05s–T_55_60s, PDF Page_01–50, AST symbol byte ranges) in <5ms so Wave 2 can crop 80–95% of the parcel and bypass the zero-context-cache billing constraint.'
    },
    'rte-wave1-beams': {
      title: 'Stage 1 (Wave 1) — 1,000 Orthogonal Parallel Prefill Fan-Beams',
      badge: '200 ms · $0.0028 · ECE 0.025',
      badgeClass: 'viz3d-badge-emerald',
      metrics: [
        { label: 'Parallel Probes', val: '1,000 Isolated-Mask Heads' },
        { label: 'End-to-End Time', val: '~200 ms Constant-Time Prefill' },
        { label: 'Output Tokens', val: '0 Decoded Tokens ($0.00)' },
        { label: 'False-Positive Guard', val: 'Hierarchical Gate + BH-FDR' }
      ],
      plain: 'Like a CT scanner firing hundreds of X-ray beams at once, Wave 1 scores 1,000 independent questions across sight, sound, and text in 0.2 seconds with zero generated words.',
      tech: 'Single compute-bound prefill pass using isolated attention masks over noul, choice, and score primitives. Enforces parent-child gating (parent ≥ 0.70 before child activation) and Benjamini-Hochberg FDR to defeat 1 - (1 - 0.02)^N noise.'
    },
    'rte-hotspots': {
      title: 'Stage 2 — < 2 ms Entropy & Cross-Modal Contradiction Hotspots',
      badge: 'Δ_contra = 0.81 Anomaly Spike',
      badgeClass: 'viz3d-badge-danger',
      metrics: [
        { label: 'Sieve Latency', val: '< 2 ms (NumPy / Python)' },
        { label: 'Grey-Zone Window', val: 'p ∈ [0.25, 0.75] (H(p) → 1.0 bit)' },
        { label: 'Somatic vs. Verbal', val: '|0.89 - 0.08| = 0.81 Divergence' },
        { label: 'Fast-Path Exit', val: '~70% Clear Inputs Exit at Wave 1' }
      ],
      plain: 'Most of the data parcel is calm and clear, so the sieve ignores it. It highlights only the glowing red/amber hotspots where probabilities are uncertain (near 50/50) or where body/voice signals contradict spoken words.',
      tech: 'Isolates heads maximizing Binary Shannon Entropy H(p) = -p log₂ p - (1-p)log₂(1-p) and cross-substrate contradiction Δ_contra = |p_acoustic - p_verbal|, compressing 1,000 scores into a ≤250-token JSON anomaly digest.'
    },
    'rte-octahedron': {
      title: 'Stage 3 — Hovering Micro-LLM Abductive Probe Compiler',
      badge: '≤ 80–100 Output Tokens · ~140 ms',
      badgeClass: 'viz3d-badge-violet',
      metrics: [
        { label: 'Compiler Model', val: 'gemini-3.8-flash / Hydrogen' },
        { label: 'Input Digest', val: '≤ 250 Tokens (Hotspots Only)' },
        { label: 'Output Budget', val: '≤ 80–100 Tokens ($0.0001)' },
        { label: 'Synthesized Output', val: '8 Hypotheses + 40 Atomic Probes' }
      ],
      plain: 'Instead of letting an LLM ramble for 2,000 tokens over raw data, we invert its job: a tiny, fast micro-LLM reads only the 250-token hotspot summary and invents 8 sharp diagnostic hypotheses and exact crop coordinates.',
      tech: 'Solves Closed-World Blindness (Trap 5) by confining generative LLMs to compact abductive hypothesis synthesis, emitting structured positive-phrased noul/choice/score schemas with "other" scope guards.'
    },
    'rte-crop-cone': {
      title: 'Stage 4 (Wave 2) — 5%-Crop Zoomed Tomographic Laser Cone',
      badge: '85–95% Token Crop · < 150 ms',
      badgeClass: 'viz3d-badge-cyan',
      metrics: [
        { label: 'Cropped Payload', val: '2,000 tok (down from 8,000+)' },
        { label: 'Wave 2 Latency', val: '130–160 ms Zoomed Sweep' },
        { label: 'Wave 2 Cost', val: '$0.0022 (Cache-Trap Defeated)' },
        { label: 'Control Gate', val: 'Fires iff EVSI > Cost + λ·L' }
      ],
      plain: 'The cyan laser cone zooms strictly into the 5%–15% slice where the anomaly occurred (such as seconds 15–20 of a video or one suspect AST function), scoring the newly invented forensic probes in 0.15 seconds.',
      tech: 'StateSlicer extracts the high-entropy sub-span S_crop and evaluates dynamic differential probes + pairwise tournaments, achieving high-density forensic resolution at a fraction of full-context re-ingestion cost.'
    },
    'rte-mcts-tree': {
      title: 'Mechanism 3 — 32-Branch Discriminative MCTS Value Tree',
      badge: '32 × 25 = 800 Heads · ~450 ms',
      badgeClass: 'viz3d-badge-emerald',
      metrics: [
        { label: 'Candidate Branches', val: '32 Parallel Micro-Completions' },
        { label: 'Evaluation Matrix', val: '32 × 25 = 800 Rubric Heads' },
        { label: 'Safety Invariant', val: 'Lexicographic M_{c,safe} ≥ θ' },
        { label: 'Total Cost', val: '< $0.002 (1/5th of a Cent)' }
      ],
      plain: 'Rather than hoping one reasoning chain stumbles onto the best answer, 32 candidate actions branch out in parallel and get scored across 25 safety, accuracy, and psychological criteria in one 200ms matrix read.',
      tech: 'Computes calibrated utility vector u = M·w over M ∈ [0,1]^{32×25} after applying hard non-compensatory safety mask, selecting the Pareto-optimal branch without serial token-by-token Tree-of-Thought rollout delay.'
    },
    'rte-belief-lattice': {
      title: 'Stage 5 — Outer 5-Hz Persistent BeliefGraph Geodesic Lattice',
      badge: '2,500 Distributions · 5-Hz Memory',
      badgeClass: 'viz3d-badge-cyan',
      metrics: [
        { label: 'Cumulative Yield', val: '2,500 Calibrated Distributions' },
        { label: 'Total RTE Time', val: '~680 ms (30× Faster than CoT)' },
        { label: 'Ambient Refresh', val: '5 Hz (Every 200–250 ms)' },
        { label: 'Exit Verification', val: '< 800 ms Gate-4 Truth Oracles' }
      ],
      plain: 'The outer geodesic sphere is the agent’s living 3D memory. It fuses all 2,500 probability measurements over time at 5 Hz, enabling proactive help before you even finish prompting, guarded by deterministic exit oracles.',
      tech: 'Updates persistent SQLite + NumPy Bayesian state tensor via decaying log-odds ℓ_t = γ ℓ_{t-1} + ln(p_t / (1 - p_t)) and gates autonomous execution through Actionability A = p_dir·(1 - p_cf) and Gate-4 Truth Oracles.'
    }
  };

  /* ------------------------------------------------------------------------
   * 4. Global Engine State & Shared Animation Loop
   * ------------------------------------------------------------------------ */
  var engineState = {
    initialized: false,
    reducedMotion: false,
    rafId: null,
    lastTime: 0,
    clock: 0,
    scenes: {
      models: null,
      tomography: null,
      axes: null
    }
  };

  function getCurrentLens() {
    if (typeof document !== 'undefined' && document.documentElement && document.documentElement.dataset.lens) {
      return document.documentElement.dataset.lens;
    }
    return 'balanced';
  }

  function escapeHtml(str) {
    return String(str == null ? '' : str)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function normalizeSlug(str) {
    return String(str == null ? '' : str)
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, '');
  }

  /* ------------------------------------------------------------------------
   * 5. True-3D Camera, Projection & Geometry Primitives
   * ------------------------------------------------------------------------ */
  function createCamera(opts) {
    return {
      yaw: opts.yaw || 0,
      pitch: opts.pitch || 0,
      zoom: opts.zoom || 1,
      panX: opts.panX || 0,
      panY: opts.panY || 0,
      panZ: opts.panZ || 0,
      targetYaw: opts.yaw || 0,
      targetPitch: opts.pitch || 0,
      targetZoom: opts.zoom || 1,
      targetPanX: opts.panX || 0,
      targetPanY: opts.panY || 0,
      targetPanZ: opts.panZ || 0,
      defaultYaw: opts.yaw || 0,
      defaultPitch: opts.pitch || 0,
      defaultZoom: opts.zoom || 1,
      defaultPanX: opts.panX || 0,
      defaultPanY: opts.panY || 0,
      defaultPanZ: opts.panZ || 0,
      velYaw: 0,
      velPitch: 0,
      fov: opts.fov || 520,
      camDist: opts.camDist || 460,
      autoOrbitSpeed: opts.autoOrbitSpeed || 0.08,
      isDragging: false,
      userInteractedUntil: 0
    };
  }

  function stepCamera(cam, dt, reducedMotion) {
    var lerpFactor = Math.min(1, dt * 8.5);
    if (!cam.isDragging) {
      if (!reducedMotion && Math.abs(cam.velYaw) + Math.abs(cam.velPitch) > 0.0001) {
        cam.targetYaw += cam.velYaw;
        cam.targetPitch = Math.max(-1.25, Math.min(1.25, cam.targetPitch + cam.velPitch));
        cam.velYaw *= Math.pow(0.91, dt * 60);
        cam.velPitch *= Math.pow(0.91, dt * 60);
      } else {
        cam.velYaw = 0;
        cam.velPitch = 0;
        if (!reducedMotion && engineState.clock > cam.userInteractedUntil && cam.autoOrbitSpeed) {
          cam.targetYaw += cam.autoOrbitSpeed * dt;
        }
      }
    }
    cam.targetPitch = Math.max(-1.28, Math.min(1.28, cam.targetPitch));
    cam.targetZoom = Math.max(0.52, Math.min(2.35, cam.targetZoom));

    if (reducedMotion) {
      cam.yaw = cam.targetYaw;
      cam.pitch = cam.targetPitch;
      cam.zoom = cam.targetZoom;
      cam.panX = cam.targetPanX;
      cam.panY = cam.targetPanY;
      cam.panZ = cam.targetPanZ;
      return false;
    }

    var delta =
      Math.abs(cam.targetYaw - cam.yaw) +
      Math.abs(cam.targetPitch - cam.pitch) +
      Math.abs(cam.targetZoom - cam.zoom) +
      Math.abs(cam.targetPanX - cam.panX) * 0.01 +
      Math.abs(cam.targetPanY - cam.panY) * 0.01 +
      Math.abs(cam.targetPanZ - cam.panZ) * 0.01;

    cam.yaw += (cam.targetYaw - cam.yaw) * lerpFactor;
    cam.pitch += (cam.targetPitch - cam.pitch) * lerpFactor;
    cam.zoom += (cam.targetZoom - cam.zoom) * lerpFactor;
    cam.panX += (cam.targetPanX - cam.panX) * lerpFactor;
    cam.panY += (cam.targetPanY - cam.panY) * lerpFactor;
    cam.panZ += (cam.targetPanZ - cam.panZ) * lerpFactor;

    return delta > 0.0004;
  }

  function project3D(point, cam, width, height, centerOffsetX) {
    var dx = point.x - cam.panX;
    var dy = point.y - cam.panY;
    var dz = point.z - cam.panZ;

    var cosY = Math.cos(cam.yaw);
    var sinY = Math.sin(cam.yaw);
    var x1 = dx * cosY + dz * sinY;
    var z1 = -dx * sinY + dz * cosY;
    var y1 = dy;

    var cosP = Math.cos(cam.pitch);
    var sinP = Math.sin(cam.pitch);
    var y2 = y1 * cosP - z1 * sinP;
    var z2 = y1 * sinP + z1 * cosP;
    var x2 = x1;

    var depth = cam.camDist - z2;
    var safeDepth = Math.max(25, depth);
    var adaptiveFov = cam.fov * Math.min(width, height) / 480;
    var scale = (adaptiveFov * cam.zoom) / safeDepth;
    var cx = width * 0.5 + (centerOffsetX || 0);
    var cy = height * 0.52;

    return {
      x: cx + x2 * scale,
      y: cy - y2 * scale,
      z: z2,
      depth: safeDepth,
      scale: scale,
      visible: depth > 30
    };
  }

  function evalQuadraticBezier3D(p0, p1, p2, t) {
    var u = 1 - t;
    var uu = u * u;
    var ut2 = 2 * u * t;
    var tt = t * t;
    return {
      x: uu * p0.x + ut2 * p1.x + tt * p2.x,
      y: uu * p0.y + ut2 * p1.y + tt * p2.y,
      z: uu * p0.z + ut2 * p1.z + tt * p2.z
    };
  }

  function draw3DLine(ctx, a, b, cam, w, h, strokeStyle, lineWidth, dash, offsetX) {
    var pa = project3D(a, cam, w, h, offsetX);
    var pb = project3D(b, cam, w, h, offsetX);
    if (!pa.visible || !pb.visible) {
      return;
    }
    ctx.save();
    ctx.beginPath();
    if (dash && dash.length) {
      ctx.setLineDash(dash);
    }
    ctx.strokeStyle = strokeStyle;
    ctx.lineWidth = lineWidth || 1;
    ctx.moveTo(pa.x, pa.y);
    ctx.lineTo(pb.x, pb.y);
    ctx.stroke();
    ctx.restore();
  }

  function draw3DBezierCurve(ctx, p0, p1, p2, cam, w, h, rgbColor, alpha, lineWidth, segments, offsetX) {
    var steps = segments || 22;
    ctx.save();
    ctx.beginPath();
    var started = false;
    for (var i = 0; i <= steps; i++) {
      var pt = evalQuadraticBezier3D(p0, p1, p2, i / steps);
      var proj = project3D(pt, cam, w, h, offsetX);
      if (!proj.visible) {
        continue;
      }
      if (!started) {
        ctx.moveTo(proj.x, proj.y);
        started = true;
      } else {
        ctx.lineTo(proj.x, proj.y);
      }
    }
    if (started) {
      ctx.strokeStyle = rgba(rgbColor, alpha);
      ctx.lineWidth = lineWidth || 1.6;
      ctx.stroke();
    }
    ctx.restore();
  }

  function drawShadedSphere(ctx, screenX, screenY, radius, rgbColor, isSelected, isHovered, theme, alphaScale) {
    var r = Math.max(4, radius);
    var a = typeof alphaScale === 'number' ? alphaScale : 1;
    ctx.save();

    // Outer ambient bloom
    var haloRadius = r * (isSelected ? 2.65 : isHovered ? 2.25 : 1.75);
    var haloGrad = ctx.createRadialGradient(screenX, screenY, r * 0.2, screenX, screenY, haloRadius);
    haloGrad.addColorStop(0, rgba(rgbColor, (isSelected ? 0.45 : isHovered ? 0.34 : 0.20) * a));
    haloGrad.addColorStop(0.6, rgba(rgbColor, (isSelected ? 0.16 : 0.07) * a));
    haloGrad.addColorStop(1, rgba(rgbColor, 0));
    ctx.fillStyle = haloGrad;
    ctx.beginPath();
    ctx.arc(screenX, screenY, haloRadius, 0, Math.PI * 2);
    ctx.fill();

    // 3D Lit Sphere Body
    var lightX = screenX - r * 0.34;
    var lightY = screenY - r * 0.36;
    var sphereGrad = ctx.createRadialGradient(lightX, lightY, r * 0.08, screenX, screenY, r);
    var highlightColor = mixRgb(rgbColor, theme.textPrimary, 0.65);
    var shadowColor = mixRgb(rgbColor, theme.bgCanvas, 0.62);
    sphereGrad.addColorStop(0, rgba(highlightColor, 0.98 * a));
    sphereGrad.addColorStop(0.45, rgba(rgbColor, 0.94 * a));
    sphereGrad.addColorStop(1, rgba(shadowColor, 0.96 * a));

    ctx.fillStyle = sphereGrad;
    ctx.beginPath();
    ctx.arc(screenX, screenY, r, 0, Math.PI * 2);
    ctx.fill();

    // Rim specular ring
    ctx.lineWidth = isSelected ? 2.2 : isHovered ? 1.7 : 1.0;
    ctx.strokeStyle = isSelected
      ? rgba(theme.textPrimary, 0.95 * a)
      : rgba(highlightColor, (isHovered ? 0.85 : 0.45) * a);
    ctx.stroke();

    // Selection reticle ring
    if (isSelected || isHovered) {
      ctx.beginPath();
      ctx.setLineDash([4, 3]);
      ctx.arc(screenX, screenY, r + (isSelected ? 6 : 4), 0, Math.PI * 2);
      ctx.strokeStyle = rgba(isSelected ? theme.textPrimary : rgbColor, 0.85 * a);
      ctx.lineWidth = 1.3;
      ctx.stroke();
    }

    ctx.restore();
  }

  function drawCanvasPillLabel(ctx, x, y, text, subtext, rgbAccent, isHighlighted, theme, alpha) {
    var a = typeof alpha === 'number' ? alpha : 1;
    if (a <= 0.05) {
      return;
    }
    ctx.save();
    ctx.font = (isHighlighted ? '600 11.5px ' : '500 10.5px ') + theme.fontMono;
    var mainW = ctx.measureText(text).width;
    var subW = 0;
    if (subtext) {
      ctx.font = '500 9.5px ' + theme.fontMono;
      subW = ctx.measureText(subtext).width + 8;
    }
    var padX = 7;
    var boxW = mainW + subW + padX * 2;
    var boxH = 20;
    var bx = Math.round(x - boxW * 0.5);
    var by = Math.round(y - boxH - 4);

    ctx.fillStyle = rgba(theme.bgSurface, (isHighlighted ? 0.94 : 0.82) * a);
    ctx.strokeStyle = rgba(isHighlighted ? rgbAccent : theme.borderDefault, (isHighlighted ? 0.95 : 0.7) * a);
    ctx.lineWidth = isHighlighted ? 1.4 : 1;

    ctx.beginPath();
    if (ctx.roundRect) {
      ctx.roundRect(bx, by, boxW, boxH, 5);
    } else {
      ctx.rect(bx, by, boxW, boxH);
    }
    ctx.fill();
    ctx.stroke();

    ctx.font = (isHighlighted ? '600 11px ' : '500 10.5px ') + theme.fontMono;
    ctx.fillStyle = rgba(theme.textPrimary, 0.96 * a);
    ctx.textBaseline = 'middle';
    ctx.textAlign = 'left';
    ctx.fillText(text, bx + padX, by + boxH * 0.5);

    if (subtext) {
      ctx.font = '600 9.5px ' + theme.fontMono;
      ctx.fillStyle = rgba(rgbAccent, 0.95 * a);
      ctx.fillText(subtext, bx + padX + mainW + 6, by + boxH * 0.5);
    }
    ctx.restore();
  }

  function drawCornerAxisGizmo(ctx, cam, width, height, theme, labels) {
    var gx = width - 44;
    var gy = height - 44;
    var arm = 24;
    var cosY = Math.cos(cam.yaw);
    var sinY = Math.sin(cam.yaw);
    var cosP = Math.cos(cam.pitch);
    var sinP = Math.sin(cam.pitch);

    function rotVec(vx, vy, vz) {
      var x1 = vx * cosY + vz * sinY;
      var z1 = -vx * sinY + vz * cosY;
      var y2 = vy * cosP - z1 * sinP;
      return { x: gx + x1 * arm, y: gy - y2 * arm };
    }

    var axes = [
      { v: rotVec(1, 0, 0), color: theme.accentSecondary, tag: (labels && labels.x) || 'X' },
      { v: rotVec(0, 1, 0), color: theme.accentPrimary, tag: (labels && labels.y) || 'Y' },
      { v: rotVec(0, 0, 1), color: theme.statusViolet, tag: (labels && labels.z) || 'Z' }
    ];

    ctx.save();
    ctx.fillStyle = rgba(theme.bgSurface, 0.76);
    ctx.strokeStyle = rgba(theme.borderDefault, 0.8);
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.arc(gx, gy, 33, 0, Math.PI * 2);
    ctx.fill();
    ctx.stroke();

    for (var i = 0; i < axes.length; i++) {
      var ax = axes[i];
      ctx.beginPath();
      ctx.moveTo(gx, gy);
      ctx.lineTo(ax.v.x, ax.v.y);
      ctx.strokeStyle = rgba(ax.color, 0.92);
      ctx.lineWidth = 1.8;
      ctx.stroke();

      ctx.font = '600 9.5px ' + theme.fontMono;
      ctx.fillStyle = rgba(ax.color, 0.98);
      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';
      var tx = gx + (ax.v.x - gx) * 1.28;
      var ty = gy + (ax.v.y - gy) * 1.28;
      ctx.fillText(ax.tag, tx, ty);
    }
    ctx.restore();
  }

  /* ------------------------------------------------------------------------
   * 6. Common Interactive Canvas Wiring (Drag, Wheel, Touch, Raycast, Keys)
   * ------------------------------------------------------------------------ */
  function attachCanvasInteractions(scene) {
    var canvas = scene.canvas;
    var cam = scene.camera;
    var lastX = 0;
    var lastY = 0;
    var downX = 0;
    var downY = 0;
    var activeTouchDist = 0;

    function getCanvasCoords(clientX, clientY) {
      var rect = canvas.getBoundingClientRect();
      return {
        x: clientX - rect.left,
        y: clientY - rect.top
      };
    }

    function pickTargetAt(px, py) {
      var hits = [];
      var targets = scene.pickTargets || [];
      for (var i = 0; i < targets.length; i++) {
        var t = targets[i];
        var dx = px - t.x;
        var dy = py - t.y;
        var dist = Math.sqrt(dx * dx + dy * dy);
        var hitRadius = Math.max(t.r + 7, 16);
        if (dist <= hitRadius) {
          hits.push({ target: t, dist: dist, score: dist + t.depth * 0.015 });
        }
      }
      if (!hits.length) {
        return null;
      }
      hits.sort(function (a, b) { return a.score - b.score; });
      return hits[0].target;
    }

    canvas.addEventListener('pointerdown', function (e) {
      if (e.pointerType === 'mouse' && e.button !== 0) {
        return;
      }
      cam.isDragging = true;
      cam.userInteractedUntil = engineState.clock + 8;
      scene.wheelZoomArmed = true;
      lastX = e.clientX;
      lastY = e.clientY;
      downX = e.clientX;
      downY = e.clientY;
      if (canvas.setPointerCapture) {
        try { canvas.setPointerCapture(e.pointerId); } catch (err) { /* ignore */ }
      }
      scene.needsRender = true;
    });

    canvas.addEventListener('pointermove', function (e) {
      var pt = getCanvasCoords(e.clientX, e.clientY);
      scene.pointerX = pt.x;
      scene.pointerY = pt.y;

      if (cam.isDragging) {
        var dx = e.clientX - lastX;
        var dy = e.clientY - lastY;
        lastX = e.clientX;
        lastY = e.clientY;
        var sensitivity = 0.0068;
        cam.targetYaw -= dx * sensitivity;
        cam.targetPitch = Math.max(-1.25, Math.min(1.25, cam.targetPitch + dy * sensitivity));
        cam.velYaw = -dx * sensitivity * 0.35;
        cam.velPitch = dy * sensitivity * 0.35;
        cam.userInteractedUntil = engineState.clock + 8;
        scene.needsRender = true;
        return;
      }

      var hovered = pickTargetAt(pt.x, pt.y);
      var newHoverId = hovered ? hovered.id : null;
      if (newHoverId !== scene.hoveredId) {
        scene.hoveredId = newHoverId;
        canvas.style.cursor = newHoverId ? 'pointer' : 'grab';
        scene.needsRender = true;
      }
    });

    function handlePointerEnd(e) {
      if (!cam.isDragging) {
        return;
      }
      cam.isDragging = false;
      if (canvas.releasePointerCapture && e.pointerId != null) {
        try { canvas.releasePointerCapture(e.pointerId); } catch (err) { /* ignore */ }
      }
      var moveDist = Math.hypot(e.clientX - downX, e.clientY - downY);
      if (moveDist < 7) {
        var pt = getCanvasCoords(e.clientX, e.clientY);
        var picked = pickTargetAt(pt.x, pt.y);
        if (picked && scene.onSelectTarget) {
          scene.onSelectTarget(picked.id, true);
        }
      }
      scene.needsRender = true;
    }

    canvas.addEventListener('pointerup', handlePointerEnd);
    canvas.addEventListener('pointercancel', function () {
      cam.isDragging = false;
      scene.needsRender = true;
    });

    canvas.addEventListener('pointerleave', function () {
      scene.hoveredId = null;
      scene.wheelZoomArmed = false;
      if (!cam.isDragging) {
        canvas.style.cursor = 'grab';
      }
      scene.needsRender = true;
    });

    canvas.addEventListener('wheel', function (e) {
      if (!scene.wheelZoomArmed && !e.ctrlKey && !e.metaKey && !e.shiftKey) {
        return;
      }
      e.preventDefault();
      var factor = e.deltaY > 0 ? 0.91 : 1.09;
      cam.targetZoom = Math.max(0.55, Math.min(2.3, cam.targetZoom * factor));
      cam.userInteractedUntil = engineState.clock + 8;
      scene.needsRender = true;
    }, { passive: false });

    canvas.addEventListener('touchstart', function (e) {
      if (e.touches && e.touches.length === 2) {
        var dx = e.touches[0].clientX - e.touches[1].clientX;
        var dy = e.touches[0].clientY - e.touches[1].clientY;
        activeTouchDist = Math.hypot(dx, dy);
      }
    }, { passive: true });

    canvas.addEventListener('touchmove', function (e) {
      if (e.touches && e.touches.length === 2 && activeTouchDist > 10) {
        var dx = e.touches[0].clientX - e.touches[1].clientX;
        var dy = e.touches[0].clientY - e.touches[1].clientY;
        var dist = Math.hypot(dx, dy);
        var ratio = dist / activeTouchDist;
        activeTouchDist = dist;
        cam.targetZoom = Math.max(0.55, Math.min(2.3, cam.targetZoom * ratio));
        cam.userInteractedUntil = engineState.clock + 8;
        scene.needsRender = true;
      }
    }, { passive: true });

    canvas.addEventListener('keydown', function (e) {
      var step = 0.16;
      var handled = true;
      if (e.key === 'ArrowLeft') {
        cam.targetYaw += step;
      } else if (e.key === 'ArrowRight') {
        cam.targetYaw -= step;
      } else if (e.key === 'ArrowUp') {
        cam.targetPitch = Math.min(1.25, cam.targetPitch + step * 0.8);
      } else if (e.key === 'ArrowDown') {
        cam.targetPitch = Math.max(-1.25, cam.targetPitch - step * 0.8);
      } else if (e.key === '+' || e.key === '=') {
        cam.targetZoom = Math.min(2.3, cam.targetZoom * 1.14);
      } else if (e.key === '-' || e.key === '_') {
        cam.targetZoom = Math.max(0.55, cam.targetZoom * 0.88);
      } else if (e.key === '0' || e.key === 'r' || e.key === 'R') {
        scene.resetCamera();
      } else if (e.key === '[' || e.key === ']') {
        if (scene.cycleSelection) {
          scene.cycleSelection(e.key === ']' ? 1 : -1);
        }
      } else {
        handled = false;
      }
      if (handled) {
        e.preventDefault();
        cam.userInteractedUntil = engineState.clock + 10;
        scene.needsRender = true;
      }
    });
  }

  function applyCameraAction(scene, action) {
    var cam = scene.camera;
    var step = 0.22;
    cam.userInteractedUntil = engineState.clock + 10;
    if (action === 'orbit-left') {
      cam.targetYaw += step;
    } else if (action === 'orbit-right') {
      cam.targetYaw -= step;
    } else if (action === 'orbit-up') {
      cam.targetPitch = Math.min(1.25, cam.targetPitch + step * 0.75);
    } else if (action === 'orbit-down') {
      cam.targetPitch = Math.max(-1.25, cam.targetPitch - step * 0.75);
    } else if (action === 'zoom-in') {
      cam.targetZoom = Math.min(2.3, cam.targetZoom * 1.16);
    } else if (action === 'zoom-out') {
      cam.targetZoom = Math.max(0.55, cam.targetZoom * 0.86);
    } else if (action === 'reset') {
      scene.resetCamera();
    }
    scene.needsRender = true;
  }

  function buildCameraOrbitButtonsHtml() {
    return [
      '<div class="viz3d-toolbar-row" role="group" aria-label="Accessible 3D Camera Orbit and Zoom Controls">',
      '  <span class="viz3d-toolbar-label">Camera Controls:</span>',
      '  <button type="button" class="viz3d-btn viz3d-btn-compact" data-cam-action="orbit-left" aria-label="Orbit camera left">⟲ Orbit Left</button>',
      '  <button type="button" class="viz3d-btn viz3d-btn-compact" data-cam-action="orbit-right" aria-label="Orbit camera right">⟳ Orbit Right</button>',
      '  <button type="button" class="viz3d-btn viz3d-btn-compact" data-cam-action="orbit-up" aria-label="Orbit camera up">↑ Orbit Up</button>',
      '  <button type="button" class="viz3d-btn viz3d-btn-compact" data-cam-action="orbit-down" aria-label="Orbit camera down">↓ Orbit Down</button>',
      '  <button type="button" class="viz3d-btn viz3d-btn-compact" data-cam-action="zoom-in" aria-label="Zoom camera in">＋ Zoom In</button>',
      '  <button type="button" class="viz3d-btn viz3d-btn-compact" data-cam-action="zoom-out" aria-label="Zoom camera out">－ Zoom Out</button>',
      '  <button type="button" class="viz3d-btn viz3d-btn-compact" data-cam-action="reset" aria-label="Reset 3D camera view">Reset View</button>',
      '</div>'
    ].join('\n');
  }

  function setupResponsiveCanvas(scene, containerEl, ariaLabel) {
    containerEl.innerHTML = '';
    var wrap = document.createElement('div');
    wrap.className = 'viz3d-canvas-wrap';
    var canvas = document.createElement('canvas');
    canvas.className = 'viz3d-canvas';
    canvas.setAttribute('role', 'img');
    canvas.setAttribute('tabindex', '0');
    canvas.setAttribute('aria-label', ariaLabel);
    wrap.appendChild(canvas);
    containerEl.appendChild(wrap);

    scene.container = containerEl;
    scene.wrap = wrap;
    scene.canvas = canvas;
    scene.ctx = canvas.getContext('2d');
    scene.width = 760;
    scene.height = 460;
    scene.dpr = Math.min(typeof window !== 'undefined' ? (window.devicePixelRatio || 1) : 1, 2);
    scene.isVisible = true;
    scene.needsRender = true;

    function syncSize() {
      var rect = wrap.getBoundingClientRect();
      var w = Math.max(300, Math.round(rect.width || containerEl.clientWidth || 720));
      var defaultH = (typeof window !== 'undefined' && window.innerWidth < 640) ? 370 : 460;
      var h = Math.max(340, Math.round(rect.height || containerEl.clientHeight || defaultH));
      var dpr = Math.min(typeof window !== 'undefined' ? (window.devicePixelRatio || 1) : 1, 2);
      if (Math.abs(w - scene.width) > 1 || Math.abs(h - scene.height) > 1 || dpr !== scene.dpr) {
        scene.width = w;
        scene.height = h;
        scene.dpr = dpr;
        canvas.width = Math.round(w * dpr);
        canvas.height = Math.round(h * dpr);
        scene.needsRender = true;
      }
    }

    syncSize();
    scene.syncSize = syncSize;

    if (typeof ResizeObserver !== 'undefined') {
      var ro = new ResizeObserver(function () {
        syncSize();
      });
      ro.observe(wrap);
      scene.resizeObserver = ro;
    }

    if (typeof IntersectionObserver !== 'undefined') {
      var io = new IntersectionObserver(function (entries) {
        for (var i = 0; i < entries.length; i++) {
          scene.isVisible = entries[i].isIntersecting;
          if (scene.isVisible) {
            scene.needsRender = true;
          }
        }
      }, { threshold: 0.02 });
      io.observe(wrap);
      scene.intersectionObserver = io;
    }

    attachCanvasInteractions(scene);
  }

  /* ========================================================================
   * 7. SCENE 1: #viz-models-3d — 9-Model Classifier 3D Constellation
   * ======================================================================== */
  function resolveModelsDataset() {
    var extModels = (AET.data && Array.isArray(AET.data.models) && AET.data.models.length > 0)
      ? AET.data.models
      : null;

    var usedExt = {};
    var mergedModels = [];
    for (var i = 0; i < FALLBACK_MODELS.length; i++) {
      var fb = FALLBACK_MODELS[i];
      var ext = null;
      if (extModels) {
        // Pass 1: Strict exact ID or exact alias match (prevents substring hijacking like liquid-d1.2 vs ultra)
        for (var j = 0; j < extModels.length; j++) {
          if (usedExt[j]) {
            continue;
          }
          var cand = extModels[j];
          var cId = String(cand.id || '').trim();
          var cSlug = normalizeSlug(cand.id || cand.name);
          var exactMatch = (cId === fb.id);
          if (!exactMatch) {
            for (var a = 0; a < fb.aliases.length; a++) {
              if (cSlug === normalizeSlug(fb.aliases[a])) {
                exactMatch = true;
                break;
              }
            }
          }
          if (exactMatch) {
            ext = cand;
            usedExt[j] = true;
            break;
          }
        }
        // Pass 2: Ordered index fallback only if still unmatched
        if (!ext && extModels.length === FALLBACK_MODELS.length && !usedExt[i]) {
          ext = extModels[i];
          usedExt[i] = true;
        }
      }

      var c3 = (ext && ext.coords3d) ? ext.coords3d : fb.coords3d;
      var nx = typeof c3.x === 'number' ? c3.x : fb.coords3d.x;
      var ny = typeof c3.y === 'number' ? c3.y : fb.coords3d.y;
      var nz = typeof c3.z === 'number' ? c3.z : fb.coords3d.z;

      var aliases = fb.aliases.slice();
      if (ext && ext.id && aliases.indexOf(ext.id) === -1) {
        aliases.push(ext.id);
      }
      if (ext && ext.name && aliases.indexOf(ext.name) === -1) {
        aliases.push(ext.name);
      }

      mergedModels.push({
        id: (ext && ext.id) ? ext.id : fb.id,
        canonicalId: fb.id,
        aliases: aliases,
        name: (ext && ext.name) ? ext.name : fb.name,
        provider: (ext && ext.provider) ? ext.provider : fb.provider,
        license: (ext && ext.license) ? ext.license : fb.license,
        inputCostPer1M: (ext && ext.inputCostDisplay) ? String(ext.inputCostDisplay) : ((ext && ext.inputCostPer1M != null) ? ('$' + Number(ext.inputCostPer1M).toFixed(3).replace(/0$/, '') + ' / 1M') : fb.inputCostPer1M),
        outputCost: (ext && ext.outputCost != null) ? String(ext.outputCost) : fb.outputCost,
        contextWindow: (ext && ext.contextWindow != null) ? String(ext.contextWindow) : fb.contextWindow,
        maxHeads: (ext && ext.maxHeads != null) ? ext.maxHeads : fb.maxHeads,
        modalities: (ext && Array.isArray(ext.modalities)) ? ext.modalities : fb.modalities,
        primitives: (ext && Array.isArray(ext.primitives)) ? ext.primitives : fb.primitives,
        medianLatencyMs: (ext && ext.latencyDisplay) ? String(ext.latencyDisplay) : ((ext && ext.medianLatencyMs != null) ? (String(ext.medianLatencyMs) + ' ms') : fb.medianLatencyMs),
        decisionIndex: (ext && ext.decisionIndex != null) ? ext.decisionIndex : fb.decisionIndex,
        ece: (ext && ext.ece != null) ? String(ext.ece) : fb.ece,
        cacheSupport: (ext && ext.cacheSupport != null) ? String(ext.cacheSupport) : fb.cacheSupport,
        airGapSafe: (ext && typeof ext.airGapSafe === 'boolean') ? ext.airGapSafe : fb.airGapSafe,
        roleTag: (ext && ext.roleTag) ? ext.roleTag : fb.roleTag,
        superpower: (ext && ext.superpower) ? ext.superpower : fb.superpower,
        coords3d: {
          x: nx,
          y: ny,
          z: nz,
          radius: (c3 && typeof c3.radius === 'number') ? c3.radius : fb.coords3d.radius,
          category: (c3 && c3.category) ? c3.category : fb.coords3d.category
        },
        worldPos: {
          x: (nx - 50) * 2.1,
          y: (ny - 50) * 1.9,
          z: (nz - 50) * 2.1
        }
      });
    }

    var extArb = (AET.data && Array.isArray(AET.data.workloadArbitrage) && AET.data.workloadArbitrage.length > 0)
      ? AET.data.workloadArbitrage
      : null;

    var mergedArb = [];
    for (var k = 0; k < FALLBACK_ARBITRAGE.length; k++) {
      var fa = FALLBACK_ARBITRAGE[k];
      var ea = (extArb && extArb[k]) ? extArb[k] : null;
      mergedArb.push({
        id: (ea && ea.id) ? ea.id : fa.id,
        workload: (ea && ea.workload) ? ea.workload : fa.workload,
        shortLabel: (ea && ea.shortLabel) ? ea.shortLabel : fa.workload,
        recommendedModelId: (ea && ea.recommendedModelId) ? ea.recommendedModelId : fa.recommendedModelId,
        backupModelId: (ea && ea.backupModelId) ? ea.backupModelId : fa.backupModelId,
        dockCoords: fa.dockCoords,
        reason: (ea && ea.reason) ? ea.reason : fa.reason
      });
    }

    return { models: mergedModels, arbitrage: mergedArb };
  }

  function getModelCategoryVisual(category, theme) {
    if (category === 'cloud-omnimodal') {
      return { color: theme.accentPrimary, label: 'Cloud Omnimodal Sweeper', badgeClass: 'viz3d-badge-emerald' };
    }
    if (category === 'cloud-precision') {
      return { color: theme.accentSecondary, label: 'Cloud Precision & BBox', badgeClass: 'viz3d-badge-cyan' };
    }
    if (category === 'open-edge') {
      return { color: theme.statusViolet, label: 'Open-Weight Edge (Apache 2.0)', badgeClass: 'viz3d-badge-violet' };
    }
    if (category === 'local-airgap') {
      return { color: theme.statusWarn, label: 'Tier-1 Local Air-Gap Shielded', badgeClass: 'viz3d-badge-warn' };
    }
    return { color: theme.statusDanger, label: 'Compatibility Bridge Fallback', badgeClass: 'viz3d-badge-danger' };
  }

  function findModelInScene(scene, modelIdOrName) {
    if (!scene || !scene.models || !modelIdOrName) {
      return null;
    }
    var raw = String(modelIdOrName).trim();
    var slug = normalizeSlug(raw);
    for (var i = 0; i < scene.models.length; i++) {
      var m = scene.models[i];
      if (m.id === raw || m.canonicalId === raw) {
        return m;
      }
      for (var a = 0; a < m.aliases.length; a++) {
        if (normalizeSlug(m.aliases[a]) === slug) {
          return m;
        }
      }
    }
    for (var j = 0; j < scene.models.length; j++) {
      var m2 = scene.models[j];
      if (normalizeSlug(m2.id).indexOf(slug) !== -1 ||
          normalizeSlug(m2.name).indexOf(slug) !== -1 ||
          slug.indexOf(normalizeSlug(m2.canonicalId)) !== -1) {
        return m2;
      }
    }
    return null;
  }

  function initModels3DScene() {
    var containerEl = document.getElementById('viz-models-3d');
    var controlsEl = document.getElementById('viz-models-controls');
    var inspectorEl = document.getElementById('viz-models-inspector');
    if (!containerEl) {
      return null;
    }

    var dataset = resolveModelsDataset();
    var scene = {
      id: 'models',
      models: dataset.models,
      arbitrage: dataset.arbitrage,
      selectedId: dataset.models[0].id,
      hoveredId: null,
      activePreset: 'overview',
      pickTargets: [],
      camera: createCamera({
        yaw: -0.62,
        pitch: 0.34,
        zoom: 1.0,
        panX: 0,
        panY: 0,
        panZ: 0,
        fov: 530,
        camDist: 470,
        autoOrbitSpeed: 0.065
      })
    };

    setupResponsiveCanvas(
      scene,
      containerEl,
      'Interactive 3D Constellation of 9 Classifier Decision Models across Economic Efficiency, Modality Breadth, and Speed/Head Capacity'
    );

    scene.presets = {
      'overview': { yaw: -0.62, pitch: 0.34, zoom: 1.0, panX: 0, panY: 0, panZ: 0 },
      'cost-speed': { yaw: -0.18, pitch: 1.02, zoom: 0.94, panX: 0, panY: 0, panZ: 0 },
      'multimodal-peak': { yaw: -0.45, pitch: 0.24, zoom: 1.42, panX: 52, panY: 75, panZ: 68 },
      'airgap-shield': { yaw: -0.88, pitch: 0.28, zoom: 1.45, panX: 96, panY: -32, panZ: 62 }
    };

    scene.applyPreset = function (presetKey) {
      var p = scene.presets[presetKey] || scene.presets.overview;
      scene.activePreset = presetKey;
      scene.camera.targetYaw = p.yaw;
      scene.camera.targetPitch = p.pitch;
      scene.camera.targetZoom = p.zoom;
      scene.camera.targetPanX = p.panX;
      scene.camera.targetPanY = p.panY;
      scene.camera.targetPanZ = p.panZ;
      scene.camera.userInteractedUntil = engineState.clock + 8;
      scene.syncControlsState();
      scene.needsRender = true;
    };

    scene.resetCamera = function () {
      scene.applyPreset('overview');
    };

    scene.onSelectTarget = function (targetId, flyTo) {
      var m = findModelInScene(scene, targetId);
      if (!m) {
        return;
      }
      scene.selectedId = m.id;
      if (flyTo) {
        scene.activePreset = 'custom';
        scene.camera.targetPanX = m.worldPos.x * 0.65;
        scene.camera.targetPanY = m.worldPos.y * 0.65;
        scene.camera.targetPanZ = m.worldPos.z * 0.65;
        scene.camera.targetZoom = 1.36;
        scene.camera.userInteractedUntil = engineState.clock + 10;
      }
      scene.syncControlsState();
      scene.renderInspector();
      scene.needsRender = true;
    };

    scene.cycleSelection = function (dir) {
      var idx = 0;
      for (var i = 0; i < scene.models.length; i++) {
        if (scene.models[i].id === scene.selectedId) {
          idx = i;
          break;
        }
      }
      var nextIdx = (idx + dir + scene.models.length) % scene.models.length;
      scene.onSelectTarget(scene.models[nextIdx].id, true);
    };

    scene.renderControls = function () {
      if (!controlsEl) {
        return;
      }
      var modelButtons = [];
      for (var i = 0; i < scene.models.length; i++) {
        var m = scene.models[i];
        var isSel = m.id === scene.selectedId;
        var shieldIcon = m.airGapSafe ? '🛡 ' : '';
        modelButtons.push(
          '<button type="button" class="viz3d-btn viz3d-btn-compact' + (isSel ? ' is-active' : '') + '" ' +
          'data-model-id="' + escapeHtml(m.id) + '" aria-pressed="' + (isSel ? 'true' : 'false') + '">' +
          shieldIcon + escapeHtml(m.name) + '</button>'
        );
      }

      controlsEl.innerHTML = [
        '<div class="viz3d-controls-shell">',
        '  <div class="viz3d-toolbar-row" role="group" aria-label="3D Constellation Camera Presets">',
        '    <span class="viz3d-toolbar-label">View Presets:</span>',
        '    <button type="button" class="viz3d-btn" data-preset="overview" aria-pressed="true">Overview</button>',
        '    <button type="button" class="viz3d-btn" data-preset="cost-speed" aria-pressed="false">Cost vs Speed</button>',
        '    <button type="button" class="viz3d-btn" data-preset="multimodal-peak" aria-pressed="false">Multimodal Peak</button>',
        '    <button type="button" class="viz3d-btn" data-preset="airgap-shield" aria-pressed="false">Air-Gap Shield</button>',
        '    <button type="button" class="viz3d-btn" data-preset="reset" aria-pressed="false">Reset</button>',
        '  </div>',
        buildCameraOrbitButtonsHtml(),
        '  <div class="viz3d-toolbar-row" role="group" aria-label="Direct 3D Model Focus Selector">',
        '    <span class="viz3d-toolbar-label">Fly-To Model:</span>',
        modelButtons.join('\n'),
        '  </div>',
        '</div>'
      ].join('\n');

      controlsEl.addEventListener('click', function (e) {
        var btn = e.target.closest('button');
        if (!btn) {
          return;
        }
        if (btn.hasAttribute('data-preset')) {
          var pKey = btn.getAttribute('data-preset');
          if (pKey === 'reset') {
            scene.resetCamera();
          } else {
            scene.applyPreset(pKey);
          }
          return;
        }
        if (btn.hasAttribute('data-cam-action')) {
          applyCameraAction(scene, btn.getAttribute('data-cam-action'));
          return;
        }
        if (btn.hasAttribute('data-model-id')) {
          scene.onSelectTarget(btn.getAttribute('data-model-id'), true);
        }
      });
    };

    scene.syncControlsState = function () {
      if (!controlsEl) {
        return;
      }
      var presetBtns = controlsEl.querySelectorAll('button[data-preset]');
      for (var i = 0; i < presetBtns.length; i++) {
        var b = presetBtns[i];
        var key = b.getAttribute('data-preset');
        var active = (key === scene.activePreset);
        b.setAttribute('aria-pressed', active ? 'true' : 'false');
        b.classList.toggle('is-active', active);
      }
      var modelBtns = controlsEl.querySelectorAll('button[data-model-id]');
      for (var j = 0; j < modelBtns.length; j++) {
        var mb = modelBtns[j];
        var mActive = (mb.getAttribute('data-model-id') === scene.selectedId);
        mb.setAttribute('aria-pressed', mActive ? 'true' : 'false');
        mb.classList.toggle('is-active', mActive);
      }
    };

    scene.renderInspector = function () {
      if (!inspectorEl) {
        return;
      }
      inspectorEl.setAttribute('aria-live', 'polite');
      var theme = readThemeTokens();
      var m = findModelInScene(scene, scene.selectedId) || scene.models[0];
      var catVis = getModelCategoryVisual(m.coords3d.category, theme);
      var lens = getCurrentLens();

      // Find connected arbitrage routes
      var matchingRoutes = [];
      for (var i = 0; i < scene.arbitrage.length; i++) {
        var arb = scene.arbitrage[i];
        var rec = findModelInScene(scene, arb.recommendedModelId);
        var bak = findModelInScene(scene, arb.backupModelId);
        if ((rec && rec.id === m.id) || (bak && bak.id === m.id)) {
          var roleType = (rec && rec.id === m.id) ? 'Primary Arbitrage Target' : 'Failover Backup Target';
          matchingRoutes.push({ workload: arb.workload, roleType: roleType, reason: arb.reason });
        }
      }

      var modalitiesPills = (m.modalities || []).map(function (mod) {
        return '<span class="viz3d-pill">' + escapeHtml(mod) + '</span>';
      }).join('');

      var primitivesPills = (m.primitives || []).map(function (prim) {
        return '<span class="viz3d-pill">' + escapeHtml(prim) + '</span>';
      }).join('');

      var routeHtml = '';
      if (matchingRoutes.length > 0) {
        var r0 = matchingRoutes[0];
        routeHtml = [
          '<div class="viz3d-section-block">',
          '  <h4 class="viz3d-section-heading">Active 3D Arbitrage Route · ' + escapeHtml(r0.roleType) + '</h4>',
          '  <div class="viz3d-math-band">',
          '    <strong>' + escapeHtml(r0.workload) + ' → ' + escapeHtml(m.name) + ':</strong> ' + escapeHtml(r0.reason),
          '  </div>',
          '</div>'
        ].join('\n');
      }

      var shieldHtml = m.airGapSafe
        ? '<span class="viz3d-badge viz3d-badge-warn">🛡 Tier-1 Air-Gap Shield (cloud_egress_allowed = False)</span>'
        : '<span class="viz3d-badge ' + catVis.badgeClass + '">' + escapeHtml(catVis.label) + '</span>';

      var mathSection = (lens === 'intuitive') ? '' : [
        '<div class="viz3d-section-block">',
        '  <h4 class="viz3d-section-heading">Calibration & Caching Physics</h4>',
        '  <div class="viz3d-math-band">',
        '    ECE: ' + escapeHtml(m.ece) + ' · Decision Index: ' + escapeHtml(m.decisionIndex) +
        ' · Cache/Session: ' + escapeHtml(m.cacheSupport),
        '  </div>',
        '</div>'
      ].join('\n');

      inspectorEl.innerHTML = [
        '<div class="viz3d-inspector-shell">',
        '  <div class="viz3d-inspector-header">',
        '    <div>',
        '      <h3 class="viz3d-inspector-title">' + escapeHtml(m.name) + '</h3>',
        '      <p class="viz3d-inspector-sub">' + escapeHtml(m.provider) + ' · ' + escapeHtml(m.license) + '</p>',
        '    </div>',
        shieldHtml,
        '  </div>',
        '  <div class="viz3d-kv-grid">',
        '    <div class="viz3d-kv-item"><span class="viz3d-kv-label">Input Cost / 1M</span><span class="viz3d-kv-val tabular-nums">' + escapeHtml(m.inputCostPer1M) + '</span></div>',
        '    <div class="viz3d-kv-item"><span class="viz3d-kv-label">Output Cost</span><span class="viz3d-kv-val tabular-nums">' + escapeHtml(m.outputCost) + '</span></div>',
        '    <div class="viz3d-kv-item"><span class="viz3d-kv-label">Median Latency</span><span class="viz3d-kv-val tabular-nums">' + escapeHtml(m.medianLatencyMs) + '</span></div>',
        '    <div class="viz3d-kv-item"><span class="viz3d-kv-label">Context / Heads</span><span class="viz3d-kv-val tabular-nums">' + escapeHtml(m.contextWindow) + ' / ' + escapeHtml(m.maxHeads) + 'h</span></div>',
        '  </div>',
        '  <div class="viz3d-meter-group" aria-label="3D Coordinate Scores">',
        '    <div class="viz3d-meter-row"><span>X · Cost Efficiency</span><div class="viz3d-meter-track"><div class="viz3d-meter-fill viz3d-meter-fill-cyan" style="width:' + Math.round(m.coords3d.x) + '%"></div></div><span class="tabular-nums">' + Math.round(m.coords3d.x) + '</span></div>',
        '    <div class="viz3d-meter-row"><span>Y · Modality Breadth</span><div class="viz3d-meter-track"><div class="viz3d-meter-fill" style="width:' + Math.round(m.coords3d.y) + '%"></div></div><span class="tabular-nums">' + Math.round(m.coords3d.y) + '</span></div>',
        '    <div class="viz3d-meter-row"><span>Z · Speed & Heads</span><div class="viz3d-meter-track"><div class="viz3d-meter-fill viz3d-meter-fill-violet" style="width:' + Math.round(m.coords3d.z) + '%"></div></div><span class="tabular-nums">' + Math.round(m.coords3d.z) + '</span></div>',
        '  </div>',
        '  <div class="viz3d-section-block">',
        '    <h4 class="viz3d-section-heading">Optimal Architectural Role · ' + escapeHtml(m.roleTag) + '</h4>',
        '    <p class="viz3d-body-copy">' + escapeHtml(m.superpower) + '</p>',
        '  </div>',
        mathSection,
        routeHtml,
        '  <div class="viz3d-section-block">',
        '    <h4 class="viz3d-section-heading">Supported Modalities & Typed Primitives</h4>',
        '    <div class="viz3d-pill-list">' + modalitiesPills + primitivesPills + '</div>',
        '  </div>',
        '</div>'
      ].join('\n');
    };

    scene.renderFrame = function () {
      var ctx = scene.ctx;
      var w = scene.width;
      var h = scene.height;
      var dpr = scene.dpr;
      var cam = scene.camera;
      var theme = readThemeTokens();

      ctx.save();
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

      // Background obsidian depth gradient
      var bgGrad = ctx.createRadialGradient(w * 0.5, h * 0.45, 20, w * 0.5, h * 0.5, Math.max(w, h) * 0.75);
      bgGrad.addColorStop(0, rgba(theme.bgSurface, 1));
      bgGrad.addColorStop(1, rgba(theme.bgCanvas, 1));
      ctx.fillStyle = bgGrad;
      ctx.fillRect(0, 0, w, h);

      var boxLim = 105;
      var floorY = -98;

      // 3D Floor Coordinate Grid
      for (var g = -boxLim; g <= boxLim; g += 35) {
        var isCenter = (g === 0);
        var lineCol = rgba(theme.borderDefault, isCenter ? 0.65 : 0.35);
        draw3DLine(ctx, { x: g, y: floorY, z: -boxLim }, { x: g, y: floorY, z: boxLim }, cam, w, h, lineCol, isCenter ? 1.3 : 0.9);
        draw3DLine(ctx, { x: -boxLim, y: floorY, z: g }, { x: boxLim, y: floorY, z: g }, cam, w, h, lineCol, isCenter ? 1.3 : 0.9);
      }

      // 3D Bounding Cube Frame & Axis Vectors
      draw3DLine(ctx, { x: -boxLim, y: floorY, z: -boxLim }, { x: boxLim + 18, y: floorY, z: -boxLim }, cam, w, h, rgba(theme.accentSecondary, 0.75), 1.8);
      draw3DLine(ctx, { x: -boxLim, y: floorY, z: -boxLim }, { x: -boxLim, y: boxLim + 18, z: -boxLim }, cam, w, h, rgba(theme.accentPrimary, 0.75), 1.8);
      draw3DLine(ctx, { x: -boxLim, y: floorY, z: -boxLim }, { x: -boxLim, y: floorY, z: boxLim + 18 }, cam, w, h, rgba(theme.statusViolet, 0.75), 1.8);

      // Axis endpoint labels in 3D space
      var axX = project3D({ x: boxLim + 26, y: floorY, z: -boxLim }, cam, w, h);
      var axY = project3D({ x: -boxLim, y: boxLim + 24, z: -boxLim }, cam, w, h);
      var axZ = project3D({ x: -boxLim, y: floorY, z: boxLim + 26 }, cam, w, h);
      ctx.font = '600 10px ' + theme.fontMono;
      ctx.textAlign = 'center';
      if (axX.visible) {
        ctx.fillStyle = rgba(theme.accentSecondary, 0.92);
        ctx.fillText('X: EFFICIENCY ($0/1M →)', axX.x, axX.y);
      }
      if (axY.visible) {
        ctx.fillStyle = rgba(theme.accentPrimary, 0.92);
        ctx.fillText('Y: MODALITY & PRIMITIVES', axY.x, axY.y);
      }
      if (axZ.visible) {
        ctx.fillStyle = rgba(theme.statusViolet, 0.92);
        ctx.fillText('Z: SPEED & PARALLEL HEADS', axZ.x, axZ.y);
      }

      // Draw Animated 3D Quadratic Bezier Arbitrage Routing Arcs
      for (var aIdx = 0; aIdx < scene.arbitrage.length; aIdx++) {
        var arb = scene.arbitrage[aIdx];
        var targetModel = findModelInScene(scene, arb.recommendedModelId);
        if (!targetModel) {
          continue;
        }
        var p0 = arb.dockCoords;
        var p2 = targetModel.worldPos;
        var p1 = {
          x: (p0.x + p2.x) * 0.5,
          y: Math.max(p0.y, p2.y) + 52,
          z: (p0.z + p2.z) * 0.5
        };

        var isRouteHighlighted = (scene.selectedId === targetModel.id || scene.hoveredId === targetModel.id);
        var catVis = getModelCategoryVisual(targetModel.coords3d.category, theme);
        var arcAlpha = isRouteHighlighted ? 0.82 : 0.34;
        var arcWidth = isRouteHighlighted ? 2.4 : 1.3;

        draw3DBezierCurve(ctx, p0, p1, p2, cam, w, h, catVis.color, arcAlpha, arcWidth, 26);

        // Workload Origin Dock Pylon
        var pDock = project3D(p0, cam, w, h);
        if (pDock.visible) {
          ctx.beginPath();
          ctx.arc(pDock.x, pDock.y, 4.5 * pDock.scale, 0, Math.PI * 2);
          ctx.fillStyle = rgba(catVis.color, isRouteHighlighted ? 0.95 : 0.65);
          ctx.fill();
          if (isRouteHighlighted || w > 560) {
            ctx.font = '500 9.5px ' + theme.fontMono;
            ctx.fillStyle = rgba(theme.textMuted, isRouteHighlighted ? 0.96 : 0.72);
            ctx.textAlign = 'right';
            ctx.fillText('⚡ ' + (arb.shortLabel || arb.workload), pDock.x - 8, pDock.y + 3);
          }
        }

        // Animated Traveling Photon Packets along the 3D Bezier curve
        var numPackets = isRouteHighlighted ? 3 : 2;
        for (var pk = 0; pk < numPackets; pk++) {
          var speed = engineState.reducedMotion ? 0 : 0.38;
          var t = ((engineState.clock * speed) + (aIdx * 0.23) + (pk / numPackets)) % 1;
          var pt = evalQuadraticBezier3D(p0, p1, p2, t);
          var projPt = project3D(pt, cam, w, h);
          if (projPt.visible) {
            var pr = Math.max(2.5, (isRouteHighlighted ? 4.8 : 3.4) * projPt.scale);
            var pGrad = ctx.createRadialGradient(projPt.x, projPt.y, 0.5, projPt.x, projPt.y, pr * 2.2);
            pGrad.addColorStop(0, rgba(theme.textPrimary, 0.98));
            pGrad.addColorStop(0.45, rgba(catVis.color, 0.85));
            pGrad.addColorStop(1, rgba(catVis.color, 0));
            ctx.fillStyle = pGrad;
            ctx.beginPath();
            ctx.arc(projPt.x, projPt.y, pr * 2.2, 0, Math.PI * 2);
            ctx.fill();
          }
        }
      }

      // Project & depth-sort all 9 model spheres
      var projectedModels = [];
      for (var i = 0; i < scene.models.length; i++) {
        var m = scene.models[i];
        var proj = project3D(m.worldPos, cam, w, h);
        var floorProj = project3D({ x: m.worldPos.x, y: floorY, z: m.worldPos.z }, cam, w, h);
        projectedModels.push({
          model: m,
          proj: proj,
          floorProj: floorProj
        });
      }

      projectedModels.sort(function (a, b) {
        return b.proj.depth - a.proj.depth;
      });

      var newPickTargets = [];

      for (var j = 0; j < projectedModels.length; j++) {
        var item = projectedModels[j];
        var mNode = item.model;
        var p = item.proj;
        var fp = item.floorProj;
        if (!p.visible) {
          continue;
        }

        var isSel = (mNode.id === scene.selectedId);
        var isHov = (mNode.id === scene.hoveredId);
        var vis = getModelCategoryVisual(mNode.coords3d.category, theme);

        // Elevation stem & floor shadow disc
        if (fp.visible) {
          ctx.save();
          ctx.beginPath();
          ctx.setLineDash([3, 3]);
          ctx.moveTo(fp.x, fp.y);
          ctx.lineTo(p.x, p.y);
          ctx.strokeStyle = rgba(vis.color, isSel ? 0.65 : 0.26);
          ctx.lineWidth = isSel ? 1.5 : 1;
          ctx.stroke();

          ctx.beginPath();
          ctx.ellipse(fp.x, fp.y, Math.max(4, 10 * fp.scale), Math.max(2, 5 * fp.scale), 0, 0, Math.PI * 2);
          ctx.fillStyle = rgba(vis.color, isSel ? 0.35 : 0.16);
          ctx.fill();
          ctx.restore();
        }

        var screenR = Math.max(8, mNode.coords3d.radius * p.scale * 0.95);
        drawShadedSphere(ctx, p.x, p.y, screenR, vis.color, isSel, isHov, theme, 1);

        // Protective Faraday Air-Gap Shield Rings for local air-gapped drivers (onnx_local, zero_dep)
        if (mNode.airGapSafe) {
          var ringR = screenR * 1.65;
          var phase = engineState.reducedMotion ? 0.4 : engineState.clock * 1.1;
          ctx.save();
          ctx.strokeStyle = rgba(theme.statusWarn, isSel ? 0.92 : 0.68);
          ctx.lineWidth = isSel ? 1.8 : 1.25;
          ctx.setLineDash([5, 3]);
          ctx.beginPath();
          ctx.ellipse(p.x, p.y, ringR, ringR * 0.48, phase, 0, Math.PI * 2);
          ctx.stroke();

          ctx.beginPath();
          ctx.ellipse(p.x, p.y, ringR * 0.92, ringR * 0.42, -phase + 1.05, 0, Math.PI * 2);
          ctx.stroke();
          ctx.restore();
        }

        // Crisp billboard label
        var shortCost = mNode.inputCostPer1M.split(' ')[0];
        drawCanvasPillLabel(
          ctx,
          p.x,
          p.y - screenR - 4,
          mNode.name,
          shortCost,
          vis.color,
          isSel || isHov,
          theme,
          isSel || isHov ? 1 : 0.88
        );

        newPickTargets.push({
          id: mNode.id,
          x: p.x,
          y: p.y,
          r: screenR,
          depth: p.depth
        });
      }

      scene.pickTargets = newPickTargets;

      // Top-left Legend Overlay
      ctx.save();
      var legendItems = [
        { label: 'Omnimodal (256K)', color: theme.accentPrimary },
        { label: 'Precision / BBox', color: theme.accentSecondary },
        { label: 'Open Edge (Apache 2.0)', color: theme.statusViolet },
        { label: '🛡 Local Air-Gap ($0)', color: theme.statusWarn }
      ];
      var lx = 14;
      var ly = 16;
      for (var l = 0; l < legendItems.length; l++) {
        var li = legendItems[l];
        ctx.fillStyle = rgba(li.color, 0.95);
        ctx.beginPath();
        ctx.arc(lx + 6, ly + l * 18 + 5, 4.5, 0, Math.PI * 2);
        ctx.fill();
        ctx.font = '500 10.5px ' + theme.fontMono;
        ctx.fillStyle = rgba(theme.textMuted, 0.92);
        ctx.textAlign = 'left';
        ctx.textBaseline = 'middle';
        ctx.fillText(li.label, lx + 16, ly + l * 18 + 5);
      }
      ctx.restore();

      drawCornerAxisGizmo(ctx, cam, w, h, theme, { x: '$', y: 'M', z: 'Hz' });
      ctx.restore();
    };

    scene.renderControls();
    scene.syncControlsState();
    scene.renderInspector();
    return scene;
  }

  /* ========================================================================
   * 8. SCENE 2: #viz-tomography-3d — Step 0.1 vs. Step 1.0 RTE Volumetric Visualizer
   * ======================================================================== */
  function initTomography3DScene() {
    var containerEl = document.getElementById('viz-tomography-3d');
    var controlsEl = document.getElementById('viz-tomography-controls');
    var inspectorEl = document.getElementById('viz-tomography-inspector');
    if (!containerEl) {
      return null;
    }

    var scene = {
      id: 'tomography',
      mode: 'compare', // 'compare' | 'step01' | 'rte'
      waveIdx: 2,      // 0 | 1 | 2 | 3
      pulsePlaying: true,
      pulseTimer: 0,
      selectedComponentId: null,
      hoveredId: null,
      pickTargets: [],
      camera: createCamera({
        yaw: -0.36,
        pitch: 0.28,
        zoom: 1.0,
        panX: 0,
        panY: 0,
        panZ: 0,
        fov: 520,
        camDist: 470,
        autoOrbitSpeed: 0.055
      })
    };

    // Precompute geodesic vertices for Persistent BeliefGraph outer lattice
    var geoVerts = [];
    var goldenRatio = (1 + Math.sqrt(5)) / 2;
    var rawIco = [
      [-1, goldenRatio, 0], [1, goldenRatio, 0], [-1, -goldenRatio, 0], [1, -goldenRatio, 0],
      [0, -1, goldenRatio], [0, 1, goldenRatio], [0, -1, -goldenRatio], [0, 1, -goldenRatio],
      [goldenRatio, 0, -1], [goldenRatio, 0, 1], [-goldenRatio, 0, -1], [-goldenRatio, 0, 1]
    ];
    for (var iv = 0; iv < rawIco.length; iv++) {
      var v = rawIco[iv];
      var len = Math.hypot(v[0], v[1], v[2]);
      geoVerts.push({ x: v[0] / len, y: v[1] / len, z: v[2] / len });
    }
    var geoEdges = [];
    for (var a = 0; a < geoVerts.length; a++) {
      for (var b = a + 1; b < geoVerts.length; b++) {
        var d = Math.hypot(
          geoVerts[a].x - geoVerts[b].x,
          geoVerts[a].y - geoVerts[b].y,
          geoVerts[a].z - geoVerts[b].z
        );
        if (d < 1.15) {
          geoEdges.push([a, b]);
        }
      }
    }
    scene.geoVerts = geoVerts;
    scene.geoEdges = geoEdges;

    setupResponsiveCanvas(
      scene,
      containerEl,
      'Interactive 3D Volumetric Visualizer contrasting Step 0.1 Static Sheet and 20,000ms Serial CoT Tower against Step 1.0 Recursive Tomographic Engine'
    );

    scene.resetCamera = function () {
      scene.camera.targetYaw = -0.36;
      scene.camera.targetPitch = 0.28;
      scene.camera.targetZoom = 1.0;
      scene.camera.targetPanX = 0;
      scene.camera.targetPanY = 0;
      scene.camera.targetPanZ = 0;
      scene.camera.userInteractedUntil = engineState.clock + 8;
      scene.needsRender = true;
    };

    scene.setMode = function (mode) {
      var valid = (mode === 'step01' || mode === 'rte' || mode === 'compare') ? mode : 'compare';
      scene.mode = valid;
      if (valid === 'step01') {
        scene.selectedComponentId = 'step01-tower';
      } else if (valid === 'rte' && (scene.selectedComponentId === 'step01-tower' || scene.selectedComponentId === 'step01-sheet')) {
        scene.selectedComponentId = null;
      }
      scene.camera.targetPanX = 0;
      scene.camera.targetPanY = 0;
      scene.camera.targetPanZ = 0;
      scene.syncControlsState();
      scene.renderInspector();
      scene.needsRender = true;
    };

    scene.setWave = function (waveIdx) {
      var idx = Math.max(0, Math.min(3, parseInt(waveIdx, 10) || 0));
      scene.waveIdx = idx;
      scene.selectedComponentId = null;
      scene.syncControlsState();
      scene.renderInspector();
      scene.needsRender = true;
    };

    scene.onSelectTarget = function (targetId) {
      if (TOMOGRAPHY_COMPONENTS[targetId]) {
        scene.selectedComponentId = targetId;
        scene.renderInspector();
        scene.needsRender = true;
      }
    };

    var compKeys = Object.keys(TOMOGRAPHY_COMPONENTS);
    scene.cycleSelection = function (dir) {
      var currIdx = compKeys.indexOf(scene.selectedComponentId);
      var nextIdx = (currIdx + dir + compKeys.length) % compKeys.length;
      scene.onSelectTarget(compKeys[nextIdx]);
    };

    scene.renderControls = function () {
      if (!controlsEl) {
        return;
      }
      var waveButtons = [];
      for (var wIdx = 0; wIdx < TOMOGRAPHY_WAVES.length; wIdx++) {
        var wInfo = TOMOGRAPHY_WAVES[wIdx];
        var isWaveActive = (wIdx === scene.waveIdx);
        waveButtons.push(
          '<button type="button" class="viz3d-btn viz3d-btn-secondary' + (isWaveActive ? ' is-active' : '') + '" ' +
          'data-wave="' + wIdx + '" aria-pressed="' + (isWaveActive ? 'true' : 'false') + '">' +
          escapeHtml(wInfo.shortLabel) + '</button>'
        );
      }

      controlsEl.innerHTML = [
        '<div class="viz3d-controls-shell">',
        '  <div class="viz3d-toolbar-row" role="group" aria-label="Tomography Architecture Mode Switcher">',
        '    <span class="viz3d-toolbar-label">Architecture Mode:</span>',
        '    <button type="button" class="viz3d-btn is-active" data-mode="compare" aria-pressed="true">Compare Side-by-Side</button>',
        '    <button type="button" class="viz3d-btn" data-mode="step01" aria-pressed="false">Step 0.1 (Now)</button>',
        '    <button type="button" class="viz3d-btn" data-mode="rte" aria-pressed="false">Step 1.0 (RTE)</button>',
        '    <button type="button" class="viz3d-btn viz3d-btn-compact" data-action="toggle-pulse" aria-pressed="true">⏸ Pause Wave Pulse</button>',
        '  </div>',
        '  <div class="viz3d-toolbar-row" role="group" aria-label="Recursive Tomographic Engine Wave Progression">',
        '    <span class="viz3d-toolbar-label">Tomographic Wave:</span>',
        waveButtons.join('\n'),
        '  </div>',
        buildCameraOrbitButtonsHtml(),
        '</div>'
      ].join('\n');

      controlsEl.addEventListener('click', function (e) {
        var btn = e.target.closest('button');
        if (!btn) {
          return;
        }
        if (btn.hasAttribute('data-mode')) {
          scene.setMode(btn.getAttribute('data-mode'));
          return;
        }
        if (btn.hasAttribute('data-wave')) {
          scene.pulsePlaying = false;
          scene.setWave(parseInt(btn.getAttribute('data-wave'), 10));
          return;
        }
        if (btn.getAttribute('data-action') === 'toggle-pulse') {
          scene.pulsePlaying = !scene.pulsePlaying;
          scene.syncControlsState();
          scene.needsRender = true;
          return;
        }
        if (btn.hasAttribute('data-cam-action')) {
          applyCameraAction(scene, btn.getAttribute('data-cam-action'));
        }
      });
    };

    scene.syncControlsState = function () {
      if (!controlsEl) {
        return;
      }
      var modeBtns = controlsEl.querySelectorAll('button[data-mode]');
      for (var i = 0; i < modeBtns.length; i++) {
        var mb = modeBtns[i];
        var mActive = (mb.getAttribute('data-mode') === scene.mode);
        mb.setAttribute('aria-pressed', mActive ? 'true' : 'false');
        mb.classList.toggle('is-active', mActive);
      }
      var waveBtns = controlsEl.querySelectorAll('button[data-wave]');
      for (var j = 0; j < waveBtns.length; j++) {
        var wb = waveBtns[j];
        var wActive = (parseInt(wb.getAttribute('data-wave'), 10) === scene.waveIdx);
        wb.setAttribute('aria-pressed', wActive ? 'true' : 'false');
        wb.classList.toggle('is-active', wActive);
      }
      var pulseBtn = controlsEl.querySelector('button[data-action="toggle-pulse"]');
      if (pulseBtn) {
        var playing = scene.pulsePlaying && !engineState.reducedMotion;
        pulseBtn.setAttribute('aria-pressed', playing ? 'true' : 'false');
        pulseBtn.textContent = playing ? '⏸ Pause Wave Pulse' : '▶ Auto-Pulse Waves';
      }
    };

    scene.renderInspector = function () {
      if (!inspectorEl) {
        return;
      }
      inspectorEl.setAttribute('aria-live', 'polite');
      var lens = getCurrentLens();

      if (scene.selectedComponentId && TOMOGRAPHY_COMPONENTS[scene.selectedComponentId]) {
        var comp = TOMOGRAPHY_COMPONENTS[scene.selectedComponentId];
        var kvHtml = comp.metrics.map(function (m) {
          return '<div class="viz3d-kv-item"><span class="viz3d-kv-label">' + escapeHtml(m.label) +
                 '</span><span class="viz3d-kv-val tabular-nums">' + escapeHtml(m.val) + '</span></div>';
        }).join('');

        var techBlock = (lens === 'intuitive') ? '' : [
          '<div class="viz3d-section-block">',
          '  <h4 class="viz3d-section-heading">Mathematical & Systems Engineering Detail</h4>',
          '  <div class="viz3d-math-band">' + escapeHtml(comp.tech) + '</div>',
          '</div>'
        ].join('\n');

        inspectorEl.innerHTML = [
          '<div class="viz3d-inspector-shell">',
          '  <div class="viz3d-inspector-header">',
          '    <div>',
          '      <h3 class="viz3d-inspector-title">' + escapeHtml(comp.title) + '</h3>',
          '      <p class="viz3d-inspector-sub">Picked 3D Component Telemetry · Click any 3D structure or Wave button to switch</p>',
          '    </div>',
          '    <span class="viz3d-badge ' + comp.badgeClass + '">' + escapeHtml(comp.badge) + '</span>',
          '  </div>',
          '  <div class="viz3d-kv-grid">' + kvHtml + '</div>',
          '  <div class="viz3d-section-block">',
          '    <h4 class="viz3d-section-heading">Plain-English Architectural Intuition</h4>',
          '    <p class="viz3d-body-copy">' + escapeHtml(comp.plain) + '</p>',
          '  </div>',
          techBlock,
          '</div>'
        ].join('\n');
        return;
      }

      var wInfo = TOMOGRAPHY_WAVES[scene.waveIdx] || TOMOGRAPHY_WAVES[0];
      var techWaveBlock = (lens === 'intuitive') ? '' : [
        '<div class="viz3d-section-block">',
        '  <h4 class="viz3d-section-heading">Formal Tomographic Pipeline & EVSI Gate</h4>',
        '  <div class="viz3d-math-band">' + escapeHtml(wInfo.technicalDetail) + '</div>',
        '</div>'
      ].join('\n');

      inspectorEl.innerHTML = [
        '<div class="viz3d-inspector-shell">',
        '  <div class="viz3d-inspector-header">',
        '    <div>',
        '      <h3 class="viz3d-inspector-title">' + escapeHtml(wInfo.title) + '</h3>',
        '      <p class="viz3d-inspector-sub">8,000-Token Multimodal Parcel Benchmark · Mode: ' + escapeHtml(scene.mode.toUpperCase()) + '</p>',
        '    </div>',
        '    <span class="viz3d-badge viz3d-badge-emerald">' + escapeHtml(wInfo.shortLabel) + ' Active</span>',
        '  </div>',
        '  <div class="viz3d-kv-grid">',
        '    <div class="viz3d-kv-item"><span class="viz3d-kv-label">Stage Latency</span><span class="viz3d-kv-val tabular-nums">' + escapeHtml(wInfo.latencyReadout) + '</span></div>',
        '    <div class="viz3d-kv-item"><span class="viz3d-kv-label">Stage Cost</span><span class="viz3d-kv-val tabular-nums">' + escapeHtml(wInfo.costReadout) + '</span></div>',
        '    <div class="viz3d-kv-item"><span class="viz3d-kv-label">Step 0.1 CoT Baseline</span><span class="viz3d-kv-val tabular-nums">20,000 ms · $0.0600</span></div>',
        '    <div class="viz3d-kv-item"><span class="viz3d-kv-label">Step 1.0 RTE Total</span><span class="viz3d-kv-val tabular-nums">~680 ms · $0.0063 (2,500 dist)</span></div>',
        '  </div>',
        '  <div class="viz3d-section-block">',
        '    <h4 class="viz3d-section-heading">Active Probe Array · ' + escapeHtml(wInfo.headsReadout) + '</h4>',
        '    <p class="viz3d-body-copy">' + escapeHtml(wInfo.plainSummary) + '</p>',
        '  </div>',
        techWaveBlock,
        '  <div class="viz3d-section-block">',
        '    <h4 class="viz3d-section-heading">EVSI Stopping Law Telemetry</h4>',
        '    <div class="viz3d-math-band">' + escapeHtml(wInfo.evsiStatus) + '</div>',
        '  </div>',
        '</div>'
      ].join('\n');
    };

    scene.renderStep01SubScene = function (ctx, cam, w, h, centerOffsetX, theme) {
      var t = engineState.reducedMotion ? 0.5 : engineState.clock;

      // 1. Flat 2D Static 80-Question Probe Sheet at Y = -65
      var sheetY = -65;
      var cols = 10;
      var rows = 8;
      var spacingX = 13;
      var spacingZ = 13;
      var startX = -((cols - 1) * spacingX) * 0.5;
      var startZ = -((rows - 1) * spacingZ) * 0.5;

      for (var r = 0; r < rows; r++) {
        draw3DLine(
          ctx,
          { x: startX, y: sheetY, z: startZ + r * spacingZ },
          { x: -startX, y: sheetY, z: startZ + r * spacingZ },
          cam, w, h, rgba(theme.borderDefault, 0.55), 1, null, centerOffsetX
        );
      }
      for (var c = 0; c < cols; c++) {
        draw3DLine(
          ctx,
          { x: startX + c * spacingX, y: sheetY, z: startZ },
          { x: startX + c * spacingX, y: sheetY, z: -startZ },
          cam, w, h, rgba(theme.borderDefault, 0.55), 1, null, centerOffsetX
        );
      }

      // Highlight ~20% active vs ~80% wasted static probes
      for (var r2 = 0; r2 < rows; r2++) {
        for (var c2 = 0; c2 < cols; c2++) {
          var idx = r2 * cols + c2;
          var isUseful = (idx % 5 === 0);
          var pt = project3D(
            { x: startX + c2 * spacingX, y: sheetY, z: startZ + r2 * spacingZ },
            cam, w, h, centerOffsetX
          );
          if (pt.visible) {
            ctx.beginPath();
            ctx.arc(pt.x, pt.y, Math.max(1.8, 2.8 * pt.scale), 0, Math.PI * 2);
            ctx.fillStyle = isUseful ? rgba(theme.statusWarn, 0.85) : rgba(theme.textMuted, 0.25);
            ctx.fill();
          }
        }
      }

      var sheetCenter = project3D({ x: 0, y: sheetY - 12, z: 48 }, cam, w, h, centerOffsetX);
      if (sheetCenter.visible) {
        drawCanvasPillLabel(
          ctx,
          sheetCenter.x,
          sheetCenter.y + 18,
          'Flat 80-Probe Static Sheet',
          '80% Wasted',
          theme.statusWarn,
          scene.selectedComponentId === 'step01-sheet' || scene.hoveredId === 'step01-sheet',
          theme,
          0.95
        );
        scene.pickTargets.push({
          id: 'step01-sheet',
          x: sheetCenter.x,
          y: sheetCenter.y,
          r: 28,
          depth: sheetCenter.depth
        });
      }

      // 2. Tall Glowing Red/Amber Serial Autoregressive Tower (20,000 ms, sequential token drop)
      var numLayers = 22;
      var bottomY = -52;
      var topY = 92;
      var activeTokenLayer = Math.floor(((t * 1.6) % 1) * numLayers);
      var prevPt = null;

      for (var l = 0; l < numLayers; l++) {
        var frac = l / (numLayers - 1);
        var ly = bottomY + (topY - bottomY) * (1 - frac); // Drop from top to bottom sequentially
        // Introduce path-dependent drift wobble after token layer 6
        var drift = l > 6 ? Math.sin(l * 0.7) * (l - 6) * 1.15 : 0;
        var angle = l * 0.55 + t * 0.35;
        var radius = 14 + Math.abs(drift) * 0.35;
        var lx = Math.cos(angle) * radius + drift;
        var lz = Math.sin(angle) * radius;

        var pLayer = project3D({ x: lx, y: ly, z: lz }, cam, w, h, centerOffsetX);
        if (!pLayer.visible) {
          continue;
        }

        if (prevPt) {
          ctx.beginPath();
          ctx.moveTo(prevPt.x, prevPt.y);
          ctx.lineTo(pLayer.x, pLayer.y);
          ctx.strokeStyle = rgba(l > 6 ? theme.statusDanger : theme.statusWarn, 0.55);
          ctx.lineWidth = 1.6;
          ctx.stroke();
        }
        prevPt = pLayer;

        var isDroppingToken = (l === activeTokenLayer);
        var tokenColor = l > 6 ? theme.statusDanger : theme.statusWarn;
        var nodeR = Math.max(3, (isDroppingToken ? 7.5 : 4.2) * pLayer.scale);
        drawShadedSphere(
          ctx,
          pLayer.x,
          pLayer.y,
          nodeR,
          tokenColor,
          isDroppingToken || scene.selectedComponentId === 'step01-tower',
          scene.hoveredId === 'step01-tower',
          theme,
          l <= activeTokenLayer ? 0.96 : 0.42
        );
      }

      var towerTop = project3D({ x: 0, y: topY + 18, z: 0 }, cam, w, h, centerOffsetX);
      var towerMid = project3D({ x: 0, y: 20, z: 0 }, cam, w, h, centerOffsetX);
      if (towerTop.visible) {
        drawCanvasPillLabel(
          ctx,
          towerTop.x,
          towerTop.y,
          'Serial CoT Spire (20,000 ms)',
          '$0.06 · 1 Chain',
          theme.statusDanger,
          scene.selectedComponentId === 'step01-tower' || scene.hoveredId === 'step01-tower',
          theme,
          0.98
        );
      }
      if (towerMid.visible) {
        scene.pickTargets.push({
          id: 'step01-tower',
          x: towerMid.x,
          y: towerMid.y,
          r: 36,
          depth: towerMid.depth
        });
      }
    };

    scene.renderRTESubScene = function (ctx, cam, w, h, centerOffsetX, theme) {
      var t = engineState.reducedMotion ? 0.8 : engineState.clock;
      var wave = scene.waveIdx;

      // 1. Central Rotating 3D Multimodal Data Parcel (Text + Raw Audio rings + Video planes + AST nodes)
      var parcelRot = t * 0.45;
      var parcelProj = project3D({ x: 0, y: 0, z: 0 }, cam, w, h, centerOffsetX);

      // Video frame planes & Text slices inside parcel
      var sliceOffsets = [-16, 0, 16];
      for (var s = 0; s < sliceOffsets.length; s++) {
        var sz = sliceOffsets[s];
        var half = 24;
        var corners = [
          { x: -half, y: -half * 0.75, z: sz },
          { x: half, y: -half * 0.75, z: sz },
          { x: half, y: half * 0.75, z: sz },
          { x: -half, y: half * 0.75, z: sz }
        ];
        ctx.save();
        ctx.beginPath();
        for (var c = 0; c < corners.length; c++) {
          var cp = corners[c];
          var rx = cp.x * Math.cos(parcelRot) + cp.z * Math.sin(parcelRot);
          var rz = -cp.x * Math.sin(parcelRot) + cp.z * Math.cos(parcelRot);
          var pCorner = project3D({ x: rx, y: cp.y, z: rz }, cam, w, h, centerOffsetX);
          if (c === 0) {
            ctx.moveTo(pCorner.x, pCorner.y);
          } else {
            ctx.lineTo(pCorner.x, pCorner.y);
          }
        }
        ctx.closePath();
        ctx.fillStyle = rgba(theme.accentSecondary, wave >= 2 ? 0.06 : 0.12);
        ctx.strokeStyle = rgba(theme.accentSecondary, wave === 0 ? 0.85 : 0.45);
        ctx.lineWidth = wave === 0 ? 1.6 : 1.0;
        ctx.fill();
        ctx.stroke();
        ctx.restore();
      }

      // Raw Audio Waveform Rings oscillating around the parcel
      for (var ar = 0; ar < 2; ar++) {
        var ringRadius = 32 + ar * 8;
        ctx.save();
        ctx.beginPath();
        var ringSteps = 36;
        for (var rs = 0; rs <= ringSteps; rs++) {
          var ang = (rs / ringSteps) * Math.PI * 2;
          var waveAmp = Math.sin(ang * 6 + t * 5 + ar) * 3.5;
          var wx = Math.cos(ang) * ringRadius;
          var wz = Math.sin(ang) * ringRadius;
          var wy = waveAmp + (ar === 0 ? -5 : 6);
          var pRing = project3D({ x: wx, y: wy, z: wz }, cam, w, h, centerOffsetX);
          if (rs === 0) {
            ctx.moveTo(pRing.x, pRing.y);
          } else {
            ctx.lineTo(pRing.x, pRing.y);
          }
        }
        ctx.strokeStyle = rgba(theme.accentPrimary, 0.68);
        ctx.lineWidth = 1.3;
        ctx.stroke();
        ctx.restore();
      }

      // AST Graph Nodes inside the parcel
      var astCoords = [
        { x: -12, y: 10, z: -8 }, { x: 14, y: 12, z: 6 },
        { x: -8, y: -11, z: 10 }, { x: 10, y: -9, z: -11 }, { x: 0, y: 2, z: 0 }
      ];
      for (var an = 0; an < astCoords.length; an++) {
        var ac = astCoords[an];
        var pAst = project3D(ac, cam, w, h, centerOffsetX);
        if (pAst.visible) {
          if (an > 0) {
            draw3DLine(ctx, astCoords[4], ac, cam, w, h, rgba(theme.accentPrimary, 0.5), 1, null, centerOffsetX);
          }
          ctx.beginPath();
          ctx.arc(pAst.x, pAst.y, Math.max(2.2, 3.2 * pAst.scale), 0, Math.PI * 2);
          ctx.fillStyle = rgba(theme.accentPrimary, 0.9);
          ctx.fill();
        }
      }

      if (parcelProj.visible) {
        scene.pickTargets.push({
          id: 'rte-parcel',
          x: parcelProj.x,
          y: parcelProj.y,
          r: 26,
          depth: parcelProj.depth
        });
      }

      // 2. Wave 1 (wave >= 1): Orthogonal 1,000-Beam Fan Array + High-Entropy Hotspot Clusters
      if (wave >= 1) {
        var beamAlpha = (wave === 1) ? 0.72 : 0.25;
        var numBeams = 16;
        var gantryR = 76;
        for (var b = 0; b < numBeams; b++) {
          var bAng = (b / numBeams) * Math.PI * 2 + t * 0.25;
          var bx = Math.cos(bAng) * gantryR;
          var bz = Math.sin(bAng) * gantryR;
          var by = Math.sin(b * 1.7) * 26;
          var targetHotspot = { x: 9, y: 6, z: 8 };
          draw3DLine(
            ctx,
            { x: bx, y: by, z: bz },
            (b % 3 === 0) ? targetHotspot : { x: 0, y: 0, z: 0 },
            cam, w, h,
            rgba(b % 2 === 0 ? theme.accentPrimary : theme.accentSecondary, beamAlpha),
            wave === 1 ? 1.4 : 0.9,
            wave === 1 ? null : [3, 3],
            centerOffsetX
          );
        }

        var gantryHandle = project3D({ x: -66, y: -32, z: 42 }, cam, w, h, centerOffsetX);
        if (gantryHandle.visible) {
          drawCanvasPillLabel(
            ctx,
            gantryHandle.x,
            gantryHandle.y,
            'Wave 1: 1,000 Beams',
            '200 ms',
            theme.accentPrimary,
            wave === 1 || scene.selectedComponentId === 'rte-wave1-beams' || scene.hoveredId === 'rte-wave1-beams',
            theme,
            wave === 1 ? 0.98 : 0.75
          );
          scene.pickTargets.push({
            id: 'rte-wave1-beams',
            x: gantryHandle.x,
            y: gantryHandle.y - 12,
            r: 24,
            depth: gantryHandle.depth
          });
        }

        // High-Entropy Hotspot Clusters (amber/crimson Δ_contra = 0.81)
        var hotspots = [
          { x: 11, y: 7, z: 9, r: 7.5, col: theme.statusDanger },
          { x: 6, y: 3, z: 13, r: 5.5, col: theme.statusWarn },
          { x: 15, y: 10, z: 5, r: 5.0, col: theme.statusDanger }
        ];
        for (var hs = 0; hs < hotspots.length; hs++) {
          var hNode = hotspots[hs];
          var pHs = project3D(hNode, cam, w, h, centerOffsetX);
          if (pHs.visible) {
            var pulseScale = 1 + Math.sin(t * 4.5 + hs) * 0.16;
            drawShadedSphere(
              ctx,
              pHs.x,
              pHs.y,
              Math.max(4, hNode.r * pHs.scale * pulseScale),
              hNode.col,
              hs === 0 && (scene.selectedComponentId === 'rte-hotspots' || wave === 1),
              scene.hoveredId === 'rte-hotspots',
              theme,
              0.96
            );
            if (hs === 0) {
              scene.pickTargets.push({
                id: 'rte-hotspots',
                x: pHs.x,
                y: pHs.y,
                r: 18,
                depth: pHs.depth - 5
              });
            }
          }
        }
      }

      // 3. Wave 2 (wave >= 2): Hovering Micro-LLM Probe Compiler Octahedron & 5%-Crop Laser Cone
      if (wave >= 2) {
        var octCenter = { x: 8, y: 74, z: 6 };
        var octR = 14;
        var octRot = t * 1.1;
        var octTop = { x: octCenter.x, y: octCenter.y + octR * 1.25, z: octCenter.z };
        var octBot = { x: octCenter.x, y: octCenter.y - octR * 1.25, z: octCenter.z };
        var octRing = [];
        for (var oi = 0; oi < 4; oi++) {
          var oAng = octRot + (oi * Math.PI * 0.5);
          octRing.push({
            x: octCenter.x + Math.cos(oAng) * octR,
            y: octCenter.y,
            z: octCenter.z + Math.sin(oAng) * octR
          });
        }
        for (var oj = 0; oj < 4; oj++) {
          var curr = octRing[oj];
          var next = octRing[(oj + 1) % 4];
          draw3DLine(ctx, octTop, curr, cam, w, h, rgba(theme.statusViolet, 0.92), 1.7, null, centerOffsetX);
          draw3DLine(ctx, octBot, curr, cam, w, h, rgba(theme.statusViolet, 0.92), 1.7, null, centerOffsetX);
          draw3DLine(ctx, curr, next, cam, w, h, rgba(theme.accentSecondary, 0.9), 1.5, null, centerOffsetX);
        }

        // Focused Wave 2 5%-Crop Laser Cone from Octahedron down to Hotspot sub-volume
        var cropHotspot = { x: 11, y: 7, z: 9 };
        var coneR = 14;
        for (var ci = 0; ci < 8; ci++) {
          var cAng = (ci / 8) * Math.PI * 2 + t * 0.8;
          var rimPt = {
            x: cropHotspot.x + Math.cos(cAng) * coneR,
            y: cropHotspot.y + Math.sin(cAng * 2) * 4,
            z: cropHotspot.z + Math.sin(cAng) * coneR
          };
          draw3DLine(ctx, octBot, rimPt, cam, w, h, rgba(theme.accentSecondary, wave === 2 ? 0.78 : 0.35), 1.4, null, centerOffsetX);
        }

        var pOct = project3D(octTop, cam, w, h, centerOffsetX);
        if (pOct.visible) {
          drawCanvasPillLabel(
            ctx,
            pOct.x,
            pOct.y - 4,
            'Micro-LLM Probe Compiler',
            '≤100 tok',
            theme.statusViolet,
            wave === 2 || scene.selectedComponentId === 'rte-octahedron' || scene.hoveredId === 'rte-octahedron',
            theme,
            0.96
          );
          scene.pickTargets.push({
            id: 'rte-octahedron',
            x: pOct.x,
            y: pOct.y + 14,
            r: 24,
            depth: pOct.depth
          });
        }

        var pConeMid = project3D({ x: 10, y: 36, z: 8 }, cam, w, h, centerOffsetX);
        if (pConeMid.visible) {
          drawCanvasPillLabel(
            ctx,
            pConeMid.x + 54,
            pConeMid.y + 8,
            '5%-Crop Laser Cone',
            '<150 ms',
            theme.accentSecondary,
            scene.selectedComponentId === 'rte-crop-cone' || scene.hoveredId === 'rte-crop-cone',
            theme,
            wave === 2 ? 0.96 : 0.75
          );
          scene.pickTargets.push({
            id: 'rte-crop-cone',
            x: pConeMid.x,
            y: pConeMid.y,
            r: 22,
            depth: pConeMid.depth
          });
        }
      }

      // 4. Wave 3 (wave >= 3): 3D Discriminative MCTS 32-Branch Tree + Outer Persistent BeliefGraph Geodesic Lattice
      if (wave >= 3) {
        var rootPt = { x: 11, y: 7, z: 9 };
        var numL1 = 4;
        var numL2 = 8; // 4 × 8 = 32 candidate leaves
        for (var b1 = 0; b1 < numL1; b1++) {
          var a1 = -0.7 + (b1 / (numL1 - 1)) * 1.4;
          var midBranch = {
            x: 38,
            y: -15 + b1 * 14,
            z: Math.sin(a1) * 38
          };
          var isWinningGroup = (b1 === 2);
          draw3DLine(
            ctx,
            rootPt,
            midBranch,
            cam, w, h,
            rgba(isWinningGroup ? theme.accentPrimary : theme.textMuted, isWinningGroup ? 0.92 : 0.42),
            isWinningGroup ? 2.2 : 1.1,
            null,
            centerOffsetX
          );
          for (var b2 = 0; b2 < numL2; b2++) {
            var leafAngle = a1 + (b2 - 3.5) * 0.16;
            var leafPt = {
              x: 68 + (b2 % 2) * 8,
              y: midBranch.y + (b2 - 3.5) * 4.5,
              z: Math.sin(leafAngle) * 58
            };
            var isWinnerLeaf = (isWinningGroup && b2 === 4);
            draw3DLine(
              ctx,
              midBranch,
              leafPt,
              cam, w, h,
              rgba(isWinnerLeaf ? theme.accentPrimary : theme.accentSecondary, isWinnerLeaf ? 0.98 : 0.32),
              isWinnerLeaf ? 2.4 : 0.85,
              null,
              centerOffsetX
            );
            var pLeaf = project3D(leafPt, cam, w, h, centerOffsetX);
            if (pLeaf.visible && (isWinnerLeaf || b2 % 2 === 0)) {
              ctx.beginPath();
              ctx.arc(pLeaf.x, pLeaf.y, Math.max(2, (isWinnerLeaf ? 5.2 : 2.4) * pLeaf.scale), 0, Math.PI * 2);
              ctx.fillStyle = rgba(isWinnerLeaf ? theme.accentPrimary : theme.accentSecondary, isWinnerLeaf ? 0.98 : 0.55);
              ctx.fill();
            }
          }
        }

        var pMcts = project3D({ x: 64, y: -42, z: 24 }, cam, w, h, centerOffsetX);
        if (pMcts.visible) {
          drawCanvasPillLabel(
            ctx,
            pMcts.x,
            pMcts.y,
            '32-Branch Discriminative MCTS',
            '800 Heads',
            theme.accentPrimary,
            scene.selectedComponentId === 'rte-mcts-tree' || scene.hoveredId === 'rte-mcts-tree',
            theme,
            0.96
          );
          scene.pickTargets.push({
            id: 'rte-mcts-tree',
            x: pMcts.x,
            y: pMcts.y - 10,
            r: 28,
            depth: pMcts.depth
          });
        }

        // Rotating Outer Persistent BeliefGraph Geodesic Lattice
        var latRadius = 92;
        var latRot = -t * 0.22;
        var transformedVerts = [];
        for (var gv = 0; gv < scene.geoVerts.length; gv++) {
          var v0 = scene.geoVerts[gv];
          var rx2 = (v0.x * Math.cos(latRot) + v0.z * Math.sin(latRot)) * latRadius;
          var rz2 = (-v0.x * Math.sin(latRot) + v0.z * Math.cos(latRot)) * latRadius;
          var ry2 = v0.y * latRadius;
          transformedVerts.push({ x: rx2, y: ry2, z: rz2 });
        }

        for (var ge = 0; ge < scene.geoEdges.length; ge++) {
          var edge = scene.geoEdges[ge];
          draw3DLine(
            ctx,
            transformedVerts[edge[0]],
            transformedVerts[edge[1]],
            cam, w, h,
            rgba(theme.accentSecondary, 0.28),
            1.1,
            [4, 4],
            centerOffsetX
          );
        }

        for (var gvi = 0; gvi < transformedVerts.length; gvi++) {
          var pv = project3D(transformedVerts[gvi], cam, w, h, centerOffsetX);
          if (pv.visible) {
            ctx.beginPath();
            ctx.arc(pv.x, pv.y, Math.max(2.5, 3.8 * pv.scale), 0, Math.PI * 2);
            ctx.fillStyle = rgba(theme.accentPrimary, 0.78);
            ctx.fill();
          }
        }

        var pLattice = project3D({ x: -55, y: 78, z: -30 }, cam, w, h, centerOffsetX);
        if (pLattice.visible) {
          drawCanvasPillLabel(
            ctx,
            pLattice.x,
            pLattice.y,
            '5-Hz BeliefGraph Lattice',
            '2,500 Dist',
            theme.accentSecondary,
            scene.selectedComponentId === 'rte-belief-lattice' || scene.hoveredId === 'rte-belief-lattice',
            theme,
            0.94
          );
          scene.pickTargets.push({
            id: 'rte-belief-lattice',
            x: pLattice.x,
            y: pLattice.y - 10,
            r: 26,
            depth: pLattice.depth
          });
        }
      }

      // Label for the central multimodal parcel
      var pParcelLabel = project3D({ x: 0, y: -42, z: 22 }, cam, w, h, centerOffsetX);
      if (pParcelLabel.visible) {
        drawCanvasPillLabel(
          ctx,
          pParcelLabel.x,
          pParcelLabel.y + 18,
          '3D Omnimodal Parcel (8K tok)',
          wave === 0 ? 'Pass-0 <5ms' : 'Shared Input',
          theme.accentPrimary,
          scene.selectedComponentId === 'rte-parcel' || scene.hoveredId === 'rte-parcel',
          theme,
          0.95
        );
      }
    };

    scene.renderFrame = function (dt) {
      var ctx = scene.ctx;
      var w = scene.width;
      var h = scene.height;
      var dpr = scene.dpr;
      var cam = scene.camera;
      var theme = readThemeTokens();

      // Auto-advance wave pulse every 4.2 seconds when pulsePlaying is active
      if (scene.pulsePlaying && !engineState.reducedMotion && scene.mode !== 'step01') {
        scene.pulseTimer += (dt || 0.016);
        if (scene.pulseTimer > 4.2) {
          scene.pulseTimer = 0;
          scene.waveIdx = (scene.waveIdx + 1) % 4;
          scene.syncControlsState();
          if (!scene.selectedComponentId) {
            scene.renderInspector();
          }
        }
      }

      ctx.save();
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

      var bgGrad = ctx.createRadialGradient(w * 0.5, h * 0.45, 20, w * 0.5, h * 0.5, Math.max(w, h) * 0.75);
      bgGrad.addColorStop(0, rgba(theme.bgSurface, 1));
      bgGrad.addColorStop(1, rgba(theme.bgCanvas, 1));
      ctx.fillStyle = bgGrad;
      ctx.fillRect(0, 0, w, h);

      scene.pickTargets = [];

      if (scene.mode === 'compare') {
        var splitOffset = Math.min(w * 0.24, 195);

        // Vertical divider hairline
        ctx.save();
        ctx.beginPath();
        ctx.setLineDash([4, 4]);
        ctx.moveTo(w * 0.5, 16);
        ctx.lineTo(w * 0.5, h - 16);
        ctx.strokeStyle = rgba(theme.borderDefault, 0.85);
        ctx.lineWidth = 1;
        ctx.stroke();

        // Top Stage Headers
        ctx.font = '700 11px ' + theme.fontMono;
        ctx.textAlign = 'center';
        ctx.fillStyle = rgba(theme.statusDanger, 0.95);
        ctx.fillText('STEP 0.1 + SERIAL CoT (20,000 ms · $0.06)', w * 0.25, 22);
        ctx.fillStyle = rgba(theme.accentPrimary, 0.98);
        ctx.fillText('STEP 1.0 RTE TOMOGRAPHY (~680 ms · $0.0063 · 30× FASTER)', w * 0.75, 22);
        ctx.restore();

        scene.renderStep01SubScene(ctx, cam, w, h, -splitOffset, theme);
        scene.renderRTESubScene(ctx, cam, w, h, splitOffset, theme);
      } else if (scene.mode === 'step01') {
        ctx.save();
        ctx.font = '700 11.5px ' + theme.fontMono;
        ctx.textAlign = 'center';
        ctx.fillStyle = rgba(theme.statusDanger, 0.95);
        ctx.fillText('STEP 0.1 STATIC GATE + SERIAL AUTOREGRESSIVE CoT (20,000 ms · $0.06)', w * 0.5, 24);
        ctx.restore();
        scene.renderStep01SubScene(ctx, cam, w, h, 0, theme);
      } else {
        ctx.save();
        ctx.font = '700 11.5px ' + theme.fontMono;
        ctx.textAlign = 'center';
        ctx.fillStyle = rgba(theme.accentPrimary, 0.98);
        ctx.fillText('STEP 1.0 RECURSIVE TOMOGRAPHIC ENGINE (~680 ms · $0.0063 · 2,500 DISTRIBUTIONS)', w * 0.5, 24);
        ctx.restore();
        scene.renderRTESubScene(ctx, cam, w, h, 0, theme);
      }

      drawCornerAxisGizmo(ctx, cam, w, h, theme, { x: 'T', y: 'H', z: 'M' });
      ctx.restore();
    };

    scene.renderControls();
    scene.syncControlsState();
    scene.renderInspector();
    return scene;
  }

  /* ========================================================================
   * 9. SCENE 3: #viz-axes-3d — Three-Axis Evolutionary Universe
   * ======================================================================== */
  function resolveAxesDataset() {
    var nodes = [];
    var extAxesObj = (AET.data && AET.data.evolutionAxes) ? AET.data.evolutionAxes : null;

    // Build map of external milestones by index or slug
    var extMilestoneList = [];
    if (extAxesObj && Array.isArray(extAxesObj.axes)) {
      for (var a = 0; a < extAxesObj.axes.length; a++) {
        var ax = extAxesObj.axes[a];
        if (ax && Array.isArray(ax.milestones)) {
          for (var m = 0; m < ax.milestones.length; m++) {
            extMilestoneList.push({
              axisId: ax.id || '',
              axisLabel: ax.label || '',
              milestone: ax.milestones[m]
            });
          }
        }
      }
    }

    for (var i = 0; i < FALLBACK_AXES_NODES.length; i++) {
      var fb = FALLBACK_AXES_NODES[i];
      var extMatch = null;
      if (i >= 2 && extMilestoneList.length > 0) {
        var mIdx = i - 2;
        if (extMilestoneList[mIdx]) {
          extMatch = extMilestoneList[mIdx];
        }
      }

      var em = extMatch ? extMatch.milestone : null;
      var c3 = (em && em.coords3d && typeof em.coords3d.x === 'number') ? em.coords3d : fb.coords3d;
      var aliases = fb.aliases.slice();
      if (em && em.id && aliases.indexOf(String(em.id)) === -1) {
        aliases.push(String(em.id));
      }
      if (em && em.num && aliases.indexOf(String(em.num)) === -1) {
        aliases.push(String(em.num));
      }

      // Map 0–110 coordinate space into centered 3D world space [-75, +115]
      var wx = (c3.x - 32) * 1.65;
      var wy = (c3.y - 32) * 1.65;
      var wz = (c3.z - 32) * 1.65;

      nodes.push({
        id: (em && em.id) ? String(em.id) : fb.id,
        canonicalId: fb.id,
        aliases: aliases,
        num: (em && em.num) ? String(em.num) : fb.num,
        axisId: fb.axisId,
        axisLabel: (extMatch && extMatch.axisLabel) ? extMatch.axisLabel : fb.axisLabel,
        title: (em && em.title) ? em.title : fb.title,
        impactMetric: (em && em.impactMetric) ? em.impactMetric : fb.impactMetric,
        plainSummary: (em && em.plainSummary) ? em.plainSummary : fb.plainSummary,
        technicalDetail: (em && em.technicalDetail) ? em.technicalDetail : fb.technicalDetail,
        coords3d: c3,
        worldPos: { x: wx, y: wy, z: wz }
      });
    }

    return nodes;
  }

  function getAxisVisual(axisId, theme) {
    if (axisId === 'vertical') {
      return { color: theme.accentPrimary, badgeClass: 'viz3d-badge-emerald', shortTag: 'Axis A · Vertical' };
    }
    if (axisId === 'horizontal') {
      return { color: theme.accentSecondary, badgeClass: 'viz3d-badge-cyan', shortTag: 'Axis B · Horizontal' };
    }
    if (axisId === 'lateral') {
      return { color: theme.statusViolet, badgeClass: 'viz3d-badge-violet', shortTag: 'Axis C · Lateral' };
    }
    if (axisId === 'hub') {
      return { color: theme.statusWarn, badgeClass: 'viz3d-badge-warn', shortTag: 'Cortex-Tensor v0.1 Hub' };
    }
    return { color: theme.textPrimary, badgeClass: 'viz3d-badge-emerald', shortTag: 'Step 0.1 Origin' };
  }

  function findAxisNodeInScene(scene, nodeId) {
    if (!scene || !scene.nodes || nodeId == null) {
      return null;
    }
    var raw = String(nodeId).trim();
    var slug = normalizeSlug(raw);
    for (var i = 0; i < scene.nodes.length; i++) {
      var n = scene.nodes[i];
      if (n.id === raw || n.canonicalId === raw || n.num === raw) {
        return n;
      }
      for (var a = 0; a < n.aliases.length; a++) {
        if (normalizeSlug(n.aliases[a]) === slug) {
          return n;
        }
      }
    }
    // Check numeric suffix like "milestone-4" or "axis-b-5"
    var numMatch = raw.match(/(\d+)/);
    if (numMatch && raw.indexOf('0.1') === -1) {
      var numVal = parseInt(numMatch[1], 10);
      if (numVal >= 1 && numVal <= 11) {
        for (var k = 0; k < scene.nodes.length; k++) {
          if (scene.nodes[k].canonicalId === 'm' + numVal) {
            return scene.nodes[k];
          }
        }
      }
    }
    for (var j = 0; j < scene.nodes.length; j++) {
      var n2 = scene.nodes[j];
      if (normalizeSlug(n2.title).indexOf(slug) !== -1 || normalizeSlug(n2.id).indexOf(slug) !== -1) {
        return n2;
      }
    }
    return null;
  }

  function initAxes3DScene() {
    var containerEl = document.getElementById('viz-axes-3d');
    var controlsEl = document.getElementById('viz-axes-controls');
    var inspectorEl = document.getElementById('viz-axes-inspector');
    if (!containerEl) {
      return null;
    }

    var nodes = resolveAxesDataset();
    var scene = {
      id: 'axes',
      nodes: nodes,
      axisFilter: 'all', // 'all' | 'vertical' | 'horizontal' | 'lateral'
      selectedId: nodes[1].id, // Default focus on Cortex-Tensor v0.1 Hub
      hoveredId: null,
      pickTargets: [],
      camera: createCamera({
        yaw: -0.64,
        pitch: 0.34,
        zoom: 1.0,
        panX: 0,
        panY: 0,
        panZ: 0,
        fov: 530,
        camDist: 470,
        autoOrbitSpeed: 0.06
      })
    };

    setupResponsiveCanvas(
      scene,
      containerEl,
      'Interactive 3D Evolutionary Universe showing Step 0.1 Origin at (0,0,0), Cortex-Tensor v0.1 Hub at (24,24,24), and 11 Milestones across Vertical, Horizontal, and Lateral axes'
    );

    scene.setAxisFilter = function (filterKey) {
      scene.axisFilter = filterKey;
      if (filterKey === 'vertical') {
        scene.camera.targetYaw = -0.35;
        scene.camera.targetPitch = 0.25;
        scene.camera.targetZoom = 1.15;
        scene.onSelectTarget('m1', false);
      } else if (filterKey === 'horizontal') {
        scene.camera.targetYaw = -0.22;
        scene.camera.targetPitch = 0.42;
        scene.camera.targetZoom = 1.15;
        scene.onSelectTarget('m4', false);
      } else if (filterKey === 'lateral') {
        scene.camera.targetYaw = -1.05;
        scene.camera.targetPitch = 0.32;
        scene.camera.targetZoom = 1.15;
        scene.onSelectTarget('m7', false);
      } else {
        scene.camera.targetPanX = 0;
        scene.camera.targetPanY = 0;
        scene.camera.targetPanZ = 0;
        scene.camera.targetZoom = 1.0;
      }
      scene.camera.userInteractedUntil = engineState.clock + 8;
      scene.syncControlsState();
      scene.needsRender = true;
    };

    scene.resetCamera = function () {
      scene.axisFilter = 'all';
      scene.camera.targetYaw = -0.64;
      scene.camera.targetPitch = 0.34;
      scene.camera.targetZoom = 1.0;
      scene.camera.targetPanX = 0;
      scene.camera.targetPanY = 0;
      scene.camera.targetPanZ = 0;
      scene.camera.userInteractedUntil = engineState.clock + 8;
      scene.syncControlsState();
      scene.needsRender = true;
    };

    scene.onSelectTarget = function (targetId, flyTo) {
      var node = findAxisNodeInScene(scene, targetId);
      if (!node) {
        return;
      }
      scene.selectedId = node.id;
      if (flyTo) {
        scene.camera.targetPanX = node.worldPos.x * 0.72;
        scene.camera.targetPanY = node.worldPos.y * 0.72;
        scene.camera.targetPanZ = node.worldPos.z * 0.72;
        scene.camera.targetZoom = 1.38;
        scene.camera.userInteractedUntil = engineState.clock + 10;
      }
      scene.syncControlsState();
      scene.renderInspector();
      scene.needsRender = true;
    };

    scene.cycleSelection = function (dir) {
      var idx = 0;
      for (var i = 0; i < scene.nodes.length; i++) {
        if (scene.nodes[i].id === scene.selectedId) {
          idx = i;
          break;
        }
      }
      var nextIdx = (idx + dir + scene.nodes.length) % scene.nodes.length;
      scene.onSelectTarget(scene.nodes[nextIdx].id, true);
    };

    scene.renderControls = function () {
      if (!controlsEl) {
        return;
      }
      var nodeBtns = [];
      for (var i = 0; i < scene.nodes.length; i++) {
        var n = scene.nodes[i];
        var isSel = (n.id === scene.selectedId);
        var shortTag = (n.axisId === 'origin')
          ? '0.1 Origin'
          : (n.axisId === 'hub')
            ? 'Cortex Hub'
            : 'M' + n.num;
        nodeBtns.push(
          '<button type="button" class="viz3d-btn viz3d-btn-compact' + (isSel ? ' is-active' : '') + '" ' +
          'data-node-id="' + escapeHtml(n.id) + '" aria-pressed="' + (isSel ? 'true' : 'false') + '" ' +
          'title="' + escapeHtml(n.title) + '">' + escapeHtml(shortTag) + '</button>'
        );
      }

      controlsEl.innerHTML = [
        '<div class="viz3d-controls-shell">',
        '  <div class="viz3d-toolbar-row" role="group" aria-label="Three-Axis Evolutionary Trajectory Filters">',
        '    <span class="viz3d-toolbar-label">Trajectory Filter:</span>',
        '    <button type="button" class="viz3d-btn is-active" data-axis-filter="all" aria-pressed="true">All 3 Axes</button>',
        '    <button type="button" class="viz3d-btn" data-axis-filter="vertical" aria-pressed="false">Axis A: Vertical</button>',
        '    <button type="button" class="viz3d-btn" data-axis-filter="horizontal" aria-pressed="false">Axis B: Horizontal</button>',
        '    <button type="button" class="viz3d-btn" data-axis-filter="lateral" aria-pressed="false">Axis C: Lateral</button>',
        '    <button type="button" class="viz3d-btn" data-axis-filter="reset" aria-pressed="false">Reset</button>',
        '  </div>',
        buildCameraOrbitButtonsHtml(),
        '  <div class="viz3d-toolbar-row" role="group" aria-label="Direct Milestone Fly-To Controls">',
        '    <span class="viz3d-toolbar-label">Fly-To Milestone:</span>',
        nodeBtns.join('\n'),
        '  </div>',
        '</div>'
      ].join('\n');

      controlsEl.addEventListener('click', function (e) {
        var btn = e.target.closest('button');
        if (!btn) {
          return;
        }
        if (btn.hasAttribute('data-axis-filter')) {
          var fKey = btn.getAttribute('data-axis-filter');
          if (fKey === 'reset') {
            scene.resetCamera();
          } else {
            scene.setAxisFilter(fKey);
          }
          return;
        }
        if (btn.hasAttribute('data-cam-action')) {
          applyCameraAction(scene, btn.getAttribute('data-cam-action'));
          return;
        }
        if (btn.hasAttribute('data-node-id')) {
          scene.onSelectTarget(btn.getAttribute('data-node-id'), true);
        }
      });
    };

    scene.syncControlsState = function () {
      if (!controlsEl) {
        return;
      }
      var filterBtns = controlsEl.querySelectorAll('button[data-axis-filter]');
      for (var i = 0; i < filterBtns.length; i++) {
        var fb = filterBtns[i];
        var fActive = (fb.getAttribute('data-axis-filter') === scene.axisFilter);
        fb.setAttribute('aria-pressed', fActive ? 'true' : 'false');
        fb.classList.toggle('is-active', fActive);
      }
      var nodeBtns = controlsEl.querySelectorAll('button[data-node-id]');
      for (var j = 0; j < nodeBtns.length; j++) {
        var nb = nodeBtns[j];
        var nActive = (nb.getAttribute('data-node-id') === scene.selectedId);
        nb.setAttribute('aria-pressed', nActive ? 'true' : 'false');
        nb.classList.toggle('is-active', nActive);
      }
    };

    scene.renderInspector = function () {
      if (!inspectorEl) {
        return;
      }
      inspectorEl.setAttribute('aria-live', 'polite');
      var theme = readThemeTokens();
      var node = findAxisNodeInScene(scene, scene.selectedId) || scene.nodes[1];
      var vis = getAxisVisual(node.axisId, theme);
      var lens = getCurrentLens();

      var techSection = (lens === 'intuitive') ? '' : [
        '<div class="viz3d-section-block">',
        '  <h4 class="viz3d-section-heading">Technical Architecture & Mathematical Mechanism</h4>',
        '  <div class="viz3d-math-band">' + escapeHtml(node.technicalDetail) + '</div>',
        '</div>'
      ].join('\n');

      var coordStr = '(' + node.coords3d.x + ', ' + node.coords3d.y + ', ' + node.coords3d.z + ')';

      inspectorEl.innerHTML = [
        '<div class="viz3d-inspector-shell">',
        '  <div class="viz3d-inspector-header">',
        '    <div>',
        '      <h3 class="viz3d-inspector-title">' + (node.num !== '0.1' && node.num !== 'HUB' ? 'M' + escapeHtml(node.num) + ' · ' : '') + escapeHtml(node.title) + '</h3>',
        '      <p class="viz3d-inspector-sub">' + escapeHtml(node.axisLabel) + ' · 3D Coordinate: ' + escapeHtml(coordStr) + '</p>',
        '    </div>',
        '    <span class="viz3d-badge ' + vis.badgeClass + '">' + escapeHtml(vis.shortTag) + '</span>',
        '  </div>',
        '  <div class="viz3d-kv-grid">',
        '    <div class="viz3d-kv-item"><span class="viz3d-kv-label">Primary Impact Metric</span><span class="viz3d-kv-val tabular-nums">' + escapeHtml(node.impactMetric) + '</span></div>',
        '    <div class="viz3d-kv-item"><span class="viz3d-kv-label">Trajectory Branch</span><span class="viz3d-kv-val">' + escapeHtml(vis.shortTag) + '</span></div>',
        '  </div>',
        '  <div class="viz3d-section-block">',
        '    <h4 class="viz3d-section-heading">Plain-English Capability Summary</h4>',
        '    <p class="viz3d-body-copy">' + escapeHtml(node.plainSummary) + '</p>',
        '  </div>',
        techSection,
        '</div>'
      ].join('\n');
    };

    scene.renderFrame = function () {
      var ctx = scene.ctx;
      var w = scene.width;
      var h = scene.height;
      var dpr = scene.dpr;
      var cam = scene.camera;
      var theme = readThemeTokens();

      ctx.save();
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

      var bgGrad = ctx.createRadialGradient(w * 0.5, h * 0.45, 20, w * 0.5, h * 0.5, Math.max(w, h) * 0.75);
      bgGrad.addColorStop(0, rgba(theme.bgSurface, 1));
      bgGrad.addColorStop(1, rgba(theme.bgCanvas, 1));
      ctx.fillStyle = bgGrad;
      ctx.fillRect(0, 0, w, h);

      var originNode = scene.nodes[0]; // (0,0,0)
      var hubNode = scene.nodes[1];    // (24,24,24)
      var floorY = -88;

      // Subtle reference floor grid
      for (var g = -90; g <= 120; g += 35) {
        draw3DLine(ctx, { x: g, y: floorY, z: -90 }, { x: g, y: floorY, z: 120 }, cam, w, h, rgba(theme.borderDefault, 0.3), 0.9);
        draw3DLine(ctx, { x: -90, y: floorY, z: g }, { x: 120, y: floorY, z: g }, cam, w, h, rgba(theme.borderDefault, 0.3), 0.9);
      }

      // Draw 3D Origin Axis Triad Vectors from Step 0.1 Origin
      var oPos = originNode.worldPos;
      draw3DLine(ctx, oPos, { x: oPos.x + 170, y: oPos.y, z: oPos.z }, cam, w, h, rgba(theme.accentSecondary, 0.45), 1.4, [4, 4]);
      draw3DLine(ctx, oPos, { x: oPos.x, y: oPos.y + 170, z: oPos.z }, cam, w, h, rgba(theme.accentPrimary, 0.45), 1.4, [4, 4]);
      draw3DLine(ctx, oPos, { x: oPos.x, y: oPos.y, z: oPos.z + 170 }, cam, w, h, rgba(theme.statusViolet, 0.45), 1.4, [4, 4]);

      // Primary Trunk Spline from Step 0.1 Origin (0,0,0) to Cortex-Tensor v0.1 Hub (24,24,24)
      var trunkCtrl = {
        x: (originNode.worldPos.x + hubNode.worldPos.x) * 0.5,
        y: (originNode.worldPos.y + hubNode.worldPos.y) * 0.5 + 16,
        z: (originNode.worldPos.z + hubNode.worldPos.z) * 0.5
      };
      draw3DBezierCurve(ctx, originNode.worldPos, trunkCtrl, hubNode.worldPos, cam, w, h, theme.statusWarn, 0.88, 3.0, 20);

      // Draw glowing 3D spline filaments from Cortex-Tensor Hub out to all 11 Milestones
      for (var i = 2; i < scene.nodes.length; i++) {
        var mNode = scene.nodes[i];
        var isAxisActive = (scene.axisFilter === 'all' || scene.axisFilter === mNode.axisId);
        var isSelectedBranch = (scene.selectedId === mNode.id || scene.hoveredId === mNode.id);
        var vis = getAxisVisual(mNode.axisId, theme);

        // Control point biases outward along the milestone's primary axis
        var ctrl = {
          x: hubNode.worldPos.x + (mNode.worldPos.x - hubNode.worldPos.x) * 0.55,
          y: hubNode.worldPos.y + (mNode.worldPos.y - hubNode.worldPos.y) * 0.55 + (mNode.axisId === 'vertical' ? 14 : 6),
          z: hubNode.worldPos.z + (mNode.worldPos.z - hubNode.worldPos.z) * 0.55
        };

        var filamentAlpha = !isAxisActive ? 0.12 : isSelectedBranch ? 0.92 : 0.48;
        var filamentWidth = isSelectedBranch ? 2.6 : isAxisActive ? 1.65 : 0.9;
        draw3DBezierCurve(ctx, hubNode.worldPos, ctrl, mNode.worldPos, cam, w, h, vis.color, filamentAlpha, filamentWidth, 24);

        // Animated pulse photon traveling along the spline filament
        if (isAxisActive) {
          var speed = engineState.reducedMotion ? 0 : (isSelectedBranch ? 0.52 : 0.28);
          var tPulse = ((engineState.clock * speed) + i * 0.17) % 1;
          var pulsePt = evalQuadraticBezier3D(hubNode.worldPos, ctrl, mNode.worldPos, tPulse);
          var pPulse = project3D(pulsePt, cam, w, h);
          if (pPulse.visible) {
            ctx.beginPath();
            ctx.arc(pPulse.x, pPulse.y, Math.max(2.2, (isSelectedBranch ? 4.4 : 2.8) * pPulse.scale), 0, Math.PI * 2);
            ctx.fillStyle = rgba(isSelectedBranch ? theme.textPrimary : vis.color, 0.95);
            ctx.fill();
          }
        }
      }

      // Orbiting Cortex-Tensor v0.1 Module Satellites around (24,24,24) Hub
      var pHubCenter = project3D(hubNode.worldPos, cam, w, h);
      if (pHubCenter.visible) {
        var satPhase = engineState.reducedMotion ? 0.5 : engineState.clock * 0.95;
        var satR = Math.max(18, 28 * pHubCenter.scale);
        ctx.save();
        ctx.strokeStyle = rgba(theme.statusWarn, 0.55);
        ctx.lineWidth = 1.2;
        ctx.setLineDash([4, 4]);
        ctx.beginPath();
        ctx.ellipse(pHubCenter.x, pHubCenter.y, satR, satR * 0.52, satPhase * 0.4, 0, Math.PI * 2);
        ctx.stroke();
        ctx.restore();
      }

      // Depth-sort all 13 nodes (Origin + Hub + 11 Milestones)
      var projectedNodes = [];
      for (var nIdx = 0; nIdx < scene.nodes.length; nIdx++) {
        var nd = scene.nodes[nIdx];
        projectedNodes.push({
          node: nd,
          proj: project3D(nd.worldPos, cam, w, h)
        });
      }
      projectedNodes.sort(function (a, b) {
        return b.proj.depth - a.proj.depth;
      });

      var newPickTargets = [];
      for (var k = 0; k < projectedNodes.length; k++) {
        var item = projectedNodes[k];
        var node = item.node;
        var p = item.proj;
        if (!p.visible) {
          continue;
        }
        var isAxisMatch = (
          scene.axisFilter === 'all' ||
          node.axisId === 'origin' ||
          node.axisId === 'hub' ||
          scene.axisFilter === node.axisId
        );
        var alphaScale = isAxisMatch ? 1 : 0.25;
        var isSel = (node.id === scene.selectedId);
        var isHov = (node.id === scene.hoveredId);
        var vis2 = getAxisVisual(node.axisId, theme);

        var baseR = (node.axisId === 'hub') ? 19 : (node.axisId === 'origin') ? 16 : 13.5;
        var screenR = Math.max(7, baseR * p.scale);

        drawShadedSphere(ctx, p.x, p.y, screenR, vis2.color, isSel, isHov, theme, alphaScale);

        var shortTitle = node.title.length > 26 ? node.title.slice(0, 25) + '…' : node.title;
        var badgeTag = (node.axisId === 'origin') ? '0.1' : (node.axisId === 'hub') ? 'HUB' : 'M' + node.num;

        drawCanvasPillLabel(
          ctx,
          p.x,
          p.y - screenR - 4,
          badgeTag + ' · ' + shortTitle,
          null,
          vis2.color,
          isSel || isHov,
          theme,
          (isSel || isHov) ? 1 : alphaScale * 0.88
        );

        newPickTargets.push({
          id: node.id,
          x: p.x,
          y: p.y,
          r: screenR,
          depth: p.depth
        });
      }

      scene.pickTargets = newPickTargets;

      // Top-left Axis Legend
      ctx.save();
      var legend = [
        { label: 'Step 0.1 Origin → Cortex-Tensor v0.1 Hub', color: theme.statusWarn },
        { label: 'Axis A: Vertical (Depth & Compilation M1–M3)', color: theme.accentPrimary },
        { label: 'Axis B: Horizontal (Modalities & Markets M4–M6)', color: theme.accentSecondary },
        { label: 'Axis C: Lateral (Post-Chatbot Paradigm M7–M11)', color: theme.statusViolet }
      ];
      for (var l = 0; l < legend.length; l++) {
        ctx.fillStyle = rgba(legend[l].color, 0.95);
        ctx.beginPath();
        ctx.arc(20, 21 + l * 18, 4.5, 0, Math.PI * 2);
        ctx.fill();
        ctx.font = '500 10.5px ' + theme.fontMono;
        ctx.fillStyle = rgba(theme.textMuted, 0.92);
        ctx.textAlign = 'left';
        ctx.textBaseline = 'middle';
        ctx.fillText(legend[l].label, 30, 21 + l * 18);
      }
      ctx.restore();

      drawCornerAxisGizmo(ctx, cam, w, h, theme, { x: 'B', y: 'A', z: 'C' });
      ctx.restore();
    };

    scene.renderControls();
    scene.syncControlsState();
    scene.renderInspector();
    return scene;
  }

  /* ------------------------------------------------------------------------
   * 10. Master Animation Loop & Public Contract API (window.AET.viz3d)
   * ------------------------------------------------------------------------ */
  function masterAnimationTick(timestamp) {
    if (!engineState.lastTime) {
      engineState.lastTime = timestamp;
    }
    var dt = Math.min(0.06, Math.max(0.001, (timestamp - engineState.lastTime) / 1000));
    engineState.lastTime = timestamp;

    if (!engineState.reducedMotion) {
      engineState.clock += dt;
    }

    var pageHidden = (typeof document !== 'undefined' && document.visibilityState === 'hidden');
    if (!pageHidden) {
      var keys = ['models', 'tomography', 'axes'];
      for (var i = 0; i < keys.length; i++) {
        var sc = engineState.scenes[keys[i]];
        if (!sc || !sc.isVisible) {
          continue;
        }
        var camMoved = stepCamera(sc.camera, dt, engineState.reducedMotion);
        if (!engineState.reducedMotion || camMoved || sc.needsRender) {
          sc.renderFrame(dt);
          sc.needsRender = false;
        }
      }
    }

    engineState.rafId = window.requestAnimationFrame(masterAnimationTick);
  }

  function initAll3D() {
    if (typeof document === 'undefined') {
      return;
    }
    injectViz3DStyles();
    readThemeTokens(true);

    // Check prefers-reduced-motion media query on startup
    if (typeof window !== 'undefined' && window.matchMedia) {
      var mq = window.matchMedia('(prefers-reduced-motion: reduce)');
      if (mq && mq.matches) {
        engineState.reducedMotion = true;
      }
    }

    engineState.scenes.models = initModels3DScene();
    engineState.scenes.tomography = initTomography3DScene();
    engineState.scenes.axes = initAxes3DScene();
    engineState.initialized = true;

    // Observe documentElement data-lens changes so 3D inspectors stay synced with Global Lens Switcher
    if (typeof MutationObserver !== 'undefined' && document.documentElement) {
      var mo = new MutationObserver(function (mutations) {
        for (var i = 0; i < mutations.length; i++) {
          if (mutations[i].attributeName === 'data-lens') {
            if (engineState.scenes.models) { engineState.scenes.models.renderInspector(); }
            if (engineState.scenes.tomography) { engineState.scenes.tomography.renderInspector(); }
            if (engineState.scenes.axes) { engineState.scenes.axes.renderInspector(); }
          }
        }
      });
      mo.observe(document.documentElement, { attributes: true, attributeFilter: ['data-lens'] });
    }

    if (engineState.rafId) {
      window.cancelAnimationFrame(engineState.rafId);
    }
    engineState.lastTime = 0;
    engineState.rafId = window.requestAnimationFrame(masterAnimationTick);
  }

  function focusModel(modelId) {
    if (!engineState.initialized) {
      initAll3D();
    }
    var sc = engineState.scenes.models;
    if (sc && sc.onSelectTarget) {
      sc.onSelectTarget(modelId, true);
    }
  }

  function setTomographyMode(mode) {
    if (!engineState.initialized) {
      initAll3D();
    }
    var sc = engineState.scenes.tomography;
    if (sc && sc.setMode) {
      sc.setMode(mode);
    }
  }

  function setTomographyWave(waveIdx) {
    if (!engineState.initialized) {
      initAll3D();
    }
    var sc = engineState.scenes.tomography;
    if (sc && sc.setWave) {
      sc.setWave(waveIdx);
    }
  }

  function focusAxisNode(nodeId) {
    if (!engineState.initialized) {
      initAll3D();
    }
    var sc = engineState.scenes.axes;
    if (sc && sc.onSelectTarget) {
      sc.onSelectTarget(nodeId, true);
    }
  }

  function setReducedMotion(isReduced) {
    engineState.reducedMotion = Boolean(isReduced);
    var keys = ['models', 'tomography', 'axes'];
    for (var i = 0; i < keys.length; i++) {
      var sc = engineState.scenes[keys[i]];
      if (sc) {
        if (sc.syncControlsState) {
          sc.syncControlsState();
        }
        sc.needsRender = true;
      }
    }
  }

  AET.viz3d = {
    initAll3D: initAll3D,
    focusModel: focusModel,
    setTomographyMode: setTomographyMode,
    setTomographyWave: setTomographyWave,
    focusAxisNode: focusAxisNode,
    setReducedMotion: setReducedMotion
  };
})(window.AET = window.AET || {});
