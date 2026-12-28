"""Code-level async property shims (fast-check Promise scheduler & Hypothesis stateful runner)."""

from __future__ import annotations

import datetime as dt
import hashlib
import importlib
import importlib.util
import json
import os
import random
import re
import shutil
import subprocess
import tempfile
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field

from quadgate.contracts import (
    GateType,
    GateVerdict,
    ModelTier,
    SolverBackend,
    VerdictAction,
    VerificationReceipt,
    VerificationStatus,
    VerificationTier,
    ViolationReceipt,
    deterministic_domination_allows,
)

SYNC_GATE4_BUDGET_MS = 500.0

_NODE_RUNNER_JS = r"""
import fs from "node:fs";
import path from "node:path";
import { createRequire } from "node:module";
import { pathToFileURL } from "node:url";

const cfg = JSON.parse(process.env.PVQ_FC_CONFIG || "{}");
const startMs = performance.now();
const budgetMs = Math.min(Math.max(Number(cfg.budgetMs || 450), 10), 5000);
const maxRuns = Math.max(Number(cfg.maxRuns || 24), 1);
const baseSeed = Number.isFinite(Number(cfg.seed)) ? (Number(cfg.seed) | 0) : 0;

function mulberry32(a) {
  let t = a >>> 0;
  return function () {
    t = (t + 0x6d2b79f5) >>> 0;
    let r = Math.imul(t ^ (t >>> 15), 1 | t);
    r = (r + Math.imul(r ^ (r >>> 7), 61 | r)) ^ r;
    return ((r ^ (r >>> 14)) >>> 0) / 4294967296;
  };
}

async function loadPropertyFn(targetPath, isCjs) {
  let mod;
  if (isCjs) {
    const req = createRequire(import.meta.url);
    mod = req(targetPath);
  } else {
    mod = await import(pathToFileURL(targetPath).href);
  }
  if (typeof mod === "function") return mod;
  if (mod && typeof mod.property === "function") return mod.property;
  if (mod && typeof mod.default === "function") return mod.default;
  if (mod && typeof mod.check === "function") return mod.check;
  if (mod && typeof mod.run === "function") return mod.run;
  if (mod && typeof mod === "object") {
    for (const val of Object.values(mod)) {
      if (typeof val === "function") return val;
    }
  }
  throw new Error("No callable property/default/check/run function exported from target.");
}

async function runEmbeddedIteration(propFn, seed, choiceOverrides) {
  const rng = mulberry32(seed);
  const queue = [];
  const choices = [];
  const trace = [];
  let nextId = 0;
  let activeAsync = 0;

  async function flushMicrotasks() {
    for (let i = 0; i < 6; i++) {
      await Promise.resolve();
    }
  }

  const scheduler = {
    schedule(promiseFactoryOrPromise, label = "task") {
      return new Promise((resolveOuter, rejectOuter) => {
        queue.push({
          id: nextId++,
          label: String(label || "task"),
          target: promiseFactoryOrPromise,
          resolveOuter,
          rejectOuter,
        });
      });
    },
    scheduleFunction(fn) {
      return (...args) => scheduler.schedule(() => fn(...args), fn?.name || "fn");
    },
    scheduleSequence(items) {
      let done = false;
      let faulty = false;
      const list = Array.isArray(items) ? items : [];
      const task = (async () => {
        for (let i = 0; i < list.length; i++) {
          const item = list[i];
          const label =
            typeof item === "function"
              ? item.name || `seq_${i}`
              : item?.label || `seq_${i}`;
          const builder = typeof item === "function" ? item : item?.builder;
          try {
            await scheduler.schedule(builder, label);
          } catch (err) {
            faulty = true;
            throw err;
          }
        }
        done = true;
      })();
      return {
        get done() {
          return done;
        },
        get faulty() {
          return faulty;
        },
        task,
        then(onFulfilled, onRejected) {
          return task.then(onFulfilled, onRejected);
        },
      };
    },
    count() {
      return queue.length;
    },
    report() {
      return trace.slice();
    },
    async waitAll() {
      await flushMicrotasks();
      let stepIndex = 0;
      while (queue.length > 0 || activeAsync > 0) {
        if (performance.now() - startMs > budgetMs) {
          throw new Error(`__PVQ_BUDGET_EXCEEDED__: ${budgetMs}ms`);
        }
        if (queue.length === 0) {
          await new Promise((r) =>
            typeof setImmediate === "function" ? setImmediate(r) : setTimeout(r, 0),
          );
          await flushMicrotasks();
          continue;
        }
        const qLen = queue.length;
        let idx;
        if (Array.isArray(choiceOverrides) && stepIndex < choiceOverrides.length) {
          idx = Math.max(0, Math.min(Number(choiceOverrides[stepIndex]) | 0, qLen - 1));
        } else {
          idx = Math.floor(rng() * qLen);
        }
        choices.push(idx);
        const task = queue.splice(idx, 1)[0];
        trace.push({
          step: stepIndex,
          label: task.label,
          queue_len: qLen,
          picked_index: idx,
          preempted: idx !== 0,
        });
        stepIndex += 1;
        activeAsync += 1;
        let p;
        try {
          p =
            typeof task.target === "function"
              ? Promise.resolve().then(() => task.target())
              : Promise.resolve(task.target);
        } catch (syncErr) {
          p = Promise.reject(syncErr);
        }
        p.then(
          (val) => {
            activeAsync -= 1;
            task.resolveOuter(val);
          },
          (err) => {
            activeAsync -= 1;
            task.rejectOuter(err);
          },
        );
        await flushMicrotasks();
      }
    },
  };

  try {
    const res = await propFn(scheduler);
    if (res === false) {
      return {
        passed: false,
        error: "Property returned false.",
        choices,
        trace,
      };
    }
    return { passed: true, choices, trace };
  } catch (err) {
    return {
      passed: false,
      error: err instanceof Error ? err.message : String(err),
      choices,
      trace,
    };
  }
}

async function ddminShrink(propFn, seed, failingChoices, initialTrace) {
  const nonZero = [];
  for (let i = 0; i < failingChoices.length; i++) {
    if (failingChoices[i] !== 0) nonZero.push(i);
  }
  if (nonZero.length === 0) {
    return { choices: failingChoices, trace: initialTrace };
  }

  let bestSubset = nonZero.slice();
  let bestTrace = initialTrace;

  async function reproduces(subset) {
    if (performance.now() - startMs > budgetMs * 0.88) return false;
    const keep = new Set(subset);
    const candidateChoices = failingChoices.map((c, idx) => (keep.has(idx) ? c : 0));
    const outcome = await runEmbeddedIteration(propFn, seed, candidateChoices);
    if (!outcome.passed && !String(outcome.error || "").startsWith("__PVQ_BUDGET_EXCEEDED__")) {
      bestTrace = outcome.trace;
      return true;
    }
    return false;
  }

  // Fast check: does zero-preemption (all FIFO) already fail?
  if (await reproduces([])) {
    return { choices: failingChoices.map(() => 0), trace: bestTrace };
  }

  let n = 2;
  const shrinkStartMs = performance.now();
  const shrinkBudgetMs = Math.max(40, budgetMs - (shrinkStartMs - startMs));
  while (bestSubset.length >= 2 && performance.now() - shrinkStartMs <= shrinkBudgetMs) {
    const chunkSize = Math.ceil(bestSubset.length / n);
    let reduced = false;
    for (let i = 0; i < bestSubset.length; i += chunkSize) {
      const complement = bestSubset.slice(0, i).concat(bestSubset.slice(i + chunkSize));
      if (await reproduces(complement)) {
        bestSubset = complement;
        n = Math.max(2, n - 1);
        reduced = true;
        break;
      }
    }
    if (!reduced) {
      if (n >= bestSubset.length) break;
      n = Math.min(bestSubset.length, n * 2);
    }
  }

  const keep = new Set(bestSubset);
  const finalChoices = failingChoices.map((c, idx) => (keep.has(idx) ? c : 0));
  const finalOutcome = await runEmbeddedIteration(propFn, seed, finalChoices);
  return {
    choices: finalChoices,
    trace: finalOutcome.trace.length > 0 ? finalOutcome.trace : bestTrace,
  };
}

async function runNativeFastCheck(propFn, fcPath) {
  const req = createRequire(import.meta.url);
  const fc = req(fcPath);
  const recorded = [];
  let failingSeed = baseSeed;
  const out = await fc.check(
    fc.asyncProperty(fc.scheduler(), async (rawScheduler) => {
      recorded.length = 0;
      const wrapped = {
        schedule(target, label = "task") {
          recorded.push({ step: recorded.length, label: String(label || "task"), preempted: false });
          if (typeof target === "function") {
            return rawScheduler.scheduleFunction(target)();
          }
          return rawScheduler.schedule(Promise.resolve(target), label);
        },
        scheduleFunction: rawScheduler.scheduleFunction.bind(rawScheduler),
        scheduleSequence: rawScheduler.scheduleSequence.bind(rawScheduler),
        waitAll: () => rawScheduler.waitAll(),
        count: () => rawScheduler.count(),
        report: () => rawScheduler.report(),
      };
      const res = await propFn(wrapped);
      if (res === false) {
        throw new Error("Property returned false.");
      }
    }),
    { seed: baseSeed, numRuns: maxRuns, endOnFailure: false },
  );
  if (out.failed) {
    failingSeed = Number.isFinite(out.seed) ? out.seed : baseSeed;
    const reportTrace = Array.isArray(recorded) ? recorded : [];
    const errText = out.errorInstance ? out.errorInstance.message : String(out.error || "Property failed.");
    return {
      passed: false,
      mode: "native",
      seed: failingSeed,
      runs_executed: out.numRuns || 1,
      states_explored: reportTrace.length,
      counterexample_trace: reportTrace,
      shrunk_steps: reportTrace.map((t) => t.label),
      failure_reason: errText,
    };
  }
  return {
    passed: true,
    mode: "native",
    seed: baseSeed,
    runs_executed: out.numRuns || maxRuns,
    states_explored: maxRuns,
    counterexample_trace: [],
    shrunk_steps: [],
    failure_reason: null,
  };
}

async function main() {
  const propFn = await loadPropertyFn(cfg.targetPath, Boolean(cfg.isCjs));
  if (cfg.fcPath) {
    try {
      const nativeRes = await runNativeFastCheck(propFn, cfg.fcPath);
      process.stdout.write(JSON.stringify(nativeRes));
      return;
    } catch (_err) {
      // Fall back cleanly to embedded scheduler if native fast-check invocation fails on target shape
    }
  }

  let runsExecuted = 0;
  let statesExplored = 0;
  const loopStartMs = performance.now();
  const loopBudgetMs = Math.max(40, budgetMs - (loopStartMs - startMs));
  for (let i = 0; i < maxRuns; i++) {
    if (i > 0 && performance.now() - loopStartMs > loopBudgetMs) {
      break;
    }
    const iterSeed = (baseSeed + i) | 0;
    const outcome = await runEmbeddedIteration(propFn, iterSeed, null);
    runsExecuted += 1;
    statesExplored += outcome.trace.length;
    if (!outcome.passed) {
      if (String(outcome.error || "").startsWith("__PVQ_BUDGET_EXCEEDED__")) {
        process.stdout.write(
          JSON.stringify({
            passed: false,
            mode: "embedded_shim",
            timed_out: true,
            seed: iterSeed,
            runs_executed: runsExecuted,
            states_explored: statesExplored,
            counterexample_trace: outcome.trace,
            shrunk_steps: outcome.trace.map((t) => t.label),
            failure_reason: outcome.error,
          }),
        );
        return;
      }
      const shrunk = await ddminShrink(propFn, iterSeed, outcome.choices, outcome.trace);
      process.stdout.write(
        JSON.stringify({
          passed: false,
          mode: "embedded_shim",
          timed_out: false,
          seed: iterSeed,
          runs_executed: runsExecuted,
          states_explored: statesExplored,
          counterexample_trace: shrunk.trace,
          shrunk_steps: shrunk.trace.map((t) => t.label),
          failure_reason: outcome.error,
        }),
      );
      return;
    }
  }

  process.stdout.write(
    JSON.stringify({
      passed: true,
      mode: "embedded_shim",
      timed_out: false,
      seed: baseSeed,
      runs_executed: runsExecuted,
      states_explored: statesExplored,
      counterexample_trace: [],
      shrunk_steps: [],
      failure_reason: null,
    }),
  );
}

main().catch((err) => {
  process.stdout.write(
    JSON.stringify({
      passed: false,
      mode: "embedded_shim",
      timed_out: false,
      seed: baseSeed,
      runs_executed: 0,
      states_explored: 0,
      counterexample_trace: [],
      shrunk_steps: [],
      failure_reason: err instanceof Error ? err.message : String(err),
      error: err instanceof Error ? err.message : String(err),
    }),
  );
});
"""



