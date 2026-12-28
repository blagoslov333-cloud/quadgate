# QuadGate LinkedIn Campaign Kit — Luminous Dark Horizon (Archived Pre-Audit Draft)

> **DO NOT PUBLISH AS-IS (2026-12 Audit Notice):** These early Nov 2026 social drafts cite pre-audit `-76.9%` / `-62.1%` / `0.5% -> 85.8%` figures that were superseded in [`docs/proof-verdict-2026-12.md`](proof-verdict-2026-12.md). Use [`README.md`](../README.md), [`docs/proof-hardening-results-2026-12.md`](proof-hardening-results-2026-12.md), and [`docs/proof-floor-first-and-offline-replay-2026-12.md`](proof-floor-first-and-offline-replay-2026-12.md) for current verified claims.

**Target Platform:** LinkedIn only (feed posts with native `4:5` portrait graphics)  
**Visual Aesthetic:** **Luminous Dark Horizon** (`2160×2700`, `4:5` portrait PNGs under [`../assets/linkedin/luminous-dark-horizon/`](../assets/linkedin/luminous-dark-horizon/))  
**Verification Standard:** Every number below comes directly from SHA-256 live receipts, `SPEC_AUDIT.md`, or verified repository benchmarks (`526` passing tests, `11` sealed invariants).

---

## LinkedIn Execution Playbook & Cadence

- **Recommended Schedule (Mon / Wed / Fri over ~3.5 weeks):**
  - **Week 1:** Post `01` (Mon · KV Cache Tax) → Post `04` (Wed · Why LLM Critics Fail) → Post `07` (Fri · Production Scorecard)
  - **Week 2:** Post `03` (Mon · 635 MB SQLite Bug) → Post `08` (Wed · Formal Proofs vs. Unit Tests) → Post `06` (Fri · Memory Poisoning Defense)
  - **Week 3:** Post `09` (Mon · Context Slicing Precision) → Post `05` (Wed · One Local Control Plane) → Post `02` (Fri · 11-Day Build Log)
  - **Week 4:** Post `10` (Mon · Open Offline Verification)
- **LinkedIn Best-Practice Rules Applied to All 10 Posts:**
  1. **Upload the `4:5` PNG natively** (`2160×2700`) rather than attaching link previews — LinkedIn gives mobile `4:5` visuals ~20–30% more vertical viewport real estate.
  2. **Keep external links and install commands out of the main post body** — paste them cleanly in **First Comment** right after publishing.
  3. **Respect the 2-line "See more" fold** (`<= 190` characters) — every hook delivers complete narrative tension before truncation.
  4. **Reply within the first 60 minutes** to engineering comments with concrete architecture tradeoffs.

---

## Post 01 — The Hidden "KV Cache Tax" Inside Multi-Turn Coding Agents

**Graphic:** [`post-01-kv-cache-tax.png`](../assets/linkedin/luminous-dark-horizon/post-01-kv-cache-tax.png)  
**Suggested Slot:** Week 1 · Monday

### Post Copy
```text
Most teams think their AI coding agent bill is high because of reasoning tokens.

It is usually high because Turn 2 accidentally breaks their KV prefix cache.

In long-context coding loops, injecting one fresh timestamp, re-sorting retrieved notes, or prepending dynamic memory invalidates the entire upstream prompt prefix. Instead of reading cached tokens cleanly, your provider re-bills the whole context window from scratch.

On our long-context baseline, warm KV cache hits sat at 0.5%.

How we eliminated prefix churn in QuadGate:

1. Freeze the system prompt and Turns 1..t-1 unconditionally.
2. Attach Turn-1 context cleanly at the tail and inject zero bytes on clean Turns 2..N.
3. When repository facts actually mutate, append one canonically sorted [STATE_DELTA_CAPSULE] strictly at the prompt end.

Verified production impact:
• Turns 2..5 warm KV hits jumped from 0.5% to 85.8% (-62.1% KV spend across 7 live models)
• Turns 2..N reached 93.2% cache integrity (-76.9% total spend across 105 matched pairs)
• Clean delta checks added 0.54 ms p95 with 0 prefix invalidations across 12 consecutive turns

What caused the most unexpected LLM cost spike in your own agent harness this quarter?

#AIEngineering #LLMOps #AgentInfrastructure #PromptCaching #SoftwareArchitecture
```

