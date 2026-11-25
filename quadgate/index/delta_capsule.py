"""Mutation-triggered append-only delta capsule assembler for KV-cache preservation."""

from __future__ import annotations

import dataclasses
import threading
import time
from collections.abc import Sequence

from quadgate.contracts import (
    BiTemporalFact,
    IndexedGist,
    StateDeltaCapsule,
    TrustTier,
)
from quadgate.index.slicer import estimate_tokens
from quadgate.index.sqlite_fts import (
    check_text_air_gap,
    is_sensitive_content,
)
from quadgate.index.state_graph import (
    format_untrusted_facts,
    format_verified_facts,
)


@dataclasses.dataclass
class SessionSnapshot:
    """In-memory session snapshot storing file metadata and active fact hashes."""

    files: dict[str, tuple[int, str, dict[str, str], bool]] = dataclasses.field(default_factory=dict)
    facts: dict[str, tuple[str, int, TrustTier, bool]] = dataclasses.field(default_factory=dict)

    def copy(self) -> SessionSnapshot:
        """Create a deep copy of the snapshot."""
        return SessionSnapshot(
            files={k: (v[0], v[1], dict(v[2]), v[3]) for k, v in self.files.items()},
            facts=dict(self.facts),
        )


def _render_capsule_lines(
    added_paths: list[str],
    modified_paths: list[str],
    removed_paths: list[str],
    curr_gists_map: dict[str, IndexedGist],
    file_drift_info: dict[str, dict[str, list[str]]],
    file_privacy: dict[str, bool],
    verified_facts: list[BiTemporalFact],
    untrusted_facts: list[BiTemporalFact],
    retracted_fids: list[str],
    compact: bool = False,
) -> list[str]:
    """Deterministically render structured delta lines."""
    lines: list[str] = ["[STATE_DELTA_CAPSULE]"]

    # 1. Changed files section
    all_changed_paths = sorted(set(added_paths) | set(modified_paths) | set(removed_paths))
    if all_changed_paths:
        lines.append("### Changed Files")
        for path in all_changed_paths:
            if path in added_paths:
                status = "added"
            elif path in modified_paths:
                status = "modified"
            else:
                status = "removed"

            is_priv = file_privacy.get(path, False)
            priv_marker = " [TIER1_PRIVATE]" if is_priv else ""
            lines.append(f"- {path} ({status}){priv_marker}")

            if is_priv:
                lines.append("  Details: [REDACTED_TIER1_PRIVATE]")
                continue

            if compact:
                continue

            gist = curr_gists_map.get(path)
            if gist is not None:
                if path in file_drift_info:
                    drift_data = file_drift_info[path]
                    drift_parts: list[str] = []
                    if drift_data.get("drift"):
                        drift_parts.append(f"drift: {', '.join(drift_data['drift'])}")
                    if drift_data.get("added"):
                        drift_parts.append(f"added: {', '.join(drift_data['added'])}")
                    if drift_data.get("removed"):
                        drift_parts.append(f"removed: {', '.join(drift_data['removed'])}")
                    if drift_parts:
                        lines.append(f"  Functions: {'; '.join(drift_parts)}")
                elif gist.function_hashes and status == "added":
                    fn_summary = ", ".join(list(gist.function_hashes.keys())[:6])
                    lines.append(f"  Functions: {fn_summary}")

                if gist.semantic_gist:
                    clean_gist = gist.semantic_gist.strip().replace("\n", " ")
                    if len(clean_gist) > 160:
                        clean_gist = clean_gist[:157] + "..."
                    lines.append(f"  Gist: {clean_gist}")

    # 2. Verified facts section
    if verified_facts:
        lines.append("### Verified Facts")
        redacted_facts: list[BiTemporalFact] = []
        for f in verified_facts:
            if (
                f.is_private_tier1
                or is_sensitive_content(f.fact_text, include_tags=True)
                or is_sensitive_content(f.subject_key, include_tags=True)
            ):
                redacted_facts.append(
                    f.model_copy(update={"fact_text": "[REDACTED_TIER1_PRIVATE]"})
                )
            else:
                redacted_facts.append(f)
        v_text = format_verified_facts(redacted_facts)
        if v_text:
            lines.append(v_text)

    # 3. Retracted facts section
    if retracted_fids:
        lines.append("### Retracted Facts")
        for fid in retracted_fids:
            lines.append(f"- {fid}")

    # 4. Untrusted facts section
    if untrusted_facts:
        u_block = format_untrusted_facts(untrusted_facts)
        if u_block:
            lines.append(u_block)

    lines.append("[/STATE_DELTA_CAPSULE]")
    return lines


