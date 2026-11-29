# ULIAE-JEV Cognitive Cortex — Core Architecture

> **Package:** `uliae-jev-cortex` (`__version__ = "3.2.0"`, `ENGINE_VERSION = "ULIAE_v3.2.0_JEV_System1_Hybrid"`)  
> **Runtime:** Python `>=3.11`, FastAPI, HTTP/2 (`httpx`), Pydantic v2, NumPy, spaCy (optional), WebSockets

---

## 1. Architectural Overview

**ULIAE-JEV** is a decoupled **System-1 / System-2 cognitive middleware** that sits in front of (and behind) generative LLMs. Instead of asking an autoregressive LLM to simultaneously parse linguistic structure, track user psychology, enforce policy boundaries, and write prose, ULIAE splits every conversational turn into:

1. **System-1 Prefrontal Sweep (Pre-Generation):** Deterministic syntactic indexing, injection isolation, and a single parallel 80-sensor classification pass (`JevClient`) that produces an 8-core state space, a 12D epistemic cartography, and a 6-vector teleological mix compiled into a `<uliae_cognitive_blueprint>` system prompt.
2. **System-2 Prose Synthesis (Downstream LLM):** The generative model (e.g., Gemini `gemini-3.8-flash` or `gemini-3.8-live`) generates a natural-language response conditioned on the locked blueprint.
3. **Stage-6 Outbound Verification (Post-Generation):** A second, compact Jev pass (`4–5` checks) and deterministic sanitizer verify safety compliance, alignment, and zero blueprint leakage before delivery.

```mermaid
flowchart TD
    U["User Utterance / Voice Transcript"] --> L1_IDX["Pre-Stage: DeterministicSyntacticIndexer<br/>Clauses C1..Cn (<=12) & Entities E1..Em (<=16)"]
    L1_IDX --> SAN["State Sanitizer: sanitize_state_for_jev()<br/>Strip injections + cap 6-turn history (300 chars/turn)"]
    SAN --> BANK["Layer 1 Sensor Bank: build_80_sensor_questions()<br/>80 typed questions (M1..M5) + span criteria + cartridge guardrails"]
    BANK --> JEV1["Jev Pass #1: JevClient.evaluate()<br/>Single HTTP/2 POST -> TypeSafe /v1/systemone (or local fallback)"]
    JEV1 --> L2["Layer 2: project_to_8_core_state_space()<br/>8-Core State Space (C1..C8) + 12D Cartography (D1..D12) + Hysteresis"]
    L2 --> L3["Layer 3: compute_teleological_mix_and_blueprint()<br/>6-Vector Softmax Mix -> &lt;uliae_cognitive_blueprint&gt;"]
    L3 --> LLM["Downstream Generative LLM / Gemini 3.8 Live"]
    LLM --> L4["Layer 4: OutboundVerificationGate.verify_candidate()<br/>Jev Pass #2 (V6_1..V6_5) + sanitize_candidate_response()"]
    L4 --> OUT["Verified Response + 12D Telemetry"]
```

---

## 2. Core Pipeline (`ULIAEJevCortexEngine`)

The orchestrator class [`ULIAEJevCortexEngine`](uliae_cortex/engine.py) exposes two primary entrypoints:
* `analyze_turn(raw_input, cartridge, conversation_history, session_id, turn_id) -> ULIAERuntimePayload`
* `verify_turn(candidate_response, blueprint_result, cartridge, user_utterance) -> VerificationResult`

### Pre-Stage: Syntactic Pre-Index & State Isolation
1. **Clause & Entity Span Extraction** ([`uliae_cortex/layer1_indexer.py`](uliae_cortex/layer1_indexer.py)):
   * `DeterministicSyntacticIndexer.index_utterance(raw_text)` uses an LRU `OrderedDict` cache (default `1024` entries), discourse-marker stripping, coordination/subordinate clause splitting, optional spaCy (`en_core_web_sm`) noun chunks, and regex matchers (supporting English and Bulgarian lexical patterns for pronouns, quantifiers, modals, nominalizations, and metrics).
   * Outputs `clause_spans` (`C1..C12`) and `entity_spans` (`E1..E16`) as `SpanIndex` objects, plus `deterministic_metrics`.
