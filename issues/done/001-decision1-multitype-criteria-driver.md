## Parent PRD

`issues/prd.md`

## Type

AFK

## What to build

Deliver end-to-end support for multi-type discriminative queries (`noul`, `choice`, and `score`) across the QuadGate classifier contracts, cloud Decision 1 driver, local CPU fallback drivers, and CLI status/diagnostics. Upgrade the schema and REST payload serializer so discrete `choice` requests emit `criteria` as a key-to-description dictionary and ordered `score` requests emit `criteria` as a 2–255 item ordered list of level strings (preventing live HTTP 400 errors), while extracting per-answer `confidence` and probability distributions. Add configurable slot bands (removing the hardcoded 80-invariant cap), automatic AST-gist context compression below 35,000 tokens for Free-tier TPM protection, and adaptive 4-composite-head clustering across top `N <= 16` blast-radius candidates when running offline. See `## Implementation Decisions` sections 1 and 5 in the parent PRD.

## Acceptance criteria

- [ ] `ClassifierHead` and `ClassifierResponse` support `question_type` (`noul`, `choice`, `score`), `criteria`, `confidence`, and `choice_probabilities` while preserving full backward compatibility for existing `noul` callers.
- [ ] `Decision1Driver` serializes `choice.criteria` as `dict[str, str]` and `score.criteria` as `list[str]`, parses `choice`/`score`/`confidence`/`legend` answers cleanly, and allows configurable slot bands beyond 80 invariant heads.
- [ ] Requests exceeding 35,000 tokens in Free-tier/compact mode automatically compress raw input into Pass-0 AST gists before dispatch.
- [ ] Offline / air-gapped runs (`onnx_local`, `layaa`, `zero_dep`) automatically cluster PVQ evaluation into 4 composite heads across top `N <= 16` candidates by blast radius within a `< 350 ms` CPU budget.
- [ ] Unit and replay-transport tests pass cleanly via `pytest` covering `noul`, `choice`, `score`, HTTP 400 prevention, TPM compression, and offline fallback.

## Blocked by

None - can start immediately

## User stories addressed

- User story 1
- User story 2
- User story 3
- User story 20