def _build_budgeted_capsule(
    added_paths: list[str],
    modified_paths: list[str],
    removed_paths: list[str],
    curr_gists_map: dict[str, IndexedGist],
    file_drift_info: dict[str, dict[str, list[str]]],
    file_privacy: dict[str, bool],
    verified_facts: list[BiTemporalFact],
    untrusted_facts: list[BiTemporalFact],
    retracted_fids: list[str],
    token_budget: int = 600,
) -> str:
    """Build and budget-cap capsule text deterministically within token ceiling."""
    # Try full detail first
    lines = _render_capsule_lines(
        added_paths=added_paths,
        modified_paths=modified_paths,
        removed_paths=removed_paths,
        curr_gists_map=curr_gists_map,
        file_drift_info=file_drift_info,
        file_privacy=file_privacy,
        verified_facts=verified_facts,
        untrusted_facts=untrusted_facts,
        retracted_fids=retracted_fids,
        compact=False,
    )
    text = "\n".join(lines)
    if estimate_tokens(text) <= token_budget:
        return text

    # Try compact detail (omitting gists & function lists)
    lines = _render_capsule_lines(
        added_paths=added_paths,
        modified_paths=modified_paths,
        removed_paths=removed_paths,
        curr_gists_map=curr_gists_map,
        file_drift_info=file_drift_info,
        file_privacy=file_privacy,
        verified_facts=verified_facts,
        untrusted_facts=untrusted_facts,
        retracted_fids=retracted_fids,
        compact=True,
    )
    text = "\n".join(lines)
    if estimate_tokens(text) <= token_budget:
        return text

    # Line-by-line greedy budgeting keeping structural delimiters
    closing_tag = "[/STATE_DELTA_CAPSULE]"
    closing_tokens = estimate_tokens(closing_tag) + 2
    budget_for_body = max(5, token_budget - closing_tokens)

    kept_lines: list[str] = []
    current_tokens = 0
    for line in lines:
        if line == closing_tag:
            continue
        line_tokens = estimate_tokens(line) + 1
        if current_tokens + line_tokens <= budget_for_body:
            kept_lines.append(line)
            current_tokens += line_tokens
        else:
            break

    kept_lines.append(closing_tag)
    final_text = "\n".join(kept_lines)
    if estimate_tokens(final_text) <= token_budget:
        return final_text

    # Hard-stop fallback if even minimal lines exceed budget
    minimal_lines = ["[STATE_DELTA_CAPSULE]", "- [truncated]", closing_tag]
    return "\n".join(minimal_lines)


