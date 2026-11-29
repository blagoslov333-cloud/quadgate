# Architecture Contract (`CONTRACT.md`) — Active Epistemic Tomography Explorer

> Frozen Stage-0 Interface Contract for all Swarm workers (`content-architect`, `viz-3d-engineer`, `ui-simulators`, `shell-stylist`, `verifier-qa`).
> Every identifier, DOM ID, CSS token, and JS signature below MUST match verbatim so modular development merges cleanly and bundles into standalone `active_epistemic_tomography.html` working over both `http://` and `file://`.

---

## 1. File Ownership Matrix (Strictly Write-Disjoint)

| Owner | Owned File(s) | Forbidden Files |
| :--- | :--- | :--- |
| **`content-architect`** | `explorer/data/content-data.js` | All others |
| **`viz-3d-engineer`** | `explorer/js/viz-3d-engine.js` | All others |
| **`ui-simulators`** | `explorer/js/simulators.js`, `explorer/js/sections-render.js` | All others |
| **`shell-stylist`** | `explorer/index.html`, `explorer/styles.css`, `explorer/js/app.js`, `explorer/build_standalone.py` | All others |
| **`verifier-qa`** | `NONE` (read-only audit + runs checks & `design_audit_ui`) | Any edits |

---

## 2. Script Load Order & Global Namespace (`window.AET`)

**CRITICAL:** Zero ES module `import`/`export` syntax! Classic `<script defer>` tags in `explorer/index.html` ensure 100% compatibility when opened directly via `file://` as well as in the standalone bundled HTML:

1. `<script defer src="data/content-data.js"></script>` -> Populates `window.AET.data`
2. `<script defer src="js/viz-3d-engine.js"></script>` -> Populates `window.AET.viz3d`
3. `<script defer src="js/simulators.js"></script>` -> Populates `window.AET.simulators`
4. `<script defer src="js/sections-render.js"></script>` -> Populates `window.AET.render`
5. `<script defer src="js/app.js"></script>` -> Populates `window.AET.app` and runs boot inside `DOMContentLoaded`

Every file wraps its code in an IIFE `(function (AET) { ... })(window.AET = window.AET || {});`.

---

## 3. Exact `window.AET.data` Schema (`explorer/data/content-data.js`)

`content-architect` must define `AET.data` with these exact top-level keys (every item should include rich intuitive/non-technical explanation AND rigorous technical/mathematical fields so the global Lens Switcher `['intuitive', 'balanced', 'rigorous']` works cleanly):

- `meta`: `{ title, subtitle, heroStats: [{ label, value, delta, hint }] }`
- `bridge`: `{ thesis, plainAnalogy, comparison: [{ dimension, uliae, quadgate, unified }] }`
- `principles`: Array of **6** objects:
  `{ id, num, title, axiomTag, plainSummary, technicalSpec, uliaeImplementation, quadgateImplementation, formula }`
- `decision1Physics`: `{ summary, capabilities: [{ id, label, value, detail }], primitives: [{ name, range, output, useCase }], traps: [{ id, title, severity, reality, workaround }] }`
- `models`: Array of **9** classifier model objects (used by both 3D Constellation AND interactive sortable table):
  `{ id, name, provider, license, inputCostPer1M, outputCost, contextWindow, maxHeads, modalities, primitives, medianLatencyMs, decisionIndex, ece, cacheSupport, airGapSafe, roleTag, superpower, coords3d: { x, y, z, radius, category } }`
  *(Note on `coords3d`: normalize `x` [Economic Efficiency 0..100], `y` [Modality & Primitive Breadth 0..100], `z` [Speed & Parallel Head Capacity 0..100], `radius` relative sphere size, `category` one of `'cloud-omnimodal' | 'cloud-precision' | 'open-edge' | 'local-airgap' | 'fallback'`)*
  Plus `workloadArbitrage`: Array of `{ id, workload, recommendedModelId, backupModelId, reason }` for animated 3D routing arcs.
- `auditTraps`: Array of **5** objects:
  `{ id, num, flawedPremise, intuitiveWhyItFails, mathematicalReality, formula, architecturalConstraint }`
- `tomography`:
  - `step01Limitations`: Array of **4** `{ id, title, limitation, wastedPrimitive, unlockedParadigm }`
  - `benchmarkComparison`: `{ parcelSpec, frontierCoT: { latencyMs, costUsd, outputNature, reliabilityNote }, rteStack: { totalLatencyMs, totalCostUsd, distributionsExtracted, speedupFactor, costFactor, waves: [{ wave, model, heads, latencyMs, costUsd, role }] } }`
  - `rteStages`: Array of **6** `{ stageId, name, latency, cost, plainRole, technicalRole }` (`Stage 0`..`Stage 5`)
  - `proactiveCapabilities`: Array of **4** `{ id, title, trigger, mechanism, plainBenefit, safeguards }`