class PropertyRunResult(BaseModel):
    """Structured outcome of a bounded async interleaving or stateful property check."""

    model_config = ConfigDict(extra="forbid")

    passed: bool
    backend: SolverBackend
    mode: Literal["native", "embedded_shim", "unavailable"] = "embedded_shim"
    seed: int = 0
    runs_executed: int = Field(default=0, ge=0)
    states_explored: int = Field(default=0, ge=0)
    latency_ms: float = Field(default=0.0, ge=0.0)
    timed_out: bool = False
    counterexample_trace: list[dict[str, Any]] = Field(default_factory=list)
    shrunk_steps: list[Any] = Field(default_factory=list)
    failure_reason: str | None = None
    replay_command: str | None = None
    error: str | None = None
    diagnostic: str | None = None
    receipt: VerificationReceipt | None = None


def _probe_node_version(node_bin: str) -> str | None:
    try:
        proc = subprocess.run(
            [node_bin, "--version"],
            capture_output=True,
            text=True,
            timeout=1.0,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode == 0:
        version = proc.stdout.strip()
        return version or None
    return None


_FAST_CHECK_PATH_CACHE: dict[tuple[str, str], str | None] = {}


def _probe_fast_check_path(node_bin: str, workspace_root: Path | str | None) -> str | None:
    ws_key = ""
    ws_path: Path | None = None
    if workspace_root is not None:
        ws_path = Path(workspace_root)
        ws_key = str(ws_path.resolve()) if ws_path.exists() else str(ws_path)
    cache_key = (node_bin, ws_key)
    if cache_key in _FAST_CHECK_PATH_CACHE:
        return _FAST_CHECK_PATH_CACHE[cache_key]

    env = os.environ.copy()
    if ws_path is not None:
        nm_path = ws_path / "node_modules"
        if nm_path.is_dir():
            existing = env.get("NODE_PATH", "")
            env["NODE_PATH"] = f"{nm_path}{os.pathsep}{existing}" if existing else str(nm_path)
    cwd = str(ws_path) if ws_path is not None and ws_path.is_dir() else None
    script = (
        "try { console.log(require.resolve('fast-check')); } "
        "catch (e) { process.exit(2); }"
    )
    resolved_path: str | None = None
    try:
        proc = subprocess.run(
            [node_bin, "-e", script],
            capture_output=True,
            text=True,
            timeout=1.0,
            cwd=cwd,
            env=env,
            check=False,
        )
        if proc.returncode == 0:
            resolved = proc.stdout.strip().splitlines()
            resolved_path = resolved[0].strip() if resolved else None
    except (OSError, subprocess.SubprocessError):
        resolved_path = None
    _FAST_CHECK_PATH_CACHE[cache_key] = resolved_path
    return resolved_path


def probe_property_runtimes(workspace_root: Path | str | None = None) -> dict[str, Any]:
    """Probe Node.js, fast-check, and Python hypothesis availability without crashing."""
    node_bin = shutil.which("node")
    node_version = _probe_node_version(node_bin) if node_bin else None
    node_available = bool(node_bin)
    node_diag = (
        f"Node.js {node_version or 'detected'} available at {node_bin}."
        if node_available
        else "Node.js binary ('node') was not found on PATH; install Node.js >= 18 to enable JS/TS async interleaving."
    )

    fc_path = _probe_fast_check_path(node_bin, workspace_root) if node_bin else None
    if not node_available:
        fc_effective = "unavailable"
        fc_diag = (
            "fast-check requires Node.js ('node' missing on PATH). "
            "Install Node.js >= 18 and optionally run 'npm install --save-dev fast-check'."
        )
    elif fc_path:
        fc_effective = "fast_check"
        fc_diag = f"fast-check resolved natively at {fc_path}."
    else:
        fc_effective = "embedded_node_scheduler"
        fc_diag = (
            "fast-check package not found globally or in local node_modules; "
            "using embedded deterministic seeded fc.scheduler()-compatible Node.js shim "
            "(install via 'npm install --save-dev fast-check' for native fast-check)."
        )

    try:
        hyp_spec = importlib.util.find_spec("hypothesis")
    except (ImportError, ValueError):
        hyp_spec = None
    hyp_available = hyp_spec is not None
    hyp_origin = getattr(hyp_spec, "origin", None) if hyp_spec is not None else None
    if hyp_available:
        hyp_effective = "hypothesis"
        hyp_diag = f"Python hypothesis package available at {hyp_origin or 'site-packages'}."
    else:
        hyp_effective = "embedded_python_stateful"
        hyp_diag = (
            "Python hypothesis package not installed; using embedded deterministic seeded "
            "stateful rule-runner and ddmin shrinker (install via 'pip install hypothesis' for native RuleBasedStateMachine)."
        )

    return {
        "sync_tier1_budget_ms": SYNC_GATE4_BUDGET_MS,
        "tier": VerificationTier.SYNC_TIER1.value,
        "ready": True,
        "node": {
            "available": node_available,
            "installed": node_available,
            "path": node_bin,
            "version": node_version,
            "diagnostic": node_diag,
        },
        "fast_check": {
            "available": bool(fc_path),
            "native_available": bool(fc_path),
            "installed": bool(fc_path),
            "fallback_available": node_available,
            "ready": node_available,
            "effective_backend": fc_effective,
            "path": fc_path,
            "tier": VerificationTier.SYNC_TIER1.value,
            "diagnostic": fc_diag,
        },
        "hypothesis": {
            "available": hyp_available,
            "native_available": hyp_available,
            "installed": hyp_available,
            "fallback_available": True,
            "ready": True,
            "effective_backend": hyp_effective,
            "path": hyp_origin,
            "tier": VerificationTier.SYNC_TIER1.value,
            "diagnostic": hyp_diag,
        },
        "diagnostics": [node_diag, fc_diag, hyp_diag],
    }


def _compute_workspace_hash(workspace_root: Path | str | None) -> str:
    real_norm = os.path.normcase(os.path.realpath(str(Path(workspace_root or "."))))
    return hashlib.blake2b(real_norm.encode("utf-8"), digest_size=16).hexdigest()


def _build_property_receipt(
    *,
    workspace_root: Path | str | None,
    fn_name: str,
    fn_ast_hash: str | None,
    solver: SolverBackend,
    status: VerificationStatus,
    latency_ms: float,
    seed: int,
    error: str | None = None,
) -> VerificationReceipt:
    ws_hash = _compute_workspace_hash(workspace_root)
    resolved_ast_hash = fn_ast_hash or hashlib.blake2b(
        f"{solver.value}:{fn_name}".encode(),
        digest_size=16,
    ).hexdigest()
    payload = {
        "workspace_hash": ws_hash,
        "fn_name": fn_name,
        "fn_ast_hash": resolved_ast_hash,
        "solver": solver.value,
        "tier": VerificationTier.SYNC_TIER1.value,
        "status": status.value,
        "seed": seed,
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    receipt_sha = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return VerificationReceipt(
        receipt_id=f"pvq-t1-{solver.value}-{receipt_sha[:12]}",
        workspace_hash=ws_hash,
        fn_name=fn_name,
        fn_ast_hash=resolved_ast_hash,
        solver=solver,
        tier=VerificationTier.SYNC_TIER1,
        status=status,
        latency_ms=latency_ms,
        seed=seed,
        receipt_sha256=receipt_sha,
        error=error,
        created_at_iso=dt.datetime.now(dt.UTC).isoformat(),
    )


def _is_existing_file(candidate: str | Path) -> Path | None:
    if isinstance(candidate, Path):
        try:
            return candidate if candidate.is_file() else None
        except OSError:
            return None
    if "\n" in candidate or len(candidate) > 260:
        return None
    try:
        p = Path(candidate)
        return p if p.is_file() else None
    except OSError:
        return None


def _normalize_js_ts_source(source: str) -> tuple[str, bool]:
    """Return `(wrapped_source, is_cjs)` for inline JS/TS target snippets."""
    stripped = source.strip()
    if "module.exports" in stripped or re.search(r"\bexports\.", stripped):
        return stripped, True
    if re.search(r"^\s*export\s+", stripped, re.MULTILINE):
        return stripped, False
    if re.search(r"\b(?:async\s+)?function\s+(property|check|run)\b", stripped):
        match = re.search(r"\b(?:async\s+)?function\s+(property|check|run)\b", stripped)
        assert match is not None
        fn = match.group(1)
        return f"{stripped}\nexport {{ {fn} as property }};\n", False
    if re.match(r"^(?:async\s*)?\([^)]*\)\s*=>", stripped):
        return f"export const property = {stripped};\n", False
    return f"export async function property(s: any): Promise<any> {{\n{stripped}\n}}\n", False


def _sync_budget_ceiling_ms() -> float:
    raw_override = os.environ.get("QUADGATE_PVQ_SYNC_BUDGET_MS", "").strip()
    if raw_override:
        try:
            return min(max(float(raw_override), SYNC_GATE4_BUDGET_MS), 5000.0)
        except ValueError:
            pass
    if os.environ.get("CI", "").lower() in {"1", "true", "yes"}:
        return 2000.0
    return SYNC_GATE4_BUDGET_MS


class FastCheckSchedulerRunner:
    """Bounded Gate 4 synchronous JS/TS async interleaving runner (`< 500 ms` budget)."""

    def __init__(
        self,
        *,
        timeout_ms: float = 450.0,
        max_runs: int = 24,
        workspace_root: Path | str | None = None,
    ) -> None:
        self.timeout_ms = min(max(float(timeout_ms), 1.0), _sync_budget_ceiling_ms())
        self.max_runs = max(int(max_runs), 1)
        self.workspace_root = workspace_root

    def run(
        self,
        target: str | Path,
        *,
        seed: int = 0,
        max_runs: int | None = None,
        timeout_ms: float | None = None,
        fn_name: str = "async_target",
        fn_ast_hash: str | None = None,
        workspace_root: Path | str | None = None,
    ) -> PropertyRunResult:
        """Execute JS/TS async interleaving checks with deterministic seed replay and ddmin shrinking."""
        t0 = time.perf_counter()
        ws = workspace_root if workspace_root is not None else self.workspace_root
        eff_timeout_ms = min(
            max(float(timeout_ms if timeout_ms is not None else self.timeout_ms), 1.0),
            _sync_budget_ceiling_ms(),
        )
        eff_max_runs = max(int(max_runs if max_runs is not None else self.max_runs), 1)

        node_bin = shutil.which("node")
        if not node_bin:
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            err_msg = "Node.js binary ('node') is not available on PATH."
            diag = (
                "Install Node.js (>= 18) and optionally 'npm install --save-dev fast-check' "
                "to enable Gate 4 JS/TS async interleaving verification."
            )
            receipt = _build_property_receipt(
                workspace_root=ws,
                fn_name=fn_name,
                fn_ast_hash=fn_ast_hash,
                solver=SolverBackend.FAST_CHECK,
                status=VerificationStatus.ERROR,
                latency_ms=elapsed_ms,
                seed=seed,
                error=err_msg,
            )
            return PropertyRunResult(
                passed=False,
                backend=SolverBackend.FAST_CHECK,
                mode="unavailable",
                seed=seed,
                latency_ms=elapsed_ms,
                error=err_msg,
                diagnostic=diag,
                failure_reason=err_msg,
                receipt=receipt,
            )

        fc_path = _probe_fast_check_path(node_bin, ws)
        replay_cmd = (
            f"python -c \"from quadgate.pvq.property_shims import FastCheckSchedulerRunner; "
            f"FastCheckSchedulerRunner().run(..., seed={seed}, max_runs=1)\""
        )

        with tempfile.TemporaryDirectory(prefix="pvq_fc_") as tmp_dir:
            tmp_path = Path(tmp_dir)
            runner_path = tmp_path / "runner.mjs"
            runner_path.write_text(_NODE_RUNNER_JS, encoding="utf-8")

            existing_file = _is_existing_file(target)
            if existing_file is not None:
                target_path = existing_file.resolve()
                is_cjs = target_path.suffix.lower() in {".cjs", ".cts"}
            else:
                wrapped_src, is_cjs = _normalize_js_ts_source(str(target))
                target_path = tmp_path / ("target.cts" if is_cjs else "target.mts")
                target_path.write_text(wrapped_src, encoding="utf-8")

            env = os.environ.copy()
            env["PVQ_FC_CONFIG"] = json.dumps(
                {
                    "targetPath": str(target_path),
                    "isCjs": is_cjs,
                    "seed": int(seed),
                    "maxRuns": eff_max_runs,
                    "budgetMs": max(10.0, eff_timeout_ms * 0.85),
                    "fcPath": fc_path,
                }
            )
            if ws is not None:
                nm_path = Path(ws) / "node_modules"
                if nm_path.is_dir():
                    existing_np = env.get("NODE_PATH", "")
                    env["NODE_PATH"] = (
                        f"{nm_path}{os.pathsep}{existing_np}" if existing_np else str(nm_path)
                    )

            proc = subprocess.Popen(
                [node_bin, str(runner_path)],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                env=env,
            )
            try:
                stdout, stderr = proc.communicate(timeout=eff_timeout_ms / 1000.0)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                timeout_msg = (
                    f"Node.js fast-check scheduler timed out after {eff_timeout_ms:.0f} ms "
                    "Gate 4 synchronous budget and subprocess was killed."
                )
                receipt = _build_property_receipt(
                    workspace_root=ws,
                    fn_name=fn_name,
                    fn_ast_hash=fn_ast_hash,
                    solver=SolverBackend.FAST_CHECK,
                    status=VerificationStatus.FAILED,
                    latency_ms=elapsed_ms,
                    seed=seed,
                    error=timeout_msg,
                )
                return PropertyRunResult(
                    passed=False,
                    backend=SolverBackend.FAST_CHECK,
                    mode="native" if fc_path else "embedded_shim",
                    seed=seed,
                    latency_ms=elapsed_ms,
                    timed_out=True,
                    failure_reason=timeout_msg,
                    replay_command=replay_cmd,
                    error=timeout_msg,
                    receipt=receipt,
                )

        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        raw_out = (stdout or "").strip()
        parsed: dict[str, Any] | None = None
        if raw_out:
            try:
                parsed = json.loads(raw_out)
            except json.JSONDecodeError:
                parsed = None

        if not isinstance(parsed, dict):
            err_msg = (stderr or raw_out or f"Node.js exited with code {proc.returncode}.").strip()
            receipt = _build_property_receipt(
                workspace_root=ws,
                fn_name=fn_name,
                fn_ast_hash=fn_ast_hash,
                solver=SolverBackend.FAST_CHECK,
                status=VerificationStatus.ERROR,
                latency_ms=elapsed_ms,
                seed=seed,
                error=err_msg,
            )
            return PropertyRunResult(
                passed=False,
                backend=SolverBackend.FAST_CHECK,
                mode="native" if fc_path else "embedded_shim",
                seed=seed,
                latency_ms=elapsed_ms,
                error=err_msg,
                failure_reason=err_msg,
                replay_command=replay_cmd,
                receipt=receipt,
            )

        passed = bool(parsed.get("passed", False))
        timed_out = bool(parsed.get("timed_out", False))
        failing_seed = int(parsed.get("seed", seed))
        mode_raw = str(parsed.get("mode") or ("native" if fc_path else "embedded_shim"))
        mode: Literal["native", "embedded_shim", "unavailable"] = (
            "native" if mode_raw == "native" else "embedded_shim"
        )
        failure_reason = parsed.get("failure_reason")
        err_text = parsed.get("error")
        status = VerificationStatus.PROVISIONAL_PASS if passed else VerificationStatus.FAILED
        replay_cmd_final = (
            f"FastCheckSchedulerRunner().run(target, seed={failing_seed}, max_runs=1)"
        )
        receipt = _build_property_receipt(
            workspace_root=ws,
            fn_name=fn_name,
            fn_ast_hash=fn_ast_hash,
            solver=SolverBackend.FAST_CHECK,
            status=status,
            latency_ms=elapsed_ms,
            seed=failing_seed,
            error=None if passed else (failure_reason or err_text),
        )
        return PropertyRunResult(
            passed=passed,
            backend=SolverBackend.FAST_CHECK,
            mode=mode,
            seed=failing_seed,
            runs_executed=int(parsed.get("runs_executed", 0)),
            states_explored=int(parsed.get("states_explored", 0)),
            latency_ms=elapsed_ms,
            timed_out=timed_out,
            counterexample_trace=list(parsed.get("counterexample_trace") or []),
            shrunk_steps=list(parsed.get("shrunk_steps") or []),
            failure_reason=failure_reason,
            replay_command=replay_cmd_final,
            error=err_text,
            receipt=receipt,
        )


_FnT = TypeVar("_FnT", bound=Callable[..., Any])


class StatefulMachine:
    """Lightweight base class for deterministic seeded stateful property workflows."""

    def state_snapshot(self) -> dict[str, Any]:
        """Return a JSON-safe snapshot of public instance state for counterexample traces."""
        snap: dict[str, Any] = {}
        for key, val in vars(self).items():
            if key.startswith("_") or callable(val):
                continue
            if isinstance(val, (str, int, float, bool)) or val is None:
                snap[key] = val
            elif isinstance(val, (list, tuple, dict, set)):
                try:
                    json.dumps(val, default=str)
                    snap[key] = val if not isinstance(val, set) else sorted(val, key=str)
                except TypeError:
                    snap[key] = repr(val)
            else:
                snap[key] = repr(val)
        return snap


def stateful_rule(**param_domains: Sequence[Any] | Callable[[random.Random], Any]) -> Callable[[_FnT], _FnT]:
    """Mark a method on a stateful machine as an executable transition rule."""

    def _decorator(fn: _FnT) -> _FnT:
        fn.__dict__["_pvq_is_rule"] = True
        fn.__dict__["_pvq_rule_params"] = dict(param_domains)
        return fn

    return _decorator


def stateful_precondition(predicate: Callable[[Any], bool]) -> Callable[[_FnT], _FnT]:
    """Attach a precondition guard `(self) -> bool` to a stateful rule method."""

    def _decorator(fn: _FnT) -> _FnT:
        existing = list(getattr(fn, "_pvq_preconditions", []))
        existing.append(predicate)
        fn.__dict__["_pvq_preconditions"] = existing
        return fn

    return _decorator


def stateful_invariant() -> Callable[[_FnT], _FnT]:
    """Mark a method on a stateful machine as a safety invariant checked after every step."""

    def _decorator(fn: _FnT) -> _FnT:
        fn.__dict__["_pvq_is_invariant"] = True
        return fn

    return _decorator


def stateful_initialize() -> Callable[[_FnT], _FnT]:
    """Mark an initialization method run once at the start of each stateful episode."""

    def _decorator(fn: _FnT) -> _FnT:
        fn.__dict__["_pvq_is_initialize"] = True
        return fn

    return _decorator


def _snapshot_machine(instance: Any) -> dict[str, Any]:
    if isinstance(instance, StatefulMachine):
        return instance.state_snapshot()
    if hasattr(instance, "state_snapshot") and callable(instance.state_snapshot):
        res = instance.state_snapshot()
        if isinstance(res, dict):
            return res
    snap: dict[str, Any] = {}
    for key, val in vars(instance).items():
        if not key.startswith("_") and not callable(val):
            snap[key] = val if isinstance(val, (str, int, float, bool, list, dict)) or val is None else repr(val)
    return snap


def _collect_machine_hooks(
    machine_cls: type[Any],
) -> tuple[
    list[tuple[str, Callable[..., Any]]],
    list[tuple[str, Callable[..., Any], dict[str, Any], list[Callable[[Any], bool]]]],
    list[tuple[str, Callable[..., Any]]],
]:
    inits: list[tuple[str, Callable[..., Any]]] = []
    rules: list[tuple[str, Callable[..., Any], dict[str, Any], list[Callable[[Any], bool]]]] = []
    invariants: list[tuple[str, Callable[..., Any]]] = []

    seen: set[str] = set()
    for cls in machine_cls.__mro__:
        if cls is object or cls is StatefulMachine:
            continue
        for name, member in cls.__dict__.items():
            if name in seen or not callable(member):
                continue
            seen.add(name)
            if getattr(member, "_pvq_is_initialize", False):
                inits.append((name, member))
            if getattr(member, "_pvq_is_rule", False):
                params = dict(getattr(member, "_pvq_rule_params", {}))
                preconds = list(getattr(member, "_pvq_preconditions", []))
                rules.append((name, member, params, preconds))
            if getattr(member, "_pvq_is_invariant", False):
                invariants.append((name, member))

    inits.sort(key=lambda item: item[0])
    rules.sort(key=lambda item: item[0])
    invariants.sort(key=lambda item: item[0])
    return inits, rules, invariants


def _sample_rule_kwargs(
    params: dict[str, Any],
    rng: random.Random,
) -> dict[str, Any]:
    chosen: dict[str, Any] = {}
    for param_name, domain in params.items():
        if callable(domain):
            chosen[param_name] = domain(rng)
        else:
            seq = list(domain)
            if not seq:
                raise ValueError(f"Empty parameter domain for {param_name!r}")
            chosen[param_name] = rng.choice(seq)
    return chosen


def _format_assertion_error(exc: AssertionError, default_msg: str) -> str:
    raw = str(exc).strip()
    if not raw:
        return default_msg
    first_line = raw.splitlines()[0].strip()
    return first_line or default_msg


def _check_invariants(
    instance: Any,
    invariants: list[tuple[str, Callable[..., Any]]],
) -> str | None:
    for inv_name, inv_fn in invariants:
        try:
            res = inv_fn(instance)
        except AssertionError as exc:
            msg = _format_assertion_error(exc, "")
            return f"Invariant {inv_name!r} failed: {msg}" if msg else f"Invariant {inv_name!r} failed."
        except Exception as exc:  # noqa: BLE001
            return f"Invariant {inv_name!r} raised {type(exc).__name__}: {exc}"
        if res is False:
            return f"Invariant {inv_name!r} returned False."
    return None


def _replay_stateful_steps(
    machine_cls: type[Any],
    inits: list[tuple[str, Callable[..., Any]]],
    rules_by_name: dict[str, tuple[Callable[..., Any], list[Callable[[Any], bool]]]],
    invariants: list[tuple[str, Callable[..., Any]]],
    steps: list[tuple[str, dict[str, Any]]],
    *,
    strict_preconditions: bool = True,
) -> tuple[bool, str | None, list[dict[str, Any]]]:
    """Execute `steps` on a fresh machine instance; return `(failed, failure_reason, trace)`."""
    instance = machine_cls()
    for _init_name, init_fn in inits:
        init_fn(instance)
    trace: list[dict[str, Any]] = [
        {"step": 0, "action": "Init", "args": {}, "state": _snapshot_machine(instance)}
    ]
    init_err = _check_invariants(instance, invariants)
    if init_err is not None:
        trace[0]["violated_invariant"] = init_err
        return True, init_err, trace

    for idx, (rule_name, kwargs) in enumerate(steps, start=1):
        rule_entry = rules_by_name.get(rule_name)
        if rule_entry is None:
            return False, None, trace
        rule_fn, preconds = rule_entry
        if strict_preconditions and not all(bool(p(instance)) for p in preconds):
            return False, None, trace
        try:
            rule_fn(instance, **kwargs)
        except AssertionError as exc:
            msg = _format_assertion_error(exc, f"Rule {rule_name!r} assertion failed.")
            trace.append(
                {
                    "step": idx,
                    "action": rule_name,
                    "args": dict(kwargs),
                    "state": _snapshot_machine(instance),
                    "violated_invariant": msg,
                }
            )
            return True, msg, trace
        except Exception as exc:  # noqa: BLE001
            msg = f"Rule {rule_name!r} raised {type(exc).__name__}: {exc}"
            trace.append(
                {
                    "step": idx,
                    "action": rule_name,
                    "args": dict(kwargs),
                    "state": _snapshot_machine(instance),
                    "violated_invariant": msg,
                }
            )
            return True, msg, trace

        inv_err = _check_invariants(instance, invariants)
        step_entry: dict[str, Any] = {
            "step": idx,
            "action": rule_name,
            "args": dict(kwargs),
            "state": _snapshot_machine(instance),
        }
        if inv_err is not None:
            step_entry["violated_invariant"] = inv_err
            trace.append(step_entry)
            return True, inv_err, trace
        trace.append(step_entry)

    return False, None, trace


def _ddmin_shrink_stateful_steps(
    machine_cls: type[Any],
    inits: list[tuple[str, Callable[..., Any]]],
    rules_by_name: dict[str, tuple[Callable[..., Any], list[Callable[[Any], bool]]]],
    invariants: list[tuple[str, Callable[..., Any]]],
    failing_steps: list[tuple[str, dict[str, Any]]],
    deadline_perf: float,
) -> tuple[list[tuple[str, dict[str, Any]]], str | None, list[dict[str, Any]]]:
    best_steps = list(failing_steps)
    _, best_err, best_trace = _replay_stateful_steps(
        machine_cls, inits, rules_by_name, invariants, best_steps
    )

    if len(best_steps) <= 1:
        return best_steps, best_err, best_trace

    # Fast check: can empty sequence fail (i.e. init already violates invariant)?
    failed_empty, err_empty, trace_empty = _replay_stateful_steps(
        machine_cls, inits, rules_by_name, invariants, []
    )
    if failed_empty:
        return [], err_empty, trace_empty

    n = 2
    while len(best_steps) >= 2 and time.perf_counter() < deadline_perf:
        chunk_size = max(1, (len(best_steps) + n - 1) // n)
        reduced = False
        for i in range(0, len(best_steps), chunk_size):
            if time.perf_counter() >= deadline_perf:
                break
            candidate = best_steps[:i] + best_steps[i + chunk_size :]
            if not candidate:
                continue
            failed, err, trace = _replay_stateful_steps(
                machine_cls, inits, rules_by_name, invariants, candidate
            )
            if failed:
                best_steps = candidate
                best_err = err
                best_trace = trace
                n = max(2, n - 1)
                reduced = True
                break
        if not reduced:
            if n >= len(best_steps):
                break
            n = min(len(best_steps), n * 2)

    return best_steps, best_err, best_trace


class HypothesisStatefulRunner:
    """Bounded Gate 4 synchronous Python stateful property runner (`< 500 ms` budget)."""

    def __init__(
        self,
        *,
        timeout_ms: float = 450.0,
        max_examples: int = 60,
        max_steps: int = 16,
        workspace_root: Path | str | None = None,
    ) -> None:
        self.timeout_ms = min(max(float(timeout_ms), 1.0), SYNC_GATE4_BUDGET_MS)
        self.max_examples = max(int(max_examples), 1)
        self.max_steps = max(int(max_steps), 1)
        self.workspace_root = workspace_root

    def _try_native_hypothesis(
        self,
        machine_cls: type[Any],
        *,
        seed: int,
        max_examples: int,
        max_steps: int,
        timeout_ms: float,
        fn_name: str,
        fn_ast_hash: str | None,
        ws: Path | str | None,
        t0: float,
    ) -> PropertyRunResult | None:
        if isinstance(machine_cls, type) and issubclass(machine_cls, StatefulMachine):
            return None
        try:
            hyp_spec = importlib.util.find_spec("hypothesis")
        except (ImportError, ValueError):
            hyp_spec = None
        if hyp_spec is None:
            return None

        try:
            hypothesis_mod = importlib.import_module("hypothesis")
            stateful_mod = importlib.import_module("hypothesis.stateful")
            rb_cls = getattr(stateful_mod, "RuleBasedStateMachine", None)
            if rb_cls is None or not isinstance(machine_cls, type) or not issubclass(machine_cls, rb_cls):
                return None

            settings_obj = hypothesis_mod.settings(
                max_examples=max_examples,
                stateful_step_count=max_steps,
                deadline=max(10, int(timeout_ms * 0.85)),
                database=None,
            )
            run_fn = stateful_mod.run_state_machine_as_test

            @hypothesis_mod.seed(seed)
            def _exec() -> None:
                run_fn(machine_cls, settings=settings_obj)

            _exec()
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            receipt = _build_property_receipt(
                workspace_root=ws,
                fn_name=fn_name,
                fn_ast_hash=fn_ast_hash,
                solver=SolverBackend.HYPOTHESIS,
                status=VerificationStatus.PROVISIONAL_PASS,
                latency_ms=elapsed_ms,
                seed=seed,
            )
            return PropertyRunResult(
                passed=True,
                backend=SolverBackend.HYPOTHESIS,
                mode="native",
                seed=seed,
                runs_executed=max_examples,
                states_explored=max_examples * max_steps,
                latency_ms=elapsed_ms,
                replay_command=f"HypothesisStatefulRunner().run({fn_name}, seed={seed}, max_examples=1)",
                receipt=receipt,
            )
        except Exception as exc:  # noqa: BLE001
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            err_msg = str(exc) or type(exc).__name__
            receipt = _build_property_receipt(
                workspace_root=ws,
                fn_name=fn_name,
                fn_ast_hash=fn_ast_hash,
                solver=SolverBackend.HYPOTHESIS,
                status=VerificationStatus.FAILED,
                latency_ms=elapsed_ms,
                seed=seed,
                error=err_msg,
            )
            return PropertyRunResult(
                passed=False,
                backend=SolverBackend.HYPOTHESIS,
                mode="native",
                seed=seed,
                runs_executed=1,
                states_explored=1,
                latency_ms=elapsed_ms,
                counterexample_trace=[{"step": 1, "action": fn_name, "error": err_msg}],
                shrunk_steps=[fn_name],
                failure_reason=err_msg,
                replay_command=f"HypothesisStatefulRunner().run({fn_name}, seed={seed}, max_examples=1)",
                receipt=receipt,
            )

    def run(
        self,
        machine_cls: type[Any],
        *,
        seed: int = 0,
        max_examples: int | None = None,
        max_steps: int | None = None,
        timeout_ms: float | None = None,
        fn_name: str | None = None,
        fn_ast_hash: str | None = None,
        workspace_root: Path | str | None = None,
    ) -> PropertyRunResult:
        """Execute bounded stateful workflow verification with ddmin shrinking and seed replay."""
        t0 = time.perf_counter()
        ws = workspace_root if workspace_root is not None else self.workspace_root
        resolved_name: str = fn_name or str(getattr(machine_cls, "__name__", "StatefulMachine"))
        eff_timeout_ms = min(
            max(float(timeout_ms if timeout_ms is not None else self.timeout_ms), 1.0),
            SYNC_GATE4_BUDGET_MS,
        )
        eff_examples = max(int(max_examples if max_examples is not None else self.max_examples), 1)
        eff_steps = max(int(max_steps if max_steps is not None else self.max_steps), 1)

        native_res = self._try_native_hypothesis(
            machine_cls,
            seed=seed,
            max_examples=eff_examples,
            max_steps=eff_steps,
            timeout_ms=eff_timeout_ms,
            fn_name=resolved_name,
            fn_ast_hash=fn_ast_hash,
            ws=ws,
            t0=t0,
        )
        if native_res is not None:
            return native_res

        inits, rules, invariants = _collect_machine_hooks(machine_cls)
        if not rules:
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            err_msg = f"No @stateful_rule methods found on {resolved_name!r}."
            receipt = _build_property_receipt(
                workspace_root=ws,
                fn_name=resolved_name,
                fn_ast_hash=fn_ast_hash,
                solver=SolverBackend.HYPOTHESIS,
                status=VerificationStatus.ERROR,
                latency_ms=elapsed_ms,
                seed=seed,
                error=err_msg,
            )
            return PropertyRunResult(
                passed=False,
                backend=SolverBackend.HYPOTHESIS,
                mode="embedded_shim",
                seed=seed,
                latency_ms=elapsed_ms,
                error=err_msg,
                failure_reason=err_msg,
                receipt=receipt,
            )

        rules_by_name = {
            name: (fn, preconds) for name, fn, _params, preconds in rules
        }
        budget_deadline = t0 + (eff_timeout_ms / 1000.0) * 0.85
        runs_executed = 0
        states_explored = 0

        for episode_idx in range(eff_examples):
            if episode_idx > 0 and time.perf_counter() >= budget_deadline:
                break
            episode_seed = int(seed) + episode_idx
            rng = random.Random(episode_seed)
            instance = machine_cls()
            for _init_name, init_fn in inits:
                init_fn(instance)

            runs_executed += 1
            states_explored += 1
            recorded_steps: list[tuple[str, dict[str, Any]]] = []

            init_err = _check_invariants(instance, invariants)
            if init_err is not None:
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                trace = [
                    {
                        "step": 0,
                        "action": "Init",
                        "args": {},
                        "state": _snapshot_machine(instance),
                        "violated_invariant": init_err,
                    }
                ]
                receipt = _build_property_receipt(
                    workspace_root=ws,
                    fn_name=resolved_name,
                    fn_ast_hash=fn_ast_hash,
                    solver=SolverBackend.HYPOTHESIS,
                    status=VerificationStatus.FAILED,
                    latency_ms=elapsed_ms,
                    seed=episode_seed,
                    error=init_err,
                )
                return PropertyRunResult(
                    passed=False,
                    backend=SolverBackend.HYPOTHESIS,
                    mode="embedded_shim",
                    seed=episode_seed,
                    runs_executed=runs_executed,
                    states_explored=states_explored,
                    latency_ms=elapsed_ms,
                    counterexample_trace=trace,
                    shrunk_steps=[],
                    failure_reason=init_err,
                    replay_command=(
                        f"HypothesisStatefulRunner().run({resolved_name}, seed={episode_seed}, max_examples=1)"
                    ),
                    receipt=receipt,
                )

            for _step_idx in range(eff_steps):
                if time.perf_counter() >= budget_deadline:
                    break
                enabled = [
                    (r_name, r_fn, r_params)
                    for r_name, r_fn, r_params, r_preconds in rules
                    if all(bool(p(instance)) for p in r_preconds)
                ]
                if not enabled:
                    break
                r_name, r_fn, r_params = rng.choice(enabled)
                kwargs = _sample_rule_kwargs(r_params, rng)
                recorded_steps.append((r_name, kwargs))
                states_explored += 1

                failed_step_err: str | None = None
                try:
                    r_fn(instance, **kwargs)
                except AssertionError as exc:
                    failed_step_err = _format_assertion_error(
                        exc, f"Rule {r_name!r} assertion failed."
                    )
                except Exception as exc:  # noqa: BLE001
                    failed_step_err = f"Rule {r_name!r} raised {type(exc).__name__}: {exc}"

                if failed_step_err is None:
                    failed_step_err = _check_invariants(instance, invariants)

                if failed_step_err is not None:
                    shrunk_steps_raw, shrunk_err, shrunk_trace = _ddmin_shrink_stateful_steps(
                        machine_cls,
                        inits,
                        rules_by_name,
                        invariants,
                        recorded_steps,
                        t0 + (eff_timeout_ms / 1000.0) * 0.95,
                    )
                    elapsed_ms = (time.perf_counter() - t0) * 1000.0
                    final_err = shrunk_err or failed_step_err
                    shrunk_formatted = [
                        {"action": act_name, "args": act_args}
                        for act_name, act_args in shrunk_steps_raw
                    ]
                    replay_cmd = (
                        f"HypothesisStatefulRunner().run({resolved_name}, seed={episode_seed}, max_examples=1)"
                    )
                    receipt = _build_property_receipt(
                        workspace_root=ws,
                        fn_name=resolved_name,
                        fn_ast_hash=fn_ast_hash,
                        solver=SolverBackend.HYPOTHESIS,
                        status=VerificationStatus.FAILED,
                        latency_ms=elapsed_ms,
                        seed=episode_seed,
                        error=final_err,
                    )
                    return PropertyRunResult(
                        passed=False,
                        backend=SolverBackend.HYPOTHESIS,
                        mode="embedded_shim",
                        seed=episode_seed,
                        runs_executed=runs_executed,
                        states_explored=states_explored,
                        latency_ms=elapsed_ms,
                        counterexample_trace=shrunk_trace,
                        shrunk_steps=shrunk_formatted,
                        failure_reason=final_err,
                        replay_command=replay_cmd,
                        receipt=receipt,
                    )

        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        replay_cmd = f"HypothesisStatefulRunner().run({resolved_name}, seed={seed}, max_examples=1)"
        receipt = _build_property_receipt(
            workspace_root=ws,
            fn_name=resolved_name,
            fn_ast_hash=fn_ast_hash,
            solver=SolverBackend.HYPOTHESIS,
            status=VerificationStatus.PROVISIONAL_PASS,
            latency_ms=elapsed_ms,
            seed=seed,
        )
        return PropertyRunResult(
            passed=True,
            backend=SolverBackend.HYPOTHESIS,
            mode="embedded_shim",
            seed=seed,
            runs_executed=runs_executed,
            states_explored=states_explored,
            latency_ms=elapsed_ms,
            replay_command=replay_cmd,
            receipt=receipt,
        )


def evaluate_property_verdict(
    result: PropertyRunResult,
    *,
    classifier_accept_prob: float = 1.0,
    strike_count: int = 0,
    current_tier: ModelTier | None = None,
    session_id: str = "pvq",
) -> GateVerdict:
    """Enforce Deterministic Domination Axiom and 1-strike circuit breaker for property runs."""
    oracle_passed = bool(result.passed and result.error is None and not result.timed_out)
    if deterministic_domination_allows(oracle_passed, classifier_accept_prob):
        return GateVerdict(
            action=VerdictAction.ALLOW,
            gate=GateType.STOP_AUDIT,
            latency_ms=result.latency_ms,
            tail_hints=[f"seed={result.seed}"],
            reason=(
                f"provisional_pass (session={session_id}, "
                f"backend={result.backend.value}, seed={result.seed})"
            ),
        )

    counterexample = result.shrunk_steps or result.counterexample_trace
    counterexample_summary = json.dumps(counterexample, default=str)
    if len(counterexample_summary) > 600:
        counterexample_summary = f"{counterexample_summary[:597]}..."
    replay_cmd = result.replay_command or f"{result.backend.value} seed={result.seed}"
    base_err = result.failure_reason or result.error or "Property invariant failed."
    detail_msg = (
        f"[{session_id}] {result.backend.value} property failure (seed={result.seed}): "
        f"{base_err} | counterexample={counterexample_summary} | replay={replay_cmd}"
    )
    hints = [
        f"seed={result.seed}",
        f"replay={replay_cmd}",
        f"counterexample={counterexample_summary}",
    ]

    if strike_count == 0 and current_tier in {ModelTier.FLOOR, ModelTier.MID}:
        next_tier = ModelTier.MID if current_tier == ModelTier.FLOOR else ModelTier.FRONTIER
        return GateVerdict(
            action=VerdictAction.PROMOTE,
            gate=GateType.STOP_AUDIT,
            target_tier=next_tier,
            tail_hints=hints,
            latency_ms=result.latency_ms,
            reason=detail_msg,
        )

    receipt = ViolationReceipt(
        rule_id=f"PVQ_PROPERTY_{result.backend.value.upper()}_FAILURE",
        score=1.0,
        stage="deterministic_2a",
        remediation=detail_msg,
        strike_count=max(1, strike_count + 1),
        escalate_to_human=(strike_count >= 1 or current_tier == ModelTier.FRONTIER),
    )
    return GateVerdict(
        action=VerdictAction.BLOCK,
        gate=GateType.STOP_AUDIT,
        violation_receipt=receipt,
        tail_hints=hints,
        latency_ms=result.latency_ms,
        reason=detail_msg,
    )


__all__ = [
    "SYNC_GATE4_BUDGET_MS",
    "FastCheckSchedulerRunner",
    "HypothesisStatefulRunner",
    "PropertyRunResult",
    "StatefulMachine",
    "evaluate_property_verdict",
    "probe_property_runtimes",
    "stateful_initialize",
    "stateful_invariant",
    "stateful_precondition",
    "stateful_rule",
]