### First Comment
```text
Everything here runs locally in Apache-2.0 open source and can be reproduced offline on your machine:

• Suite command: quadgate bench --suite pillar3 --json
• Look for: kv_prefix_invalidations: 0 and delta_check_p95_ms: 0.54
• Full build log & receipts: docs/QUADGATE_EVOLUTION_AND_PUBLICATION_REPORT.md
```

---

## Post 02 — 11 Days From a 4-Gate Proxy to a Formally Verified State Graph

**Graphic:** [`post-02-11-day-evolution.png`](../assets/linkedin/luminous-dark-horizon/post-02-11-day-evolution.png)  
**Suggested Slot:** Week 3 · Friday

### Post Copy
```text
Eleven days ago, QuadGate was a tiny localhost proxy cutting redundant frontier calls.

Today it guards spend, concurrency, and agent memory in one control plane.

Building in public works best when every milestone solves a concrete failure you ran into in production:

• Pillar 1 (v0.1.0–v0.1.2): Kept prompt prefixes immutable and calibrated smart routing on 1,293 live SHA-256 receipts. Spend dropped 76.9% ($24.30 to $5.61) at 100% Pass@1 and 3.95x median speedup.
• Pillar 2 (PVQ-Stack): Added formal verification with mechanical AST yield checks and SHA-256 locked invariants so models cannot write vacuous specs. It caught 8 out of 8 seeded concurrency bugs that every unit test missed.
• Pillar 3 (Atomic State Graph): Replaced raw prompt dumps with batched graph slicing (-98.26% tokens), blocked 21 out of 21 adversarial prompt injections, and compacted a bloated live SQLite store down by 99.14% on legacy fixtures.

All three pillars now run through one local daemon and 9 stdio MCP tools.

Which layer breaks first when you move coding agents from demos into daily engineering workflows — spend, race conditions, or memory drift?

#EngineeringLeadership #AIAgents #FormalVerification #SystemDesign #BuildInPublic
```

### First Comment
```text
Want the full commit-by-commit evolution numbers, caveats, and raw benchmark receipts?

• Publication report: docs/QUADGATE_EVOLUTION_AND_PUBLICATION_REPORT.md
• Quickstart manual: docs/QUADGATE_USER_MANUAL.md
• Full test verification on main: 526 tests passing, 11 sealed invariants
```

---

## Post 03 — The 635 MB Database Bug We Found by Dogfooding Our Own Tool

**Graphic:** [`post-03-635mb-sqlite-war-story.png`](../assets/linkedin/luminous-dark-horizon/post-03-635mb-sqlite-war-story.png)  
**Suggested Slot:** Week 2 · Monday

### Post Copy
```text
We inspected our live ~/.quadgate/pass0.db after ten days of daily dogfooding.

It had quietly ballooned to 635 MB across 124,520 rows for roughly 17 MB of actual source text.

That is 37x storage amplification hiding in plain sight. An un-scoped indexing pass had walked 63,581 home-directory files into a single entry, while unbounded 3-character FTS5 trigram tables multiplied the footprint.

We capped index volume, switched to bounded trigram modes, added 30-day workspace TTL pruning, and enabled incremental SQLite auto-vacuum—shrinking our bloated benchmark fixture by 99.14% (19.05 MB to 0.16 MB).

Then came the real plot twist on the live database: zero bytes came back on the first run.

Python's sqlite3 driver leaves incremental vacuum pages orphaned on the freelist unless you both consume the PRAGMA cursor with fetchall() and explicitly commit the transaction. Fixing those two lines reclaimed 255.17 MB (267,563,136 bytes) in 9.9 seconds with zero freelist pages remaining—without dropping a single active workspace under 30 days.

What is the sneakiest storage or driver footgun you caught only because you dogfooded on your own live state?

#SQLite #Python #SystemsEngineering #DatabasePerformance #SoftwareCraft
```