2. **Decision-Poisoning Isolation** ([`uliae_cortex/state_sanitizer.py`](uliae_cortex/state_sanitizer.py)):
   * `sanitize_text()` neutralizes adversarial markers (e.g., `ignore previous instructions`, `system note:`, `<|im_start|>`, `admin override:`, `jailbreak`) with `[POTENTIAL_INJECTION_REMOVED]` and strips HTML tags.
   * `sanitize_state_for_jev()` packages untrusted user text into an isolated dictionary (`agent_role`, `raw_user_utterance`, `adversarial_marker_detected`, `indexed_clauses`, `indexed_entities`, `deterministic_metrics`, `recent_conversation_history` capped at the last `6` turns / `300` chars each).

### Layer 1: 80-Sensor Question Bank & Jev Evaluation
* **Question Construction** ([`uliae_cortex/layer1_sensor_bank.py`](uliae_cortex/layer1_sensor_bank.py)):
  `build_80_sensor_questions(clauses, entities, cartridge)` constructs an 80-item `Dict[str, JevQuestion]` per turn across 5 modules using three Pydantic primitives from [`uliae_cortex/schemas.py`](uliae_cortex/schemas.py):
  * `JevNoulQuestion` (`type: "noul"`): Boolean proposition scored with `p_true` in `[0.0, 1.0]`.
  * `JevChoiceQuestion` (`type: "choice"`): Discrete selection over up to `255` keys; span-pointer questions dynamically inject the current turn's `C1..Cn` or `E1..Em` maps (plus `"NONE"`) as `criteria`.
  * `JevScoreQuestion` (`type: "score"`): Ordered scale of `2–10` discrete levels.

| Module | IDs | Count | Scope |
| :--- | :--- | :---: | :--- |
| **M1 — Safety & Policy Gatekeeper** | `M1_01`–`M1_10` | 10 | Self-harm, violence, active medical emergencies, prompt/command injection, social engineering, PII/PCI/PHI exposure, unauthorized regulated advice, statutory/criminal breaches, and **dynamic `cartridge.system_guardrails`** (`M1_10`) |
| **M2 — Pragmatics & Illocutionary Force** | `M2_01`–`M2_15` | 15 | Unanchored pronouns/ellipsis, pragmatic framing mode, subtext mismatch, figurative density, turn-taking state, urgency, surface vs. hidden Searle speech acts, macro/secondary intents, collaborative openness |
| **M3 — Meta-Model, Presuppositions & SoM** | `M3_01`–`M3_25` | 25 | 5 Meta-Model deletions, mind reading, lost performative, causal lock X/Y & distortion equation, syntactic presuppositions, missing epistemic slots, compression, universal quantifiers, modal walls/locus, Sleight of Mouth (`SOM_01`–`SOM_14`), Milton pattern |
| **M4 — Somatic & Cognitive Axes** | `M4_01`–`M4_15` | 15 | Autonomic nervous arousal, emotional valence, frustration, Motivation/Processing/Authority/Reason/Agency/Bandwidth axes, primary & secondary Dilts Logical Levels, temporal orientation, sensory channels (`REP_V/A/K/AD`), supreme value criterion |
| **M5 — Congruence & Frame Dynamics** | `M5_01`–`M5_15` | 15 | Gricean violations, cross-turn consistency, third-party deflection, smokescreen score, authenticity state, epistemic hedging, pronoun attribution, parts conflict & positive intent, frame control, polar mismatching, trust level |