class DeltaCapsuleAssembler:
    """Manages multi-turn session snapshots and mutation-triggered append-only delta capsules."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._snapshots: dict[tuple[str, str], SessionSnapshot] = {}

    def has_snapshot(self, session_id: str, workspace_hash: str) -> bool:
        """Return True iff a snapshot exists for (session_id, workspace_hash)."""
        with self._lock:
            return (session_id, workspace_hash) in self._snapshots

    def reset_session(self, session_id: str, workspace_hash: str) -> None:
        """Clear snapshot state for (session_id, workspace_hash) on compact_reset."""
        with self._lock:
            self._snapshots.pop((session_id, workspace_hash), None)

    def record_snapshot(
        self,
        session_id: str,
        workspace_hash: str,
        gists: Sequence[IndexedGist],
        active_facts: Sequence[BiTemporalFact] = (),
    ) -> None:
        """Record baseline or updated snapshot for (session_id, workspace_hash)."""
        with self._lock:
            files: dict[str, tuple[int, str, dict[str, str], bool]] = {
                g.rel_path: (g.mtime_ns, g.content_hash, dict(g.function_hashes), g.is_private_tier1)
                for g in gists
            }
            facts: dict[str, tuple[str, int, TrustTier, bool]] = {
                f.fact_id: (f.fact_hash, f.valid_from_ns, f.trust_tier, f.is_private_tier1)
                for f in active_facts
            }
            self._snapshots[(session_id, workspace_hash)] = SessionSnapshot(files=files, facts=facts)

    def get_snapshot(self, session_id: str, workspace_hash: str) -> SessionSnapshot | None:
        """Inspect a copy of the snapshot for (session_id, workspace_hash)."""
        with self._lock:
            snap = self._snapshots.get((session_id, workspace_hash))
            return snap.copy() if snap is not None else None

    def compute_delta(
        self,
        session_id: str,
        workspace_hash: str,
        turn_index: int,
        current_gists: Sequence[IndexedGist],
        active_facts: Sequence[BiTemporalFact] = (),
        *,
        token_budget: int = 600,
        workspace_root: str = "",
        prompt_text: str = "",
    ) -> StateDeltaCapsule:
        """Compare current workspace state against session snapshot in < 3 ms."""
        t0 = time.perf_counter()

        cloud_egress_allowed = True
        if prompt_text:
            if not check_text_air_gap(prompt_text, workspace_root=workspace_root):
                cloud_egress_allowed = False
            if is_sensitive_content(prompt_text, include_tags=True):
                cloud_egress_allowed = False

        with self._lock:
            snapshot = self._snapshots.get((session_id, workspace_hash))
            if snapshot is None:
                # Baseline recording
                self._snapshots[(session_id, workspace_hash)] = SessionSnapshot(
                    files={
                        g.rel_path: (
                            g.mtime_ns,
                            g.content_hash,
                            dict(g.function_hashes),
                            g.is_private_tier1,
                        )
                        for g in current_gists
                    },
                    facts={
                        f.fact_id: (
                            f.fact_hash,
                            f.valid_from_ns,
                            f.trust_tier,
                            f.is_private_tier1,
                        )
                        for f in active_facts
                    },
                )
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                return StateDeltaCapsule(
                    session_id=session_id,
                    workspace_hash=workspace_hash,
                    turn_index=turn_index,
                    has_deltas=False,
                    changed_files=[],
                    changed_facts=[],
                    capsule_text="",
                    cloud_egress_allowed=cloud_egress_allowed,
                    token_count=0,
                    delta_latency_ms=elapsed_ms,
                    metadata={"baseline_recorded": True},
                )

            # Fast in-memory comparison
            curr_gists_map = {g.rel_path: g for g in current_gists}
            curr_facts_map = {f.fact_id: f for f in active_facts}

            prior_files = set(snapshot.files.keys())
            curr_files = set(curr_gists_map.keys())

            added_paths = curr_files - prior_files
            removed_paths = prior_files - curr_files
            common_paths = curr_files & prior_files

            modified_paths: set[str] = set()
            file_drift_info: dict[str, dict[str, list[str]]] = {}

            for p in common_paths:
                prior_mtime, prior_hash, prior_fn_hashes, _ = snapshot.files[p]
                curr_gist = curr_gists_map[p]

                mtime_changed = curr_gist.mtime_ns != prior_mtime
                hash_changed = curr_gist.content_hash != prior_hash
                fn_changed = curr_gist.function_hashes != prior_fn_hashes

                if mtime_changed or hash_changed or fn_changed:
                    modified_paths.add(p)
                    curr_fn_keys = set(curr_gist.function_hashes.keys())
                    prior_fn_keys = set(prior_fn_hashes.keys())
                    drift_fns: list[str] = []
                    for fn in sorted(curr_fn_keys & prior_fn_keys):
                        if curr_gist.function_hashes[fn] != prior_fn_hashes[fn]:
                            drift_fns.append(fn)
                    new_fns = sorted(curr_fn_keys - prior_fn_keys)
                    del_fns = sorted(prior_fn_keys - curr_fn_keys)
                    if drift_fns or new_fns or del_fns:
                        file_drift_info[p] = {
                            "drift": drift_fns,
                            "added": new_fns,
                            "removed": del_fns,
                        }

            prior_facts = set(snapshot.facts.keys())
            curr_facts = set(curr_facts_map.keys())

            added_fids = curr_facts - prior_facts
            retracted_fids = prior_facts - curr_facts
            common_fids = curr_facts & prior_facts

            modified_fids: set[str] = set()
            for fid in common_fids:
                prior_hash, prior_valid_from, prior_tier, _ = snapshot.facts[fid]
                cf = curr_facts_map[fid]
                if (
                    cf.fact_hash != prior_hash
                    or cf.valid_from_ns != prior_valid_from
                    or cf.trust_tier != prior_tier
                ):
                    modified_fids.add(fid)

            all_changed_paths = sorted(added_paths | removed_paths | modified_paths)
            all_changed_fids = sorted(added_fids | modified_fids)

            has_deltas = bool(all_changed_paths or all_changed_fids or retracted_fids)

            if not has_deltas:
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                return StateDeltaCapsule(
                    session_id=session_id,
                    workspace_hash=workspace_hash,
                    turn_index=turn_index,
                    has_deltas=False,
                    changed_files=[],
                    changed_facts=[],
                    capsule_text="",
                    cloud_egress_allowed=cloud_egress_allowed,
                    token_count=0,
                    delta_latency_ms=elapsed_ms,
                    metadata={},
                )

            # Atomic snapshot update to new state
            new_files: dict[str, tuple[int, str, dict[str, str], bool]] = {
                g.rel_path: (
                    g.mtime_ns,
                    g.content_hash,
                    dict(g.function_hashes),
                    g.is_private_tier1,
                )
                for g in current_gists
            }
            new_facts: dict[str, tuple[str, int, TrustTier, bool]] = {
                f.fact_id: (
                    f.fact_hash,
                    f.valid_from_ns,
                    f.trust_tier,
                    f.is_private_tier1,
                )
                for f in active_facts
            }
            self._snapshots[(session_id, workspace_hash)] = SessionSnapshot(
                files=new_files, facts=new_facts
            )

            # Air-gap verification for changed files
            file_privacy: dict[str, bool] = {}
            for p in all_changed_paths:
                is_priv = False
                if p in curr_gists_map:
                    g = curr_gists_map[p]
                    if (
                        g.is_private_tier1
                        or not check_text_air_gap(g.rel_path, workspace_root=workspace_root)
                        or not check_text_air_gap(g.semantic_gist, workspace_root=workspace_root)
                        or is_sensitive_content(g.semantic_gist, include_tags=True)
                        or is_sensitive_content(g.rel_path, include_tags=True)
                    ):
                        is_priv = True
                        cloud_egress_allowed = False
                elif p in snapshot.files:
                    _, _, _, prior_priv = snapshot.files[p]
                    if (
                        prior_priv
                        or not check_text_air_gap(p, workspace_root=workspace_root)
                        or is_sensitive_content(p, include_tags=True)
                    ):
                        is_priv = True
                        cloud_egress_allowed = False
                file_privacy[p] = is_priv

            # Air-gap verification for changed facts
            changed_facts = [curr_facts_map[fid] for fid in all_changed_fids]
            verified_facts: list[BiTemporalFact] = []
            untrusted_facts: list[BiTemporalFact] = []

            for fact in changed_facts:
                if (
                    fact.is_private_tier1
                    or not check_text_air_gap(fact.fact_text, workspace_root=workspace_root)
                    or not check_text_air_gap(fact.subject_key, workspace_root=workspace_root)
                    or not check_text_air_gap(fact.metadata_json, workspace_root=workspace_root)
                    or is_sensitive_content(fact.fact_text, include_tags=True)
                    or is_sensitive_content(fact.subject_key, include_tags=True)
                    or is_sensitive_content(fact.metadata_json, include_tags=True)
                ):
                    cloud_egress_allowed = False

                if fact.trust_tier == TrustTier.TIER3_UNTRUSTED_DATA:
                    untrusted_facts.append(fact)
                else:
                    verified_facts.append(fact)

            # Canonically sort facts by fact_id
            verified_facts.sort(key=lambda f: f.fact_id)
            untrusted_facts.sort(key=lambda f: f.fact_id)

            capsule_text = _build_budgeted_capsule(
                added_paths=sorted(added_paths),
                modified_paths=sorted(modified_paths),
                removed_paths=sorted(removed_paths),
                curr_gists_map=curr_gists_map,
                file_drift_info=file_drift_info,
                file_privacy=file_privacy,
                verified_facts=verified_facts,
                untrusted_facts=untrusted_facts,
                retracted_fids=sorted(retracted_fids),
                token_budget=token_budget,
            )
            token_count = estimate_tokens(capsule_text)
            elapsed_ms = (time.perf_counter() - t0) * 1000.0

            return StateDeltaCapsule(
                session_id=session_id,
                workspace_hash=workspace_hash,
                turn_index=turn_index,
                has_deltas=True,
                changed_files=all_changed_paths,
                changed_facts=changed_facts,
                capsule_text=capsule_text,
                cloud_egress_allowed=cloud_egress_allowed,
                token_count=token_count,
                delta_latency_ms=elapsed_ms,
                metadata={
                    "added_files_count": len(added_paths),
                    "modified_files_count": len(modified_paths),
                    "removed_files_count": len(removed_paths),
                    "changed_facts_count": len(changed_facts),
                    "retracted_facts_count": len(retracted_fids),
                },
            )


__all__ = [
    "DeltaCapsuleAssembler",
    "SessionSnapshot",
]