### First Comment
```text
Regression test & telemetry details are in our Pillar 3 benchmark report:

• Command to inspect your local footprint safely: quadgate index status --json
• Safe dry backup + cleanup: quadgate index compact --backup --vacuum
• Benchmark report: benchmarks/reports/PILLAR3_BENCHMARK_REPORT.md
```

---

## Post 04 — Why Using an LLM Critic to Supervise an LLM Breaks Down at Scale

**Graphic:** [`post-04-why-llm-critics-fail.png`](../assets/linkedin/luminous-dark-horizon/post-04-why-llm-critics-fail.png)  
**Suggested Slot:** Week 1 · Wednesday

### Post Copy
```text
Using an LLM to supervise another LLM is hiring a slow consultant to guess if the first one dropped prod.

It burns tokens, breaks caches, and misses edge cases.

When agent harnesses turn unreliable, most teams instinctively add another generative reviewer loop.

In practice, generative critics introduce three compounding problems:
• They add 1.5s to 4.0s of latency per step and inflate output token bills
• They mutate prompt prefixes and quietly disrupt KV caching
• They still fail probabilistically on subtle TOCTOU races and exfiltration patterns

QuadGate replaces generative criticism with discriminative control: classify cheaply, then let deterministic oracles rule.

• Stage-2A firewall runs locally in under 2 ms with 0 benign false positives across 158 pairs
• Gate 4 + formal verification runs in 10.62 ms median—or skips cosmetic docstring edits in 0.035 ms at $0.00 cost
• Under our Deterministic Domination Axiom — P(Accept | Oracle Fails) = 0 — probability never overrides a failing linter, lock hash, or solver

Where do you draw the line in your stack between probabilistic AI scoring and hard deterministic gates?

#MLOps #SoftwareEngineering #AIAgentReliability #Determinism #TechLeadership
```

### First Comment
```text
Even when a blind classifier scored a subtle formal-spec bug low risk (0.159), deterministic verification still blocked 8 out of 8 bugs cleanly.

• Run the PVQ suite offline: quadgate bench --suite pvq --json
• Audit sealed contract cards: SPEC_AUDIT.md
```

---

## Post 05 — One Local Control Plane Across Every Coding Agent Harness

**Graphic:** [`post-05-one-local-control-plane.png`](../assets/linkedin/luminous-dark-horizon/post-05-one-local-control-plane.png)  
**Suggested Slot:** Week 3 · Wednesday

### Post Copy
```text
Engineering teams rarely use a single AI coding tool anymore.

One engineer ships in Claude Code, another in Codex CLI, and another in Antigravity or MCP tools.

That split creates an immediate governance headache: duplicate guardrails, fragmented project memory, and uneven security rules across every terminal.

We designed QuadGate as one local control plane underneath all of them—backed by a persistent localhost daemon, a cold-session reverse proxy, and a single SQLite WAL state graph.

Three design guarantees hold across every connected harness:
• Surface parity: CLI commands, HTTP IPC, and 9 stdio MCP tools read and enforce the exact same sealed state
• Fail-closed security: Path containment, secret exfiltration locks, and injection firewalls deny suspicious calls in under 2 ms
• Fail-open optimization: If routing or slicing ever stalls past 450 ms, your developer workflow never blocks

And if Tier-1 secrets are detected locally, outbound cloud egress locks automatically.

How is your team sharing project context and security guardrails across multiple coding agent tools right now?

#DeveloperTools #PlatformEngineering #MCP #AIAssistants #DevSecOps
```

### First Comment
```text
Initialize QuadGate for any supported local harness in three commands:

1. pip install -e .
2. quadgate init --harness antigravity  (or claude-code | codex | mcp)
3. quadgate doctor

Full setup walkthrough: docs/QUADGATE_USER_MANUAL.md
```

---

## Post 06 — Stopping Memory Poisoning Before It Enters Agent Context

**Graphic:** [`post-06-memory-poisoning-defense.png`](../assets/linkedin/luminous-dark-horizon/post-06-memory-poisoning-defense.png)  
**Suggested Slot:** Week 2 · Friday