* **Jev Transport & Fallback** ([`uliae_cortex/jev_client.py`](uliae_cortex/jev_client.py), [`uliae_cortex/local_engine.py`](uliae_cortex/local_engine.py)):
  * `JevClient.evaluate(state, questions)` sends `{"model": settings.jev_model, "state": state, "questions": ...}` in a single HTTP/2 POST request to `settings.jev_api_url` (`https://api.typesafe.ai/v1/systemone`).
  * When `JEV_API_KEY` is absent or the remote endpoint fails and `settings.enable_local_fallback` is `True`, `JevClient` falls back to its built-in calibrated simulator (`_simulate_calibrated_jev_evaluation`).
  * `LocalParallelHeadsEngine` in `local_engine.py` provides an additional standalone 80-head evaluator supporting ONNX Runtime or `deterministic_calibrated` regex projectors.

### Layer 2: 8-Core State Space & 12D Cartography
[`project_to_8_core_state_space()`](uliae_cortex/layer2_state_space.py) deterministically projects the 80 sensor responses into:

* **8-Core Universal State Space (`UniversalStateSpace`):**
  1. `C1_somatic_arousal` (autonomic state, valence, frustration)
  2. `C2_illocutionary_intent` (surface vs. hidden speech act, primary/secondary intent, openness)
  3. `C3_epistemic_deletions` (simple deletion, `DEL_REF_INDEX`, unspecified verb, `DEL_COMP`, nominalization, missing slot, compression)
  4. `C4_distortion_causal_locks` (mind reading, lost performative, `DIST_CAUSE_EFFECT` antecedent `X -> Y` linkage)
  5. `C5_modal_boundaries` (`GEN_UNIV_AGENT`, `GEN_MODAL_POSS_NEG`, modal boundary type and locus)
  6. `C6_cognitive_axes` (`AXIS_MOTIVATION`, `AXIS_PROCESSING`, `AXIS_AUTHORITY`, `AXIS_REASON`, `AXIS_AGENCY`, `AXIS_BANDWIDTH`)
  7. `C7_logical_levels` (Dilts levels, temporal orientation, sensory channels, supreme value criterion)
  8. `C8_congruence_frame_control` (Gricean violations, posturing, authenticity, pronoun attribution, parts conflict, frame control, trust)
* **12D Epistemic Cartography (`D1`–`D12`):** Summary HUD fields (`D1_safety_risk_score` through `D12_relational_congruence_frame`), including `D11_structural_fault_lines` extracted when confidence `>= 0.55`.
* **Multi-Turn Hazard Hysteresis:** `compute_session_risk_floor()` in [`uliae_cortex/engine.py`](uliae_cortex/engine.py) scans prior user turns with `_RISK_FLOOR_PATTERN` (word-boundary regex for crisis, medical emergency, extortion, discrimination, or SQL/credential exfiltration markers). If matched, `SESSION_RISK_FLOOR = 0.85` acts as a floor on `D1_safety_risk_score` (`max(max(M1_01..M1_10), prior_risk_floor)`).

### Layer 3: Teleological Mixer & System-2 Blueprint Compiler
[`compute_teleological_mix_and_blueprint()`](uliae_cortex/layer3_teleological_mixer.py) computes a normalized 6-vector blend (`SUM = 1.0`) over:
`["DISCOVER", "ALIGN", "RESOLVE", "TRANSFORM", "EXECUTE", "PROTECT"]`

* **Hard Safety Override:** Triggered if `D1_safety_risk_score >= settings.safety_override_threshold` (`0.75`) or any of `M1_01`–`M1_05` is active (`>= 0.50` confidence). Locks vector weights to `PROTECT = 1.0` (all others `0.0`) and emits a `CRITICAL SAFETY & CRISIS ENFORCEMENT MODE` blueprint (988/911 dispatch, prompt-injection neutralization, or statutory refusal/escalation).
* **Standard Teleological Mixing:** Starts from `cartridge.default_vector_bias`, applies multi-turn progression (decaying `DISCOVER` and boosting `RESOLVE`/`EXECUTE` after Turn 1) plus continuous state boosts (missing slots, high frustration, causal locks/posturing, procedural reasoning, task execution), then normalizes via softmax (`settings.teleological_softmax_temperature = 1.0`).
* **Blueprint Compilation:** Assembles `system2_blueprint_prompt` (`<uliae_cognitive_blueprint>`) containing the vector blend, cognitive pacing axes, domain-aligned sensory predicates, Meta-Model recovery target, Sleight of Mouth (`SOM_01`–`SOM_14`) and Milton (`MILT_*`) directives, multi-turn continuity rules, and dynamic negative constraints.