- `mechanisms`:
  - `m1`: `{ id: "m1", num: "01", title, subtitle, plainExplanation, technicalFlow, tokenSavingsRange, sliceRule, steps: [{ label, detail }] }`
  - `m2`: `{ id: "m2", num: "02", title, subtitle, plainExplanation, technicalFlow, equations: [{ name, latexText, readableMath, plainMeaning, variables }], exampleDigest }`
  - `m3`: `{ id: "m3", num: "03", title, subtitle, plainExplanation, technicalFlow, beamSpecs: { workers, candidates, rubricChecks, totalHeads, totalLatencyMs, totalCostUsd }, selectionEquation }`
  - `m4`: `{ id: "m4", num: "04", title, subtitle, plainExplanation, clinicalFusion: { clipDuration, totalHeads, channels: [{ name, heads, signals }], divergenceFormula, exampleCase }, swarmFusion: { softwarePayload, erpPayload, oracleGate } }`
- `evsi`:
  - `equationText`, `readableFormula`
  - `plainAnalogyTitle`, `plainAnalogyText`, `stepByStepIntuition: [{ part, meaningPlain, meaningMath }]`
  - `regimes`: Array of **3** `{ id, sharePct, name, trigger, latencyMs, costUsd, actionPlain, actionTech }`
  - `defaultPresets`: Array of **3** presets for the EVSI simulator (`trivial`, `ambiguous`, `novel_high_stakes`)
- `cortexTensor`: Array of **4** modules (`DecisionFabric`, `StateSlicer`, `EntropySieve & ProbeCompiler`, `Persistent BeliefGraph`) with `{ id, name, replaces, capability, keyEquationOrContract }`
- `evolutionAxes`:
  - `axes`: Array of **3** `{ id: "vertical" | "horizontal" | "lateral", label, subtitle, colorRole, summary, milestones: [{ id, num, title, plainSummary, technicalDetail, impactMetric, coords3d: { x, y, z } }] }`
  *(Note: include `step01Origin` `{ x: 0, y: 0, z: 0 }` and `cortexHub` `{ x: 24, y: 24, z: 24 }` plus all 11 milestones positioned cleanly in 3D space across Vertical `Y`, Horizontal `X`, Lateral `Z`.)*
- `roadmap`:
  - `todaySprint`: `{ title, totalHours, warning, tasks: [{ id, step, title, durationMin, deliverables: [] }] }` (4 tasks totaling 6 hours)
  - `futureHorizons`: Array of **4** `{ id, horizon, timeframe, focus, keyDeliverables: [], successCriteria }`

---

## 4. Exact DOM Container IDs (`explorer/index.html`)

`shell-stylist` MUST include every one of these IDs in `explorer/index.html`:

- Global controls & navigation:
  - `#lens-switcher` containing `<button type="button" data-lens="intuitive">`, `<button type="button" data-lens="balanced">`, `<button type="button" data-lens="rigorous">`
  - `#nav-drawer-toggle`, `#sidebar-nav`, `#nav-backdrop`, `#reduced-motion-toggle`
- Section anchors:
  - `#sec-hero`, `#sec-principles`, `#sec-physics`, `#sec-models`, `#sec-audit`, `#sec-tomography`, `#sec-mechanisms`, `#sec-evsi`, `#sec-evolution`, `#sec-roadmap`
- Hero KPIs & bridge mount:
  - `#hero-kpis`, `#bridge-comparison-mount`
- Content render mounts (`ui-simulators` -> `sections-render.js` renders into these):
  - `#principles-grid`
  - `#physics-grid`
  - `#models-table-mount`
  - `#audit-grid`
  - `#proactive-grid`
  - `#mech-1-mount`, `#mech-2-mount`, `#mech-3-mount`, `#mech-4-mount`
  - `#evsi-lens-mount`
  - `#cortex-tensor-mount`
  - `#evolution-axes-mount`
  - `#roadmap-today-mount`, `#roadmap-future-mount`
- 3D Visualization mounts (`viz-3d-engine.js` owns these canvas containers + inspectors + controls):
  - Scene 1 (Models 3D Constellation):
    - `#viz-models-3d` (container where `<canvas>` is mounted)
    - `#viz-models-controls`
    - `#viz-models-inspector`
  - Scene 2 (Step 0.1 vs. RTE Volumetric Tomography):
    - `#viz-tomography-3d`
    - `#viz-tomography-controls`
    - `#viz-tomography-inspector`
  - Scene 3 (3-Axis Evolutionary Universe):
    - `#viz-axes-3d`
    - `#viz-axes-controls`
    - `#viz-axes-inspector`