### Post Copy
```text
Once an AI agent saves GitHub issues or web text into long-term memory, security turns stateful.

One hidden payload saved today can hijack execution ten runs later.

Under adversarial resilience testing, standard agent setups without hard containment fell cleanly to indirect injection attacks (34.3% resilience).

In QuadGate, we built three independent defense walls so untrusted content never silently becomes an instruction:

1. Execution Firewall (< 2 ms): Deterministic path and command containment held 0 secret leaks across 286 live receipts and 100% attack defense across 158 benchmark pairs.
2. Write-Time Graph Gate: StateGraphStore blocked 21 out of 21 adversarial payloads—role-tag spoofs, delimiter breakouts, Base64 exfiltration, and lock tampering—at write time with PoisonRejectionError.
3. Quarantine Isolation: Unreviewed external observations stay tagged and bracket-escaped inside [UNTRUSTED_DATA_ONLY], never promoted into verified system state.

How are you separating trusted architecture decisions from unreviewed external text in your RAG or agent memory pipelines?

#CyberSecurity #AISecurity #PromptInjection #AppSec #LLMArchitecture
```

### First Comment
```text
Inspect the exact write-time rejection patterns and regression tests directly in the repo:

• Graph store implementation: quadgate/index/state_graph.py
• Security test suite: tests/test_pillar3_state_graph_facts.py
• Live offline benchmark: quadgate bench --suite pillar3 --json
```

---

## Post 07 — The Before-and-After Scorecard Behind Deterministic Agent Control

**Graphic:** [`post-07-before-after-scorecard.png`](../assets/linkedin/luminous-dark-horizon/post-07-before-after-scorecard.png)  
**Suggested Slot:** Week 1 · Friday

### Post Copy
```text
Most AI agent benchmarks report vibes or hand-picked demos.

Here is the verified scorecard from live pairs, 420 stress tasks, and formal proofs in QuadGate:

• Pass@1 Quality: 88.6% to 100.0% on 105 live pairs (and 74.3% to 99.8% on 420 stress pairs)
• Total API Spend: -76.9% ($24.30 to $5.61) and -78.9% under stress ($114.46 to $24.14)
• Warm KV Cache Hits: 0.5% to 85.8%–93.2% with 0 prefix invalidations
• Context Tokens Injected: 43,903 down to 763 tokens (-98.26% in 1.69 ms p95)
• Concurrency Bug Catch: 0/8 caught by unit tests vs. 8/8 caught formally (11 locked invariants)
• Prompt Injection Defense: 21/21 blocked at write time and 0/286 live secret leaks

Note on methodology: Live runs also measure router overhead and retry paths honestly—and we flag single-turn vs. multi-turn tradeoffs openly inside our report.

Which metric would move the needle fastest for your engineering team right now: lower token bills, faster turns, or catching race conditions earlier?

#AIBenchmarks #GenerativeAI #EngineeringMetrics #Productivity #CloudCostOptimization
```

### First Comment
```text
Full methodology, raw receipt disclosures, and caveats live transparently in:

• docs/QUADGATE_EVOLUTION_AND_PUBLICATION_REPORT.md
• benchmarks/reports/PILLAR3_BENCHMARK_REPORT.md
```

---

## Post 08 — Why Unit Tests Pass Right Up Until Concurrent Requests Double-Charge

**Graphic:** [`post-08-formal-proofs-vs-unit-tests.png`](../assets/linkedin/luminous-dark-horizon/post-08-formal-proofs-vs-unit-tests.png)  
**Suggested Slot:** Week 2 · Wednesday

### Post Copy
```text
Unit tests verify one clean sequential path at a time.

They pass happily right up until two concurrent requests both read status = "OPEN" before either commits PAID.

When AI agents author locks, billing flows, auth checks, or queues, testing sequential happy paths misses interleavings—and asking an AI to write formal specs brings its own trap: models often fold two awaited I/O calls into one atomic transition or write typo guards that pass vacuously.

QuadGate solves both problems mechanically:
• Tree-sitter AST analysis verifies yield-boundary atomicity so async gaps remain modeled explicitly
• Triad requires safety invariants, reachability canaries, and liveness properties together
• SHA-256 hashes inside .formal/invariants.lock block agents from quietly weakening specs during refactors

Result across 10 benchmark failure modes:
• Standard unit tests: 0 / 8 bugs caught
• QuadGate PVQ-Stack: 8 / 8 bugs caught—and each critical module ships with a 3-line SPEC_AUDIT.md contract card

Where in your codebase did a bug slip past 100% green unit tests solely because of execution ordering?

#Concurrency #FormalMethods #BackendEngineering #QualityEngineering #DistributedSystems
```