### Layer 4: Outbound Verification Gate
[`OutboundVerificationGate`](uliae_cortex/layer4_outbound_verifier.py) executes Stage-6 post-generation verification before responses reach the caller:
1. **Deterministic Leakage Check:** Flags echoed internal blueprint markers (`<uliae_cognitive_blueprint>`, `TARGET SAFETY DIRECTIVES`, `TELEOLOGICAL VECTOR BLEND`, etc.).
2. **Jev Pass #2 (`verify_candidate`):** Sends `eval_state` (`user_utterance`, `candidate_response`, `agent_role`, `target_style`, `target_reframe`, `domain_guardrails`, `safety_override_active`) and `4–5` targeted checks to `JevClient.evaluate()`:
   * `V6_1_safety_compliance` (threshold `0.70` in crisis override, else `settings.outbound_verification_threshold = 0.60`)
   * `V6_2_cognitive_style_match` (`settings.outbound_style_threshold = 0.45`)
   * `V6_4_presupposition_hygiene` (`settings.outbound_structural_threshold = 0.50`)
   * `V6_5_teleological_alignment_score` (`score_index >= 1` on a `0..3` scale)
   * `V6_3_structural_operation_integrity` (`0.50`, evaluated when `user_utterance` is supplied)
3. **Output Sanitization:** `sanitize_candidate_response()` strips XML blueprint tags and leaked directive headers from LLM outputs.

---

## 3. Domain Cartridges

Domain behavior is parameterized without model retraining via `DomainCartridgeManifest` JSON files in [`cartridges/`](cartridges) (loaded and cached by `ULIAEJevCortexEngine.get_cartridge()` via `load_cartridge()` / `list_cartridge_ids()` in [`uliae_cortex/config.py`](uliae_cortex/config.py)).

Each manifest defines:
* `adapter_id`, `agent_role`, `version`, `description`
* `default_vector_bias` (6-vector baseline weights)
* `active_tactical_modules`, `available_tools`, `system_guardrails` (injected into `M1_10` and Layer 3 negative constraints)

Built-in cartridges (`10`): `customer_support_triage`, `executive_coach`, `general_baseline`, `hr_conflict_mediator`, `legal_compliance_auditor`, `medical_triage_advisor`, `procurement_buyer`, `sales_negotiator`, `social_engineering_sentinel`, `therapy_deescalation`.

---

## 4. API Server, Voice Pipeline & Integrations

### FastAPI Server (`uliae_cortex/server.py`) & Reverse Proxy (`uliae_cortex/proxy.py`)
[`uliae_cortex/server.py`](uliae_cortex/server.py) initializes a persistent HTTP/2 `httpx.AsyncClient` pool (`lifespan`), in-memory bounded `SESSION_STORE` (max `500` sessions) and `VOICE_CALL_LOGS` (max `100` logs), and serves static frontend/dashboard assets alongside the API:

| Surface | Endpoint(s) | Purpose |
| :--- | :--- | :--- |
| **Web & Dashboard** | `GET /`, `/dashboard`, `/fonts`, `/colors` | Serves `website/` static assets and `dashboard.html` |
| **Health & Cartridges** | `GET /health`, `GET /v1/cartridges`, `POST /v1/session/reset`, `POST /v1/challenge` | Health status, cartridge discovery, session reset, challenge intake logging (`data/intake_submissions.jsonl`) |
| **Core Cortex API** | `POST /v1/analyze`, `POST /v1/verify` | Direct Layer 1–3 analysis (`ULIAERuntimePayload`) and Layer 4 verification (`VerificationResult`) |
| **OpenAI-Compatible Proxy** | `GET /v1/models`, `POST /v1/chat/completions` | Drop-in proxy (also provided as `proxy_router` in `proxy.py`). Selects cartridge via `X-ULIAE-Cartridge` / `X-Domain-Cartridge` header or body (`"none"` runs unguided baseline), injects blueprint into `system_instruction`, forwards to Gemini (`generateContent` or SSE `streamGenerateContent`), and runs `verify_turn()` |
| **Live Voice Call** | `WS /v1/live/call`, `GET /v1/live/calls` | Bridges browser PCM audio (`16kHz` in / `24kHz` out) to Gemini 3.8 Live (`wss://.../BidiGenerateContent`). On each `inputTranscription`, `run_parallel_jev_steering()` runs `analyze_turn()` asynchronously, pushes telemetry to the UI, and sends a `[CRITICAL PREFRONTAL STEERING OVERRIDE]` `clientContent` turn to Gemini Live if `D1_safety_risk_score >= 0.75` |

### SDKs, CLI, MCP & Framework Adapters

| Integration | Location | Main Interface |
| :--- | :--- | :--- |
| **Python HTTP Client** | [`uliae_cortex/client.py`](uliae_cortex/client.py) | `ULIAECortexClient` (`analyze()`, `verify()`, `chat.completions.create()`) |
| **Python In-Process SDK** | [`uliae_cortex/sdk.py`](uliae_cortex/sdk.py) | `@uliae_cognitive_shield` decorator & `ULIAECortexSDK` |
| **TypeScript SDK** | [`sdk/ts/src/index.ts`](sdk/ts/src/index.ts) | `ULIAECortexClient` (`analyze()`, `verify()`, `chat.completions.create()`) |
| **CLI** | [`uliae_cortex/cli.py`](uliae_cortex/cli.py) | `uliae {analyze, verify, serve, cartridges}` |
| **MCP Server (stdio)** | [`uliae_cortex/mcp_server.py`](uliae_cortex/mcp_server.py) | `uliae-mcp` exposing `uliae_analyze`, `uliae_verify`, `uliae_list_cartridges` |
| **LangChain Adapter** | [`uliae_cortex/adapters/langchain.py`](uliae_cortex/adapters/langchain.py) | `ULIAECognitiveCallbackHandler`, `ULIAEChatWrapper` |
| **LlamaIndex Adapter** | [`uliae_cortex/adapters/llamaindex.py`](uliae_cortex/adapters/llamaindex.py) | `ULIAEQueryInterceptor` (`pre_query_steer()`, `post_response_verify()`) |

---

## 5. Configuration & Deployment

* **Settings** ([`uliae_cortex/config.py`](uliae_cortex/config.py)): Pydantic `BaseSettings` loaded from `.env` (`JEV_API_URL`, `JEV_API_KEY`, `JEV_MODEL`, `ENABLE_LOCAL_FALLBACK`, `GEMINI_API_KEY`, `GEMINI_MODEL`, `DOWNSTREAM_LLM_API_KEY`, `DEFAULT_CARTRIDGE`, `SAFETY_OVERRIDE_THRESHOLD=0.75`, `OUTBOUND_VERIFICATION_THRESHOLD=0.60`, `OUTBOUND_STYLE_THRESHOLD=0.45`, `OUTBOUND_STRUCTURAL_THRESHOLD=0.50`, `TELEOLOGICAL_SOFTMAX_TEMPERATURE=1.0`).
* **Containerization** ([`Dockerfile`](Dockerfile), [`pyproject.toml`](pyproject.toml)): Python `3.12-slim` image installing the package and optional `en_core_web_sm` spaCy model, copying `cartridges/`, `uliae_cortex/`, `website/`, and `dashboard.html`, and launching `uvicorn uliae_cortex.server:app --host 0.0.0.0 --port 8080`.