- Interactive Math & Architecture Simulator mounts (`simulators.js` owns these):
  - `#sim-fdr-mount` (Trap 1: False-positive probability $1 - (1 - \alpha)^N$ vs. Hierarchical FDR Gating)
  - `#sim-crop-mount` (Mechanism 1: Multi-wave token & cost savings — Full Resend vs. Crop-and-Zoom Slicing)
  - `#sim-entropy-mount` (Mechanism 2 & 4: Shannon Entropy $H(p)$ curve + Cross-Modal Somatic/Verbal Divergence lab)
  - `#sim-beam-mount` (Mechanism 3: `32 × 25` Discriminative Beam Search Pareto utility heatmap & selector)
  - `#sim-evsi-mount` (Control Law: Interactive EVSI Wave Trigger calculator with plain-English + mathematical breakdown)

---

## 5. Public JS Module APIs

- **`window.AET.viz3d` (`explorer/js/viz-3d-engine.js`):**
  - `initAll3D()` — mounts Canvas 3D scenes into `#viz-models-3d`, `#viz-tomography-3d`, `#viz-axes-3d`, populates `#viz-*-controls` and `#viz-*-inspector`, starts `requestAnimationFrame` loop with visibility/IntersectionObserver throttling so offscreen canvases don't burn CPU.
  - `focusModel(modelId)` — smoothly flies Scene 1 camera to that model and updates `#viz-models-inspector` (callable from the 9-model table!).
  - `setTomographyMode(mode)` — `'compare' | 'step01' | 'rte'` for Scene 2.
  - `setTomographyWave(waveIdx)` — `0 | 1 | 2 | 3` for Scene 2 wave progression.
  - `focusAxisNode(nodeId)` — smoothly flies Scene 3 camera to any milestone or hub and updates `#viz-axes-inspector`.
  - `setReducedMotion(isReduced)` — slows/freezes ambient auto-orbit while keeping interactive controls crisp.
- **`window.AET.simulators` (`explorer/js/simulators.js`):**
  - `initAllSimulators()` — mounts and wires all 5 interactive simulators (`#sim-fdr-mount`, `#sim-crop-mount`, `#sim-entropy-mount`, `#sim-beam-mount`, `#sim-evsi-mount`).
  - `syncSimulatorLens(lensMode)` — updates simulator annotations when the user toggles `intuitive` / `balanced` / `rigorous`.
- **`window.AET.render` (`explorer/js/sections-render.js`):**
  - `renderAllSections(lensMode)` — renders all section mounts cleanly and binds interactive table sorting/filtering (`#models-table-mount`), clicking a model row calls `AET.viz3d.focusModel(id)`, clicking a 3-axis card calls `AET.viz3d.focusAxisNode(id)`, and Today's Sprint checklist persists completion state in `localStorage`.
- **`window.AET.app` (`explorer/js/app.js`):**
  - `setLens(lensMode)` — updates `document.documentElement.dataset.lens = lensMode`, calls `AET.render.renderAllSections(lensMode)` + `AET.simulators.syncSimulatorLens(lensMode)`, updates button `aria-pressed` states.

---

## 6. Design System & Accessibility Rules (`theme.css` + `DESIGN.md` + WCAG 2.2 AA)

1. **CSS Custom Properties ONLY:** Consume `--bg-canvas`, `--bg-surface`, `--bg-subtle`, `--text-primary`, `--text-muted`, `--accent-primary`, `--accent-primary-fg`, `--accent-secondary`, `--border-default`, `--focus-ring`, `--font-display`, `--font-body`, `--font-mono`, `--radius-outer`, `--radius-inner`. Define any extra semantic accents (`--bg-elevated`, `--status-warn`, `--status-danger`, `--status-violet`) cleanly inside `:root` in `styles.css`. **Never scatter raw `#hex` literals in component CSS or JS-generated HTML.**
2. **Anti-Slop & Layout Rules:**
   - NO nested cards inside cards (use `1px` hairlines `--border-default` or subtle `--bg-subtle` bands inside surface cards).
   - NO `transition: all` (animate only `transform` and `opacity`, or specific border/color changes with `var(--motion-fast)`).
   - Every interactive control must be semantic `<button type="button">`, `<a href>`, `<input>`, or `<select>` with `<label>` (never clickable `<div>`), min `44×44px` hit target on mobile controls, visible `:focus-visible` ring, and zero `...` ASCII ellipses (use `…`).
   - Mobile `390px` viewport MUST have **zero horizontal page overflow** (`overflow-x: clip` where safe, responsive grids, horizontal-scroll wrapper ONLY around wide tables with `tabindex="0"`).
   - No `user-scalable=no` in `<meta name="viewport">`.
3. **Google Fonts:** Load `Space Grotesk`, `Plus Jakarta Sans`, and `JetBrains Mono` in `<head>` with graceful fallback to system fonts offline.
4. **Canvas 3D Accessibility:** Every 3D canvas wrapper must provide accessible keyboard controls, descriptive `aria-label` / `role="img"`, live-updated HTML inspector panel alongside the canvas (so screen readers and users read full details clearly), and clickable preset/reset buttons (`>= 44px` tap target on mobile).