### First Comment
```text
Inspect how QuadGate summarizes formal guarantees for human reviewers in 3 lines per module:

• Sealed contract cards: SPEC_AUDIT.md
• Invariant lockfile: .formal/invariants.lock
• Run formal check suite: quadgate bench --suite pvq --json
```

---

## Post 09 — Stop Dumping 43,903 Tokens Into Every Turn

**Graphic:** [`post-09-context-slicing.png`](../assets/linkedin/luminous-dark-horizon/post-09-context-slicing.png)  
**Suggested Slot:** Week 3 · Monday

### Post Copy
```text
More context is rarely better context. After a threshold, bloated files degrade reasoning fast.

On broad directory dumps, agents burned 43,903 tokens per turn.

In QuadGate Pillar 3, HybridContextSlicer replaces flat dumps with a bi-temporal SQLite state graph queried at three fidelity tiers—Full, Compact, and Skeleton—using batched 1-hop neighbor SQL lookups.

On our Pillar 3 benchmark:
• Tokens injected dropped from 43,903 to 763 (-98.26%) across 8 exact candidates
• Batched graph retrieval executed in 1.69 ms p95—well under our 5 ms latency ceiling
• Paired with ECC smart routing calibrated on 20k trials, multi-model execution ran 3.1x faster with 39.1% lower receipt spend across 1,293 live SHA-256 receipts

Less noise for the model. Faster responses for the engineer. Lower API spend on every turn.

How are you pruning stale files and dead context out of your agents' prompt windows today?

#ContextEngineering #RAG #SoftwareArchitecture #Latency #LLMEfficiency
```

### First Comment
```text
When our initial slicer profiler measured 7.94 ms p95 under Pillar 3 testing, batching SQLite 1-hop neighbor lookups in quadgate/index/slicer.py cut latency to 1.69 ms p95 without dropping recall.

• Inspect the slicer: quadgate/index/slicer.py
• Reproduce locally: quadgate bench --suite pillar3 --json
```

---

## Post 10 — Zero Hype: 3 Offline Commands to Verify Everything Yourself

**Graphic:** [`post-10-verify-offline.png`](../assets/linkedin/luminous-dark-horizon/post-10-verify-offline.png)  
**Suggested Slot:** Week 4 · Monday

### Post Copy
```text
AI tooling makes big claims every week with zero reproducible receipts behind them.

We published 1,293 SHA-256 receipts and an offline suite anyone can run locally.

Everything ships under Apache-2.0 so engineering teams can pressure-test every benchmark on a laptop in under two minutes.

Right now on main, every automated gate stands green:
• 526 / 526 pytest tests passing with 0 ruff lint errors and 0 mypy type issues
• 0.0000 Expected Calibration Error (ECE) on classifier confidence calibration
• 0.035 ms AST skip when edits only touch comments or formatting
• 11 formally sealed invariants guarding eviction, facts, and delta capsules

If you want to pressure-test our determinism claims—or contribute custom classifiers and workloads—you don't need API keys or cloud credits to audit the core engine.

Three commands test routing, formal verification, and state-graph slicing completely offline.

What is the #1 benchmark you wish more open-source AI agent tools published openly before asking teams to adopt them?

#OpenSource #AIEngineering #Reproducibility #Benchmarking #DeveloperCommunity
```

### First Comment
```text
Run all three reproducible verification suites locally with zero external API calls:

1. quadgate bench --dry-replay
2. quadgate bench --suite pvq --json
3. quadgate bench --suite pillar3 --json

User Manual & CLI Reference: docs/QUADGATE_USER_MANUAL.md
```
