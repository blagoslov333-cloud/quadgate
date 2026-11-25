## Parent PRD

`issues/prd.md`

## Type

HITL

## What to build

Build and run the reproducible 10-scenario PVQ-Stack end-to-end verification benchmark (`S1`–`S10`) and conformal calibration audit inside `benchmarks/`, plus execute a live human-in-the-loop review of the generated `SPEC_AUDIT.md` cards, signed benchmark receipts, and `ECE <= 0.04` reliability metrics before tagging the release. Compare Unit Tests vs. Vanilla P-Stack vs. Vanilla V-Stack vs. PVQ-Stack across defect catch rate (`S1`–`S7`, `S9`), cosmetic refactor skip precision (`S8`), live Decision 1 latency/cost, and explicit human assumption surfacing (`S10`). See `## Testing Decisions` in the parent PRD.

## Acceptance criteria

- [ ] Automated benchmark suite runs `S1`–`S10` deterministically (plus optional live `gemini-decision-1` flag) and achieves `8/8` real defect catch rate, `100%` clean AST skip on `S8`, and `SPEC_AUDIT.md` surfacing on `S10`.
- [ ] Measured synchronous Gate 4 p50/p95 latencies stay under `< 500 ms` on fast-path solvers with zero KV-cache prefix invalidation on Turns `2..N`.
- [ ] Conformal calibration benchmark achieves `ECE <= 0.04` across the 4 core PVQ classifier dimensions using `calibration_gold.jsonl` + grey-zone priors.
- [ ] Human operator inspects and signs off on sample `SPEC_AUDIT.md` cards, Mermaid statecharts, and full `pytest` / `ruff` / `mypy` suite results.

## Blocked by

- Blocked by `issues/009-antigravity-pvq-plugin-skills-mcp-and-swarm-split.md`

## User stories addressed

- User story 20
- User story 24
- User story 26
