"""Hybrid 3-tier token-budget context slicer and renderer for Pass-0 and StateGraph."""

from __future__ import annotations

import collections
import json
import os
import time

from quadgate.contracts import (
    BiTemporalFact,
    ContextSliceBundle,
    ContextSliceItem,
    EdgeType,
    IndexedGist,
    SliceTier,
    TrustTier,
)
from quadgate.index.sqlite_fts import (
    _SELECT_GISTS_COLUMNS,
    SqliteFtsStore,
    _row_to_gist,
    check_text_air_gap,
    is_sensitive_content,
)
from quadgate.index.state_graph import (
    StateGraphStore,
    format_untrusted_facts,
    format_verified_facts,
)


def estimate_tokens(text: str) -> int:
    """Fast deterministic token estimator (~4 characters per token)."""
    if not text:
        return 0
    return max(1, (len(text) + 3) // 4)


def _read_bounded_snippet(
    workspace_root: str,
    rel_path: str,
    max_lines: int = 50,
    max_bytes: int = 2400,
) -> str | None:
    """Safely read bounded head snippet of a workspace file without repeated resolve syscalls."""
    if not workspace_root or not rel_path:
        return None
    norm_rel = rel_path.replace("\\", "/")
    if norm_rel.startswith("/") or os.path.isabs(rel_path) or ".." in norm_rel.split("/"):
        return None
    try:
        base_norm = os.path.normcase(os.path.normpath(workspace_root))
        full_path = os.path.normpath(os.path.join(workspace_root, rel_path))
        full_norm = os.path.normcase(full_path)
        if full_norm != base_norm and not full_norm.startswith(base_norm + os.sep):
            return None
        if not os.path.isfile(full_path):
            return None
        with open(full_path, "r", encoding="utf-8", errors="replace") as f:
            lines: list[str] = []
            total_chars = 0
            for idx, line in enumerate(f):
                if idx >= max_lines or total_chars >= max_bytes:
                    break
                lines.append(line)
                total_chars += len(line)
            content = "".join(lines)
            return content if content else None
    except OSError:
        return None


def _calc_item_tokens(item: ContextSliceItem) -> int:
    """Compute deterministic token cost of a packed ContextSliceItem."""
    tokens = estimate_tokens(item.rel_path) + 2
    if item.gist:
        tokens += estimate_tokens(item.gist)
    if item.symbols:
        tokens += estimate_tokens(" ".join(item.symbols))
    if item.edge_reasons:
        tokens += estimate_tokens(" ".join(item.edge_reasons))
    if item.function_hashes:
        tokens += estimate_tokens(" ".join(f"{k}:{v}" for k, v in item.function_hashes.items()))
    if item.yield_boundary_count:
        tokens += estimate_tokens(" ".join(f"{k}:{v}" for k, v in item.yield_boundary_count.items()))
    if item.snippet:
        tokens += estimate_tokens(item.snippet)
    for fact in item.facts:
        tokens += estimate_tokens(fact.fact_text) + estimate_tokens(fact.subject_key)
    return tokens


class HybridContextSlicer:
    """Hybrid 3-tier token-budget context slicer combining FTS5 and StateGraphStore."""

    def __init__(
        self,
        fts_store: SqliteFtsStore,
        state_graph: StateGraphStore | None = None,
    ) -> None:
        self.fts_store = fts_store
        self.state_graph = state_graph
        self._snippet_cache: dict[tuple[str, str, int], str | None] = {}

    def _fetch_top_gists(self, workspace_hash: str, limit: int = 32) -> list[IndexedGist]:
        """Fetch top workspace gists ordered by fan-in as FTS fallback."""
        with self.fts_store._lock:
            conn = self.fts_store._ensure_initialized()
            rows = conn.execute(
                """
                SELECT workspace_hash, rel_path, content_hash, language, semantic_gist,
                       symbols_json, imports_json, fan_in_count, mtime_ns, is_private_tier1,
                       function_hashes_json, yield_boundary_count_json, yield_sites_json
                FROM gists
                WHERE workspace_hash = ?
                ORDER BY fan_in_count DESC, id ASC
                LIMIT ?
                """,
                (workspace_hash, limit),
            ).fetchall()

        results: list[IndexedGist] = []
        for r in rows:
            syms = json.loads(str(r[5])) if r[5] else []
            imps = json.loads(str(r[6])) if r[6] else []
            fn_h = json.loads(str(r[10])) if r[10] else {}
            y_cnt = json.loads(str(r[11])) if r[11] else {}
            y_sites = json.loads(str(r[12])) if r[12] else {}
            results.append(
                IndexedGist.model_construct(
                    workspace_hash=str(r[0]),
                    rel_path=str(r[1]),
                    content_hash=str(r[2]),
                    language=str(r[3]),
                    semantic_gist=str(r[4]),
                    symbols=syms,
                    imports=imps,
                    fan_in_count=int(r[7]),
                    mtime_ns=int(r[8]),
                    is_private_tier1=bool(r[9]),
                    function_hashes=fn_h,
                    yield_boundary_count=y_cnt,
                    yield_sites=y_sites,
                )
            )
        return results

    def slice(
        self,
        query: str,
        workspace_hash: str,
        *,
        workspace_root: str = "",
        token_budget: int = 2000,
        max_candidates: int = 32,
        now_ns: int | None = None,
        prefetched_fts: object | None = None,
        skip_ws_airgap_walk: bool = False,
    ) -> ContextSliceBundle:
        """Pack ranked workspace context candidates into 3 progressive tiers under token budget."""
        t0 = time.perf_counter()
        effective_max = min(max(1, max_candidates), 32)
        nbr_cap = min(32, effective_max + 4)

        # 1. Air-gap evaluation on query
        cloud_egress_allowed = (
            self.fts_store.check_air_gap(query, workspace_root=workspace_root)
            if (workspace_root and not skip_ws_airgap_walk)
            else True
        )
        if is_sensitive_content(query, include_tags=True):
            cloud_egress_allowed = False

        # 2. Retrieve FTS BM25 candidate seeds
        fts_res = (
            prefetched_fts
            if prefetched_fts is not None
            else self.fts_store.search_candidates(query, workspace_hash, limit=effective_max)
        )
        if not fts_res.cloud_egress_allowed:  # type: ignore[attr-defined]
            cloud_egress_allowed = False

        seed_gists: list[IndexedGist] = list(fts_res.gists)[:effective_max]  # type: ignore[attr-defined]
        gists_by_path: dict[str, IndexedGist] = {g.rel_path: g for g in seed_gists}
        bm25_scores: dict[str, float] = dict(fts_res.scores)  # type: ignore[attr-defined]

        # Fallback to querying top gists if FTS returned fewer than effective_max
        if len(gists_by_path) < effective_max:
            top_gists = self._fetch_top_gists(workspace_hash, limit=effective_max)
            for g in top_gists:
                if g.rel_path not in gists_by_path:
                    gists_by_path[g.rel_path] = g
                    bm25_scores.setdefault(g.rel_path, 0.0)
                    if len(gists_by_path) >= effective_max:
                        break

        # 3. 1-hop StateGraph expansion and bi-temporal facts
        edge_reasons_by_path: dict[str, list[str]] = collections.defaultdict(list)
        edge_weights_by_path: dict[str, float] = collections.defaultdict(float)
        facts_by_path: dict[str, list[BiTemporalFact]] = collections.defaultdict(list)
        all_untrusted_facts: list[BiTemporalFact] = []

        if self.state_graph is not None:
            active_facts = self.state_graph.query_active_facts(workspace_hash, now_ns=now_ns)
            if active_facts:
                cand_names: dict[str, tuple[str, str]] = {}
                for cand_path in gists_by_path:
                    norm_p = cand_path.replace("\\", "/")
                    c_name = norm_p.rsplit("/", 1)[-1]
                    dot = c_name.rfind(".")
                    c_stem = c_name[:dot] if dot > 0 else c_name
                    cand_names[cand_path] = (c_name, c_stem)

                for fact in active_facts:
                    if (
                        fact.is_private_tier1
                        or not check_text_air_gap(fact.fact_text, workspace_root=workspace_root)
                        or not check_text_air_gap(fact.subject_key, workspace_root=workspace_root)
                        or is_sensitive_content(fact.fact_text, include_tags=True)
                        or is_sensitive_content(fact.subject_key, include_tags=True)
                    ):
                        cloud_egress_allowed = False

                    if fact.trust_tier == TrustTier.TIER3_UNTRUSTED_DATA:
                        all_untrusted_facts.append(fact)

                    # Associate facts with matching candidates
                    s_key = fact.subject_key
                    for cand_path, (cand_name, cand_stem) in cand_names.items():
                        if (
                            s_key == cand_path
                            or s_key == cand_name
                            or s_key == cand_stem
                            or s_key in cand_path
                        ):
                            facts_by_path[cand_path].append(fact)

            # Expand 1-hop state edges for current seeds
            current_seed_paths = list(gists_by_path.keys())
            missing_nbr_paths: list[str] = []
            seen_missing: set[str] = set()
            projected_total = len(gists_by_path)

            if (
                current_seed_paths
                and getattr(self.state_graph, "fts_store", None) is self.fts_store
            ):
                eff_now_ns = time.time_ns() if now_ns is None else int(now_ns)
                placeholders = ",".join("?" for _ in current_seed_paths)
                seed_set = set(current_seed_paths)
                with self.fts_store._lock:
                    conn = self.fts_store._ensure_initialized()
                    edge_rows = conn.execute(
                        f"""
                        SELECT src_node, dst_node, edge_type, weight
                        FROM state_edges
                        WHERE workspace_hash = ?
                          AND (expires_at_ns IS NULL OR expires_at_ns > ?)
                          AND (src_node IN ({placeholders}) OR dst_node IN ({placeholders}))
                        ORDER BY weight DESC, updated_at_ns DESC
                        """,
                        (workspace_hash, eff_now_ns, *current_seed_paths, *current_seed_paths),
                    ).fetchall()

                edges_by_seed: dict[str, list[tuple[str, EdgeType, float]]] = collections.defaultdict(
                    list
                )
                for row in edge_rows:
                    src_n = str(row[0])
                    dst_n = str(row[1])
                    try:
                        etype = EdgeType(str(row[2]))
                    except ValueError:
                        continue
                    w_val = float(row[3])  # type: ignore[arg-type]
                    if src_n in seed_set:
                        edges_by_seed[src_n].append((dst_n, etype, w_val))
                    if dst_n in seed_set and dst_n != src_n:
                        edges_by_seed[dst_n].append((src_n, etype, w_val))

                for path in current_seed_paths:
                    for nbr, etype, w in edges_by_seed.get(path, ()):
                        if not nbr or nbr == path:
                            continue
                        if etype == EdgeType.COCHANGE and w <= 0.40:
                            continue
                        self._record_edge_bonus(
                            path=path,
                            nbr=nbr,
                            edge_type=etype,
                            weight=w,
                            edge_reasons_by_path=edge_reasons_by_path,
                            edge_weights_by_path=edge_weights_by_path,
                        )
                        if (
                            nbr not in gists_by_path
                            and nbr not in seen_missing
                            and projected_total < nbr_cap
                        ):
                            seen_missing.add(nbr)
                            missing_nbr_paths.append(nbr)
                            projected_total += 1
            else:
                for path in current_seed_paths:
                    neighbors = self.state_graph.get_neighbors(
                        workspace_hash,
                        path,
                        direction="both",
                        min_weight=0.0,
                        now_ns=now_ns,
                    )
                    for edge in neighbors:
                        nbr = edge.dst_node if edge.src_node == path else edge.src_node
                        if not nbr or nbr == path:
                            continue
                        w = edge.weight
                        if edge.edge_type == EdgeType.COCHANGE and w <= 0.40:
                            continue
                        self._record_edge_bonus(
                            path=path,
                            nbr=nbr,
                            edge_type=edge.edge_type,
                            weight=w,
                            edge_reasons_by_path=edge_reasons_by_path,
                            edge_weights_by_path=edge_weights_by_path,
                        )
                        if (
                            nbr not in gists_by_path
                            and nbr not in seen_missing
                            and projected_total < nbr_cap
                        ):
                            seen_missing.add(nbr)
                            missing_nbr_paths.append(nbr)
                            projected_total += 1

            if missing_nbr_paths:
                ph = ",".join("?" for _ in missing_nbr_paths)
                with self.fts_store._lock:
                    conn = self.fts_store._ensure_initialized()
                    nbr_rows = conn.execute(
                        f"""
                        SELECT {_SELECT_GISTS_COLUMNS}
                        FROM gists g
                        WHERE g.workspace_hash = ? AND g.rel_path IN ({ph})
                        """,
                        (workspace_hash, *missing_nbr_paths),
                    ).fetchall()
                fetched_by_path = {str(r[1]): _row_to_gist(r) for r in nbr_rows}
                for nbr in missing_nbr_paths:
                    nbr_gist = fetched_by_path.get(nbr)
                    if nbr_gist is not None and nbr not in gists_by_path and len(gists_by_path) < nbr_cap:
                        gists_by_path[nbr] = nbr_gist
                        bm25_scores[nbr] = 0.0

        # 4. Deterministic hybrid scoring
        max_fan_in = max((g.fan_in_count for g in gists_by_path.values()), default=1)
        scored_candidates: list[tuple[float, str, IndexedGist, bool]] = []

        for path, gist in gists_by_path.items():
            is_priv = (
                gist.is_private_tier1
                or gist.rel_path.lower().endswith((".pem", ".key"))
                or not check_text_air_gap(gist.rel_path, workspace_root=workspace_root)
                or is_sensitive_content(gist.semantic_gist, include_tags=True)
            )
            if is_priv:
                cloud_egress_allowed = False

            bm25 = bm25_scores.get(path, 0.0)
            fan_in_norm = min(1.0, gist.fan_in_count / max(1.0, float(max_fan_in)))
            edge_bonus = edge_weights_by_path.get(path, 0.0)
            matched_facts = facts_by_path.get(path, [])
            verified_count = sum(
                1
                for f in matched_facts
                if f.trust_tier in (TrustTier.TIER1_VERIFIED, TrustTier.TIER2_INTERNAL)
            )
            fact_bonus = min(0.25, 0.10 * verified_count)

            score = bm25 * 0.60 + fan_in_norm * 0.15 + edge_bonus + fact_bonus
            scored_candidates.append((score, path, gist, is_priv))

        # Deterministic sorting: highest score first, then alphabetical by rel_path
        scored_candidates.sort(key=lambda t: (-t[0], t[1]))
        scored_candidates = scored_candidates[:effective_max]

        # 5. Progressive 3-Tier Greedy Packing
        items: list[ContextSliceItem] = []
        total_tokens = 0

        for rank_idx, (score, path, gist, is_priv) in enumerate(scored_candidates):
            # Top 1-3 candidates qualify for Full tier if score is strong
            if rank_idx < 3 and score >= 0.40:
                initial_tier = SliceTier.FULL
            elif rank_idx < 10 or len(edge_reasons_by_path.get(path, [])) > 0:
                initial_tier = SliceTier.COMPACT
            else:
                initial_tier = SliceTier.SKELETON

            # Attempt packing with degradation on budget constraint
            packed_item: ContextSliceItem | None = None

            for tier in (
                (SliceTier.FULL, SliceTier.COMPACT, SliceTier.SKELETON)
                if initial_tier == SliceTier.FULL
                else (SliceTier.COMPACT, SliceTier.SKELETON)
                if initial_tier == SliceTier.COMPACT
                else (SliceTier.SKELETON,)
            ):
                candidate_item = self._build_item(
                    tier=tier,
                    path=path,
                    score=score,
                    gist=gist,
                    is_priv=is_priv,
                    edge_reasons=edge_reasons_by_path.get(path, []),
                    facts=facts_by_path.get(path, []),
                    workspace_root=workspace_root,
                )
                item_tokens = _calc_item_tokens(candidate_item)
                candidate_item.token_count = item_tokens

                if total_tokens + item_tokens <= token_budget:
                    packed_item = candidate_item
                    break

            if packed_item is not None:
                items.append(packed_item)
                total_tokens += packed_item.token_count
            else:
                # If even skeleton cannot fit, check if items is empty and budget is tight
                if not items and scored_candidates:
                    min_item = ContextSliceItem(
                        rel_path=path,
                        tier=SliceTier.SKELETON,
                        score=score,
                        symbols=gist.symbols[:3],
                        is_private_tier1=is_priv,
                    )
                    min_item.token_count = _calc_item_tokens(min_item)
                    if min_item.token_count <= token_budget:
                        items.append(min_item)
                        total_tokens += min_item.token_count
                break

        untrusted_block = ""
        if all_untrusted_facts:
            untrusted_block = format_untrusted_facts(all_untrusted_facts)

        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        metadata: dict[str, str] = {}
        if untrusted_block:
            metadata["untrusted_data_block"] = untrusted_block

        return ContextSliceBundle.model_construct(
            workspace_hash=workspace_hash,
            query=query,
            candidate_count=len(items),
            items=items,
            total_tokens=total_tokens,
            token_budget=token_budget,
            cloud_egress_allowed=cloud_egress_allowed,
            slice_latency_ms=elapsed_ms,
            metadata=metadata,
        )

    @staticmethod
    def _record_edge_bonus(
        *,
        path: str,
        nbr: str,
        edge_type: EdgeType,
        weight: float,
        edge_reasons_by_path: dict[str, list[str]],
        edge_weights_by_path: dict[str, float],
    ) -> None:
        """Record 1-hop edge explanation and rank bonus for a neighbor node."""
        if edge_type == EdgeType.COCHANGE:
            edge_reasons_by_path[nbr].append(f"cochange:{weight:.2f}")
            edge_weights_by_path[nbr] = max(edge_weights_by_path[nbr], 0.12 * min(1.0, weight))
        elif edge_type == EdgeType.IMPORTS:
            edge_reasons_by_path[nbr].append(f"imports:{path}")
            edge_weights_by_path[nbr] = max(edge_weights_by_path[nbr], 0.15)
        elif edge_type == EdgeType.MISS_EVENT:
            edge_reasons_by_path[nbr].append(f"miss_event:{path}")
            edge_weights_by_path[nbr] = max(edge_weights_by_path[nbr], 0.20 * min(1.0, weight))
        else:
            edge_reasons_by_path[nbr].append(f"{edge_type.value}:{path}")
            edge_weights_by_path[nbr] = max(edge_weights_by_path[nbr], 0.10)

    def _build_item(
        self,
        tier: SliceTier,
        path: str,
        score: float,
        gist: IndexedGist,
        is_priv: bool,
        edge_reasons: list[str],
        facts: list[BiTemporalFact],
        workspace_root: str,
    ) -> ContextSliceItem:
        """Construct a ContextSliceItem conforming strictly to tier constraints."""
        if tier == SliceTier.FULL:
            snippet: str | None = None
            if is_priv:
                snippet = "[REDACTED_TIER1_PRIVATE]"
            elif workspace_root:
                cache_key = (workspace_root, path, gist.mtime_ns)
                if cache_key in self._snippet_cache:
                    snippet = self._snippet_cache[cache_key]
                else:
                    raw_snippet = _read_bounded_snippet(workspace_root, path)
                    if raw_snippet is not None:
                        if is_sensitive_content(raw_snippet, include_tags=True):
                            snippet = "[REDACTED_TIER1_PRIVATE]"
                        else:
                            snippet = raw_snippet
                    if len(self._snippet_cache) >= 256:
                        self._snippet_cache.clear()
                    self._snippet_cache[cache_key] = snippet

            verified_facts = [
                f
                for f in facts
                if f.trust_tier in (TrustTier.TIER1_VERIFIED, TrustTier.TIER2_INTERNAL)
            ]

            return ContextSliceItem.model_construct(
                rel_path=path,
                tier=SliceTier.FULL,
                score=round(score, 4),
                gist=gist.semantic_gist,
                symbols=gist.symbols[:16],
                edge_reasons=edge_reasons[:4],
                facts=verified_facts,
                snippet=snippet,
                token_count=0,
                is_private_tier1=is_priv,
                function_hashes=gist.function_hashes,
                yield_boundary_count=gist.yield_boundary_count,
            )

        if tier == SliceTier.COMPACT:
            return ContextSliceItem.model_construct(
                rel_path=path,
                tier=SliceTier.COMPACT,
                score=round(score, 4),
                gist=gist.semantic_gist[:200] if gist.semantic_gist else "",
                symbols=gist.symbols[:8],
                edge_reasons=edge_reasons[:4],
                facts=[],
                snippet=None,
                token_count=0,
                is_private_tier1=is_priv,
                function_hashes={},
                yield_boundary_count={},
            )

        # Skeleton tier
        return ContextSliceItem.model_construct(
            rel_path=path,
            tier=SliceTier.SKELETON,
            score=round(score, 4),
            gist="",
            symbols=gist.symbols[:5],
            edge_reasons=[],
            facts=[],
            snippet=None,
            token_count=0,
            is_private_tier1=is_priv,
            function_hashes={},
            yield_boundary_count={},
        )


def render_slice(bundle: ContextSliceBundle) -> str:
    """Render a structured ContextSliceBundle into readable prompt text."""
    lines: list[str] = ["[QUADGATE_CONTEXT_SLICE]"]

    full_items = [it for it in bundle.items if it.tier == SliceTier.FULL]
    compact_items = [it for it in bundle.items if it.tier == SliceTier.COMPACT]
    skeleton_items = [it for it in bundle.items if it.tier == SliceTier.SKELETON]

    if full_items:
        lines.append("### Full Context (Focal Targets)")
        for item in full_items:
            priv_marker = " [TIER1_PRIVATE]" if item.is_private_tier1 else ""
            lines.append(f"- {item.rel_path} (score: {item.score:.2f}){priv_marker}")
            if item.gist:
                lines.append(f"  Gist: {item.gist}")
            if item.symbols:
                lines.append(f"  Symbols: {', '.join(item.symbols)}")
            if item.function_hashes:
                fn_str = ", ".join(f"{k} ({v[:8]})" for k, v in list(item.function_hashes.items())[:6])
                lines.append(f"  Functions: {fn_str}")
            if item.facts:
                v_facts = format_verified_facts(item.facts)
                if v_facts:
                    lines.append("  Verified Facts:")
                    for f_line in v_facts.splitlines():
                        lines.append(f"    {f_line}")
            if item.snippet:
                lines.append("  Snippet:")
                lines.append("  ```")
                for snip_line in item.snippet.splitlines():
                    lines.append(f"  {snip_line}")
                lines.append("  ```")

    if compact_items:
        lines.append("### Compact Context (1-Hop Neighbors)")
        for item in compact_items:
            reasons = f" [{', '.join(item.edge_reasons)}]" if item.edge_reasons else ""
            lines.append(f"- {item.rel_path} (score: {item.score:.2f}){reasons}")
            if item.gist:
                lines.append(f"  Gist: {item.gist}")
            if item.symbols:
                lines.append(f"  Symbols: {', '.join(item.symbols)}")

    if skeleton_items:
        lines.append("### Skeleton Context (Peripheral Context)")
        for item in skeleton_items:
            syms = f": {', '.join(item.symbols)}" if item.symbols else ""
            lines.append(f"- {item.rel_path}{syms}")

    lines.append("[/QUADGATE_CONTEXT_SLICE]")

    if bundle.metadata.get("untrusted_data_block"):
        lines.append(bundle.metadata["untrusted_data_block"])

    return "\n".join(lines)


__all__ = [
    "HybridContextSlicer",
    "estimate_tokens",
    "render_slice",
]
