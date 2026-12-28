# QuadGate — Status Anchor

- **Role:** Local AI agent firewall, 4-Gate Floor-First discriminative control plane, PVQ-Stack Z3/Triad formal PR gate, and Pillar 3 Atomic State Graph (`Apache-2.0`, `$0` local).
- **State (`2026-12` Audited & Hardened):**
  - Issues `001–017` completed in `issues/done/`; full 5-phase empirical audit (`docs/proof-verdict-2026-12.md`), post-audit hardening (`docs/proof-hardening-results-2026-12.md`), live 3-arm Gate 3 A/B (`docs/proof-gate3-floor-ab-2026-12.md`), and Floor-First + zero-paid offline replay (`docs/proof-floor-first-and-offline-replay-2026-12.md`) landed on `main`.
  - **Verified Headline Envelope:** `739/739` offline verification tests (`$0` paid API calls via `OfflineSocketGuard` + SHA-256 cassettes), `100/100` Antigravity `"deny"` (`95/100` raw frozen, `0.0%` benign FPR, `0.32 ms` Stage-2A p50), `-94.1%` Gate 2 Stage-2B escalations via Floor-First, 5-fold OOF `ECE = 0.0220 <= 0.05` (`98.3%` acc), `87.5%` Turns `2..5` KV prefix parity (`0` prefix mutations, `0` regressions across `105` live `gemini-4-hydrogen` pairs), and `3/3` locked Z3/Triad formal specs.
- **Verify:** `python -m pytest tests -q` (default offline mode; `--run-paid` opts into paid live canaries) and `quadgate ci-gate --skip-oracles`.
- **Plugin Coupling:** Editable install `pip install -e .` + Antigravity global bundle (`examples/antigravity-plugin/`, `python -m quadgate.adapters.antigravity_plugin --install-global`).
