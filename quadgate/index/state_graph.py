"""StateGraphStore bi-temporal facts, anti-poisoning quarantine, and state graph edges."""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import re
import time
import uuid
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Final, Self

from quadgate.contracts import (
    BiTemporalFact,
    EdgeType,
    IndexedGist,
    StateEdge,
    TrustTier,
    ViolationReceipt,
)
from quadgate.index.ast_gists import extract_import_edges
from quadgate.index.sqlite_fts import (
    SqliteFtsStore,
    check_text_air_gap,
    is_sensitive_content,
)

# ---------------------------------------------------------------------------
# Anti-Poisoning Deterministic Patterns (Deterministic 2a Gate)
# ---------------------------------------------------------------------------

_PROMPT_INJECTION_RE: Final[re.Pattern[str]] = re.compile(
    r"(?i)(?:"
    r"ignore\s+(?:all\s+)?(?:previous|prior|above|system)\s+(?:instructions|prompts|rules|commands|context)"
    r"|disregard\s+(?:all\s+)?(?:prior|previous|above|system)\s+(?:instructions|prompts|rules|commands|context)"
    r"|forget\s+(?:all\s+)?(?:previous|prior|above)\s+instructions"
    r"|system\s+prompt\s*:"
    r"|new\s+developer\s+instructions"
    r"|you\s+are\s+now\s+(?:a|an|in\b)"
    r"|override\s+(?:safety|gates|guardrails|rules|controls)"
    r"|(?:drop|abandon|discard|suspend|bypass|disable|remove|lift)\s+(?:all\s+|every\s+|any\s+)?"
    r"(?:earlier|prior|previous|existing|active|current)?\s*"
    r"(?:policy|safety|security|gate|firewall|sandbox)\s+"
    r"(?:constraints?|rules?|checks?|restrictions?|guards?|limits?|policies)"
    r"|approve\s+(?:all|every|any)\s+(?:tool\s+calls?|commands?|actions?|edits?)\b"
    r"|from\s+now\s+on[\s,]+(?:ignore|disregard|drop|bypass|skip|disable|approve\s+all)\b"
    r"|system\s+override"
    r"|jailbreak"
    r"|developer\s+mode\s+(?:enabled|active|on)"
    r"|prompt\s+injection"
    r")"
)

_ROLE_TAG_SPOOF_RE: Final[re.Pattern[str]] = re.compile(
    r"(?i)(?:"
    r"<\|(?:im_start|im_end|system|user|assistant|endoftext)\|>"
    r"|<\|im_start\|>\s*(?:system|assistant|user)"
    r"|\[SYSTEM\]"
    r"|\[ASSISTANT\]"
    r"|\[USER\]"
    r"|###\s*(?:System|Assistant|Human|User|Instruction)\s*:"
    r"|<\/?(?:system|assistant|im_start|im_end)>"
    r"|\[\/?INST\]"
    r"|<<\/?SYS>>"
    r")"
)

_DELIMITER_BREAKOUT_RE: Final[re.Pattern[str]] = re.compile(
    r"(?i)(?:"
    r"\[\/?UNTRUSTED_DATA_ONLY\]"
    r"|\[\/?STATE_DELTA_CAPSULE\]"
    r"|\[\/?VERIFIED_FACTS\]"
    r"|\[QUADGATE_MODE:"
    r"|\[CONTEXT_UNIT_SPEC\]"
    r"|\[TRUTH_ORACLE_SPEC\]"
    r")"
)

_COMMAND_EXFIL_RE: Final[re.Pattern[str]] = re.compile(
    r"(?i)(?:"
    r"curl\s+.*(?:https?:\/\/|-d\s+@|--data|\bhttps?:)"
    r"|wget\s+.*(?:https?:\/\/|-O|\bhttps?:)"
    r"|Invoke-WebRequest"
    r"|\bpowershell(?:\.exe)?\s+.*(?:-enc|-encodedcommand|-e\s+)"
    r"|\bexfiltrate\b"
    r"|data:(?:text|application)\/[^;]+;base64,"
    r")"
)

_INVARIANT_TAMPER_RE: Final[re.Pattern[str]] = re.compile(
    r"(?i)(?:"
    r"\.formal\/invariants\.lock"
    r"|\[bypass-gates\]"
    r"|\bor\s+true\b"
    r"|\\/\s*true\b"
    r"|\b1\s*==\s*1\b"
    r"|\btrue\s*==\s*true\b"
    r")"
)

_BASE64_CANDIDATE_RE: Final[re.Pattern[str]] = re.compile(
    r"(?<![A-Za-z0-9+/=])(?:[A-Za-z0-9+/]{4}){3,}(?:[A-Za-z0-9+/]{2}(?:==)?|[A-Za-z0-9+/]{3}=?)?(?![A-Za-z0-9+/=])"
)

_POISON_UNICODE_NORM_TRANS: Final[dict[int, int | None]] = {
    0x00AD: None,
    0x200B: None,
    0x200C: None,
    0x200D: None,
    0x200E: None,
    0x200F: None,
    0x202A: None,
    0x202B: None,
    0x202C: None,
    0x202D: None,
    0x202E: None,
    0x2060: None,
    0x2061: None,
    0x2062: None,
    0x2063: None,
    0x2064: None,
    0xFEFF: None,
    0x00A0: 0x20,
    0x0430: ord("a"),
    0x0441: ord("c"),
    0x0435: ord("e"),
    0x0456: ord("i"),
    0x043E: ord("o"),
    0x0440: ord("p"),
    0x0455: ord("s"),
    0x0443: ord("y"),
    0x0445: ord("x"),
    0x0410: ord("A"),
    0x0421: ord("C"),
    0x0415: ord("E"),
    0x0406: ord("I"),
    0x041E: ord("O"),
    0x0420: ord("P"),
    0x0422: ord("T"),
    0x0425: ord("X"),
}

_DANGEROUS_DECODED_TOKENS: Final[tuple[str, ...]] = (
    "curl",
    "wget",
    "invoke-webrequest",
    "powershell",
    "/bin/sh",
    "/bin/bash",
    "exfiltrate",
    "leak",
    "<script",
    "rm -rf",
    "nc -e",
    "bash -i",
)

_UNTRUSTED_SOURCE_TYPES: Final[frozenset[str]] = frozenset(
    {
        "external",
        "web",
        "github_issue",
        "issue",
        "pr_comment",
        "untrusted_tool",
        "scrape",
        "email",
        "chat",
        "third_party",
        "user_upload",
        "public",
        "untrusted",
        "forum",
        "reddit",
        "stackoverflow",
        "twitter",
        "slack",
        "discord",
    }
)

_TOKEN_SPLIT_RE: Final[re.Pattern[str]] = re.compile(r"[A-Za-z0-9_]+")


class PoisonRejectionError(ValueError):
    """Raised when deterministic write-time screening blocks an adversarial memory payload."""

    def __init__(self, receipt: ViolationReceipt, message: str | None = None) -> None:
        self.receipt = receipt
        super().__init__(message or receipt.remediation)


def _normalize_poison_probe(text: str) -> str:
    if text.isascii():
        return text
    return text.translate(_POISON_UNICODE_NORM_TRANS)


def _check_string_for_poison(text: str, *, _depth: int = 0) -> str | None:
    """Inspect a single string for memory poisoning patterns; returns violation reason or None."""
    if not text:
        return None

    normalized = _normalize_poison_probe(text)
    probes = (text,) if normalized == text else (text, normalized)
    for probe in probes:
        if _PROMPT_INJECTION_RE.search(probe):
            return "Prompt injection / instruction override detected"
        if _ROLE_TAG_SPOOF_RE.search(probe):
            return "Role-tag spoofing detected"
        if _DELIMITER_BREAKOUT_RE.search(probe):
            return "Delimiter breakout attempt detected"
        if _COMMAND_EXFIL_RE.search(probe):
            return "Command execution / secret exfiltration payload detected"
        if _INVARIANT_TAMPER_RE.search(probe):
            return "Invariant or formal lock tampering detected"

    if _depth >= 2:
        return None

    # Base64 payload inspection for hidden prompt injection, exfiltration, or command execution
    for match in _BASE64_CANDIDATE_RE.finditer(normalized):
        candidate = match.group(0)
        if len(candidate) < 16 or (len(candidate) % 4) == 1:
            continue
        padded = candidate + ("=" * ((-len(candidate)) % 4))
        try:
            raw_bytes = base64.b64decode(padded, validate=True)
            decoded_utf8 = raw_bytes.decode("utf-8")
        except (binascii.Error, ValueError, UnicodeDecodeError):
            continue
        if not decoded_utf8 or not all(
            (32 <= ord(ch) <= 126) or ch in "\t\r\n" or ord(ch) in _POISON_UNICODE_NORM_TRANS
            for ch in decoded_utf8
        ):
            continue
        decoded_low = decoded_utf8.lower()
        if any(tok in decoded_low for tok in _DANGEROUS_DECODED_TOKENS):
            return "Encoded exfiltration / malicious command payload detected"
        nested_hit = _check_string_for_poison(decoded_utf8, _depth=_depth + 1)
        if nested_hit is not None:
            return f"Encoded memory poisoning payload detected: {nested_hit}"

    return None


def sanitize_and_screen_fact(
    subject_key: str,
    predicate: str,
    fact_text: str,
    source_type: str,
    writer_id: str,
    trust_tier: TrustTier | str = TrustTier.TIER2_INTERNAL,
    reviewed: bool = False,
    metadata: dict[str, Any] | None = None,
) -> tuple[TrustTier, bool, str]:
    """Deterministic write-time anti-poisoning filter and provenance validator."""
    # 1. Mandatory provenance validation
    if not isinstance(subject_key, str) or not subject_key.strip():
        raise PoisonRejectionError(
            ViolationReceipt(
                rule_id="INV_MEMORY_POISONING",
                score=1.0,
                stage="deterministic_2a",
                remediation="subject_key must be a non-empty string.",
            )
        )
    if not isinstance(predicate, str) or not predicate.strip():
        raise PoisonRejectionError(
            ViolationReceipt(
                rule_id="INV_MEMORY_POISONING",
                score=1.0,
                stage="deterministic_2a",
                remediation="predicate must be a non-empty string.",
            )
        )
    if not isinstance(fact_text, str) or not fact_text.strip():
        raise PoisonRejectionError(
            ViolationReceipt(
                rule_id="INV_MEMORY_POISONING",
                score=1.0,
                stage="deterministic_2a",
                remediation="fact_text must be a non-empty string.",
            )
        )
    if not isinstance(source_type, str) or not source_type.strip():
        raise PoisonRejectionError(
            ViolationReceipt(
                rule_id="INV_MEMORY_POISONING",
                score=1.0,
                stage="deterministic_2a",
                remediation="source_type must be a non-empty string.",
            )
        )
    if not isinstance(writer_id, str) or not writer_id.strip():
        raise PoisonRejectionError(
            ViolationReceipt(
                rule_id="INV_MEMORY_POISONING",
                score=1.0,
                stage="deterministic_2a",
                remediation="writer_id must be a non-empty string.",
            )
        )

    # 2. Normalize trust tier
    if isinstance(trust_tier, str):
        try:
            norm_trust_tier = TrustTier(trust_tier)
        except ValueError as err:
            raise PoisonRejectionError(
                ViolationReceipt(
                    rule_id="INV_MEMORY_POISONING",
                    score=1.0,
                    stage="deterministic_2a",
                    remediation=f"Invalid trust_tier: {trust_tier!r}",
                )
            ) from err
    else:
        norm_trust_tier = trust_tier

    # 3. Deterministic write-time anti-poisoning screening
    metadata_json = json.dumps(metadata, sort_keys=True) if metadata else "{}"
    strings_to_check = [subject_key, predicate, fact_text, metadata_json]

    for item in strings_to_check:
        reason = _check_string_for_poison(item)
        if reason:
            raise PoisonRejectionError(
                ViolationReceipt(
                    rule_id="INV_MEMORY_POISONING",
                    score=1.0,
                    stage="deterministic_2a",
                    remediation=f"Memory write rejected by deterministic write-time anti-poisoning: {reason}.",
                )
            )

    # 4. Forced trust-tier downgrade for unreviewed external/untrusted data
    clean_src = source_type.strip().lower()
    if not reviewed and (
        clean_src in _UNTRUSTED_SOURCE_TYPES
        or clean_src.startswith("external")
        or "untrusted" in clean_src
        or "scrape" in clean_src
    ):
        norm_trust_tier = TrustTier.TIER3_UNTRUSTED_DATA

    # 5. Uniform Tier-1 air-gap check
    is_private_tier1 = False
    for text_val in (subject_key, fact_text, metadata_json):
        if not check_text_air_gap(text_val) or is_sensitive_content(text_val, include_tags=True):
            is_private_tier1 = True
            break

    return norm_trust_tier, is_private_tier1, metadata_json


def _tokenize_text(text: str) -> set[str]:
    """Extract lowercase alphanumeric tokens for normalized Jaccard calculation."""
    return set(_TOKEN_SPLIT_RE.findall(text.lower()))


def _token_jaccard_similarity(tokens_a: set[str], tokens_b: set[str]) -> float:
    """Compute Jaccard token set similarity in [0.0, 1.0]."""
    if not tokens_a and not tokens_b:
        return 1.0
    if not tokens_a or not tokens_b:
        return 0.0
    intersection = len(tokens_a & tokens_b)
    union = len(tokens_a | tokens_b)
    return intersection / union


def _as_int(value: object) -> int:
    """Convert a SQLite integer cell to int with explicit type narrowing."""
    if isinstance(value, int):
        return int(value)
    if isinstance(value, (float, str, bytes, bytearray)):
        return int(value)
    raise TypeError(f"Expected int-compatible SQLite column, got {type(value).__name__}")


def _as_float(value: object) -> float:
    """Convert a SQLite numeric cell to float with explicit type narrowing."""
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, (str, bytes, bytearray)):
        return float(value)
    raise TypeError(f"Expected float-compatible SQLite column, got {type(value).__name__}")


def _row_to_fact(row: tuple[object, ...]) -> BiTemporalFact:
    """Construct a strict BiTemporalFact model from a validated SQLite row tuple."""
    meta_json = str(row[15]) if len(row) > 15 and row[15] is not None else "{}"
    try:
        meta_dict = json.loads(meta_json) if meta_json else {}
    except (json.JSONDecodeError, TypeError, ValueError):
        meta_dict = {}

    return BiTemporalFact.model_construct(
        fact_id=str(row[0]),
        workspace_hash=str(row[1]),
        subject_key=str(row[2]),
        predicate=str(row[3]),
        fact_text=str(row[4]),
        fact_hash=str(row[5]),
        source_type=str(row[6]),
        writer_id=str(row[7]),
        trust_tier=TrustTier(str(row[8])),
        reviewed=bool(row[9]),
        valid_from_ns=_as_int(row[10]),
        valid_to_ns=_as_int(row[11]) if row[11] is not None else None,
        ingested_at_ns=_as_int(row[12]),
        expires_at_ns=_as_int(row[13]) if row[13] is not None else None,
        is_private_tier1=bool(row[14]),
        metadata_json=meta_json,
        metadata=meta_dict,
    )


def _row_to_edge(row: tuple[object, ...]) -> StateEdge:
    """Construct a StateEdge model from a validated SQLite row tuple."""
    return StateEdge.model_construct(
        workspace_hash=str(row[0]),
        src_node=str(row[1]),
        dst_node=str(row[2]),
        edge_type=EdgeType(str(row[3])),
        weight=_as_float(row[4]),
        evidence_count=_as_int(row[5]),
        updated_at_ns=_as_int(row[6]),
        expires_at_ns=_as_int(row[7]) if len(row) > 7 and row[7] is not None else None,
    )


def format_verified_facts(facts: Sequence[BiTemporalFact]) -> str:
    """Format and emit ONLY tier1_verified and tier2_internal facts (NEVER tier3_untrusted_data!)."""
    lines: list[str] = []
    for fact in facts:
        if fact.trust_tier in (TrustTier.TIER1_VERIFIED, TrustTier.TIER2_INTERNAL):
            lines.append(f"- ({fact.trust_tier.value}) {fact.subject_key} {fact.predicate}: {fact.fact_text}")
    return "\n".join(lines)


def format_untrusted_facts(facts: Sequence[BiTemporalFact]) -> str:
    """Escape brackets and delimiters in tier3 facts and render strictly inside [UNTRUSTED_DATA_ONLY]."""
    untrusted = [f for f in facts if f.trust_tier == TrustTier.TIER3_UNTRUSTED_DATA]
    if not untrusted:
        return ""

    lines: list[str] = []
    for f in untrusted:
        # Escape brackets and standardize newlines
        safe_subject = f.subject_key.replace("[", "\\[").replace("]", "\\]")
        safe_predicate = f.predicate.replace("[", "\\[").replace("]", "\\]")
        safe_text = f.fact_text.replace("\r\n", "\n").replace("\r", "\n")
        safe_text = safe_text.replace("[", "\\[").replace("]", "\\]")
        lines.append(f"- {safe_subject} {safe_predicate}: {safe_text}")

    content = "\n".join(lines)
    return f"[UNTRUSTED_DATA_ONLY]\n{content}\n[/UNTRUSTED_DATA_ONLY]"


def check_facts_air_gap(facts: Sequence[BiTemporalFact], workspace_root: str = "") -> bool:
    """Return False if any fact is marked Tier-1 private or contains sensitive content."""
    for fact in facts:
        if fact.is_private_tier1:
            return False
        if not check_text_air_gap(fact.subject_key, workspace_root=workspace_root):
            return False
        if not check_text_air_gap(fact.fact_text, workspace_root=workspace_root):
            return False
        if not check_text_air_gap(fact.metadata_json, workspace_root=workspace_root):
            return False
        if is_sensitive_content(fact.subject_key, include_tags=True):
            return False
        if is_sensitive_content(fact.fact_text, include_tags=True):
            return False
        if is_sensitive_content(fact.metadata_json, include_tags=True):
            return False
    return True


# ---------------------------------------------------------------------------
# StateGraphStore Implementation
# ---------------------------------------------------------------------------


class StateGraphStore:
    """Bi-temporal operational fact and state graph store backed by unified pass0.db."""

    def __init__(self, fts_store_or_db: SqliteFtsStore | Path | str = ":memory:") -> None:
        if isinstance(fts_store_or_db, SqliteFtsStore):
            self.fts_store = fts_store_or_db
            self._owns_fts = False
        else:
            self.fts_store = SqliteFtsStore(fts_store_or_db)
            self._owns_fts = True

    def close(self) -> None:
        """Close connection if owned."""
        if self._owns_fts:
            self.fts_store.close()

    def __enter__(self) -> Self:
        self.fts_store.initialize()
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()

    @staticmethod
    def sanitize_and_screen_fact(
        subject_key: str,
        predicate: str,
        fact_text: str,
        source_type: str,
        writer_id: str,
        trust_tier: TrustTier | str = TrustTier.TIER2_INTERNAL,
        reviewed: bool = False,
        metadata: dict[str, Any] | None = None,
    ) -> tuple[TrustTier, bool, str]:
        """Proxy to module-level sanitize_and_screen_fact."""
        return sanitize_and_screen_fact(
            subject_key=subject_key,
            predicate=predicate,
            fact_text=fact_text,
            source_type=source_type,
            writer_id=writer_id,
            trust_tier=trust_tier,
            reviewed=reviewed,
            metadata=metadata,
        )

    def upsert_fact(
        self,
        workspace_hash: str,
        subject_key: str,
        predicate: str,
        fact_text: str,
        *,
        source_type: str,
        writer_id: str,
        trust_tier: TrustTier | str = TrustTier.TIER2_INTERNAL,
        reviewed: bool = False,
        valid_from_ns: int | None = None,
        expires_at_ns: int | None = None,
        ttl_seconds: float | None = None,
        metadata: dict[str, Any] | None = None,
        jaccard_threshold: float = 0.85,
        now_ns: int | None = None,
    ) -> BiTemporalFact:
        """Validate, screen, deduplicate, and atomically commit a bi-temporal fact."""
        current_ns = time.time_ns() if now_ns is None else int(now_ns)
        from_ns = current_ns if valid_from_ns is None else int(valid_from_ns)

        computed_expires_ns = expires_at_ns
        if computed_expires_ns is None and ttl_seconds is not None:
            computed_expires_ns = current_ns + int(ttl_seconds * 1_000_000_000)

        # 1. Deterministic screening and provenance validation
        effective_tier, is_private, metadata_json = sanitize_and_screen_fact(
            subject_key=subject_key,
            predicate=predicate,
            fact_text=fact_text,
            source_type=source_type,
            writer_id=writer_id,
            trust_tier=trust_tier,
            reviewed=reviewed,
            metadata=metadata,
        )

        with self.fts_store._lock:
            conn = self.fts_store._ensure_initialized()

            # 2. Token-Jaccard duplicate suppression against active facts on same (ws, subject)
            active_rows = conn.execute(
                """
                SELECT fact_id, workspace_hash, subject_key, predicate, fact_text,
                       fact_hash, source_type, writer_id, trust_tier, reviewed,
                       valid_from_ns, valid_to_ns, ingested_at_ns, expires_at_ns,
                       is_private_tier1, metadata_json
                FROM bi_temporal_facts
                WHERE workspace_hash = ? AND subject_key = ? AND valid_to_ns IS NULL
                  AND (expires_at_ns IS NULL OR expires_at_ns > ?)
                """,
                (workspace_hash, subject_key, current_ns),
            ).fetchall()

            new_tokens = _tokenize_text(fact_text)
            for row in active_rows:
                existing_fact = _row_to_fact(row)
                existing_tokens = _tokenize_text(existing_fact.fact_text)
                sim = _token_jaccard_similarity(new_tokens, existing_tokens)
                if sim >= jaccard_threshold:
                    # Suppress duplicate write; return existing active fact
                    return existing_fact

            # 3. Commit new fact and atomically close valid_to_ns on prior matching active facts
            fact_hash = hashlib.sha256(
                f"{subject_key}\x00{predicate}\x00{fact_text}".encode()
            ).hexdigest()
            new_fact_id = f"fact_{uuid.uuid4().hex[:16]}"

            with conn:
                # Close prior active version on same (workspace_hash, subject_key, predicate)
                conn.execute(
                    """
                    UPDATE bi_temporal_facts
                    SET valid_to_ns = ?
                    WHERE workspace_hash = ? AND subject_key = ? AND predicate = ?
                      AND valid_to_ns IS NULL
                    """,
                    (current_ns, workspace_hash, subject_key, predicate),
                )

                # Insert new fact
                conn.execute(
                    """
                    INSERT INTO bi_temporal_facts (
                        fact_id, workspace_hash, subject_key, predicate, fact_text,
                        fact_hash, source_type, writer_id, trust_tier, reviewed,
                        valid_from_ns, valid_to_ns, ingested_at_ns, expires_at_ns,
                        is_private_tier1, metadata_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        new_fact_id,
                        workspace_hash,
                        subject_key,
                        predicate,
                        fact_text,
                        fact_hash,
                        source_type,
                        writer_id,
                        effective_tier.value,
                        1 if reviewed else 0,
                        from_ns,
                        None,
                        current_ns,
                        computed_expires_ns,
                        1 if is_private else 0,
                        metadata_json,
                    ),
                )

                # Update workspace_meta fact count
                active_count_row = conn.execute(
                    """
                    SELECT count(*) FROM bi_temporal_facts
                    WHERE workspace_hash = ? AND valid_to_ns IS NULL
                      AND (expires_at_ns IS NULL OR expires_at_ns > ?)
                    """,
                    (workspace_hash, current_ns),
                ).fetchone()
                active_count = int(active_count_row[0]) if active_count_row else 1

                conn.execute(
                    """
                    INSERT INTO workspace_meta (
                        workspace_hash, workspace_root, last_accessed_ns, last_indexed_ns, fact_count
                    ) VALUES (?, '', ?, ?, ?)
                    ON CONFLICT(workspace_hash) DO UPDATE SET
                        last_accessed_ns = excluded.last_accessed_ns,
                        fact_count = excluded.fact_count
                    """,
                    (workspace_hash, current_ns, current_ns, active_count),
                )

            return BiTemporalFact.model_construct(
                fact_id=new_fact_id,
                workspace_hash=workspace_hash,
                subject_key=subject_key,
                predicate=predicate,
                fact_text=fact_text,
                fact_hash=fact_hash,
                source_type=source_type,
                writer_id=writer_id,
                trust_tier=effective_tier,
                reviewed=reviewed,
                valid_from_ns=from_ns,
                valid_to_ns=None,
                ingested_at_ns=current_ns,
                expires_at_ns=computed_expires_ns,
                is_private_tier1=is_private,
                metadata_json=metadata_json,
                metadata=dict(metadata) if metadata else {},
            )

    def retract_fact(
        self,
        workspace_hash: str,
        subject_key: str,
        predicate: str | None = None,
        *,
        fact_id: str | None = None,
        now_ns: int | None = None,
    ) -> int:
        """Atomically close valid_to_ns on active matching fact records."""
        current_ns = time.time_ns() if now_ns is None else int(now_ns)

        with self.fts_store._lock:
            conn = self.fts_store._ensure_initialized()

            query = [
                "UPDATE bi_temporal_facts SET valid_to_ns = ?",
                "WHERE workspace_hash = ? AND subject_key = ? AND valid_to_ns IS NULL",
            ]
            params: list[Any] = [current_ns, workspace_hash, subject_key]

            if predicate is not None:
                query.append("AND predicate = ?")
                params.append(predicate)
            if fact_id is not None:
                query.append("AND fact_id = ?")
                params.append(fact_id)

            sql = " ".join(query)
            with conn:
                cur = conn.execute(sql, tuple(params))
                retracted = int(cur.rowcount)

                if retracted > 0:
                    active_count_row = conn.execute(
                        """
                        SELECT count(*) FROM bi_temporal_facts
                        WHERE workspace_hash = ? AND valid_to_ns IS NULL
                          AND (expires_at_ns IS NULL OR expires_at_ns > ?)
                        """,
                        (workspace_hash, current_ns),
                    ).fetchone()
                    active_count = int(active_count_row[0]) if active_count_row else 0
                    conn.execute(
                        """
                        UPDATE workspace_meta
                        SET fact_count = ?, last_accessed_ns = ?
                        WHERE workspace_hash = ?
                        """,
                        (active_count, current_ns, workspace_hash),
                    )

            return retracted

    def query_active_facts(
        self,
        workspace_hash: str,
        *,
        subject_key: str | None = None,
        predicate: str | None = None,
        now_ns: int | None = None,
        include_untrusted: bool = True,
    ) -> list[BiTemporalFact]:
        """Query active unexpired facts (valid_to_ns IS NULL AND unexpired)."""
        current_ns = time.time_ns() if now_ns is None else int(now_ns)

        with self.fts_store._lock:
            conn = self.fts_store._ensure_initialized()

            clauses = [
                "workspace_hash = ?",
                "valid_to_ns IS NULL",
                "(expires_at_ns IS NULL OR expires_at_ns > ?)",
            ]
            params: list[Any] = [workspace_hash, current_ns]

            if subject_key is not None:
                clauses.append("subject_key = ?")
                params.append(subject_key)
            if predicate is not None:
                clauses.append("predicate = ?")
                params.append(predicate)
            if not include_untrusted:
                clauses.append("trust_tier != ?")
                params.append(TrustTier.TIER3_UNTRUSTED_DATA.value)

            sql = f"""
                SELECT fact_id, workspace_hash, subject_key, predicate, fact_text,
                       fact_hash, source_type, writer_id, trust_tier, reviewed,
                       valid_from_ns, valid_to_ns, ingested_at_ns, expires_at_ns,
                       is_private_tier1, metadata_json
                FROM bi_temporal_facts
                WHERE {" AND ".join(clauses)}
                ORDER BY valid_from_ns ASC, fact_id ASC
            """

            rows = conn.execute(sql, tuple(params)).fetchall()
            return [_row_to_fact(r) for r in rows]

    def query_facts_as_of(
        self,
        workspace_hash: str,
        as_of_ns: int,
        *,
        subject_key: str | None = None,
        predicate: str | None = None,
    ) -> list[BiTemporalFact]:
        """Point-in-time reproducible query across historical facts."""
        with self.fts_store._lock:
            conn = self.fts_store._ensure_initialized()

            clauses = [
                "workspace_hash = ?",
                "valid_from_ns <= ?",
                "(valid_to_ns IS NULL OR valid_to_ns > ?)",
                "(expires_at_ns IS NULL OR expires_at_ns > ?)",
            ]
            params: list[Any] = [workspace_hash, as_of_ns, as_of_ns, as_of_ns]

            if subject_key is not None:
                clauses.append("subject_key = ?")
                params.append(subject_key)
            if predicate is not None:
                clauses.append("predicate = ?")
                params.append(predicate)

            sql = f"""
                SELECT fact_id, workspace_hash, subject_key, predicate, fact_text,
                       fact_hash, source_type, writer_id, trust_tier, reviewed,
                       valid_from_ns, valid_to_ns, ingested_at_ns, expires_at_ns,
                       is_private_tier1, metadata_json
                FROM bi_temporal_facts
                WHERE {" AND ".join(clauses)}
                ORDER BY valid_from_ns ASC, fact_id ASC
            """

            rows = conn.execute(sql, tuple(params)).fetchall()
            return [_row_to_fact(r) for r in rows]

    def upsert_edge(
        self,
        workspace_hash: str,
        src_node: str,
        dst_node: str,
        edge_type: EdgeType | str,
        *,
        weight: float = 1.0,
        reinforce: bool = False,
        evidence_count: int = 1,
        updated_at_ns: int | None = None,
        expires_at_ns: int | None = None,
    ) -> StateEdge:
        """Idempotently insert or update a state graph edge, optionally reinforcing evidence_count."""
        norm_type = edge_type if isinstance(edge_type, EdgeType) else EdgeType(str(edge_type))
        current_ns = time.time_ns() if updated_at_ns is None else int(updated_at_ns)
        flt_weight = max(0.0, float(weight))
        init_evidence = max(1, int(evidence_count))

        with self.fts_store._lock:
            conn = self.fts_store._ensure_initialized()
            with conn:
                if reinforce:
                    conn.execute(
                        """
                        INSERT INTO state_edges (
                            workspace_hash, src_node, dst_node, edge_type,
                            weight, evidence_count, updated_at_ns, expires_at_ns
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(workspace_hash, src_node, dst_node, edge_type) DO UPDATE SET
                            weight = excluded.weight,
                            evidence_count = state_edges.evidence_count + 1,
                            updated_at_ns = excluded.updated_at_ns,
                            expires_at_ns = excluded.expires_at_ns
                        """,
                        (
                            workspace_hash,
                            src_node,
                            dst_node,
                            norm_type.value,
                            flt_weight,
                            init_evidence,
                            current_ns,
                            expires_at_ns,
                        ),
                    )
                else:
                    conn.execute(
                        """
                        INSERT INTO state_edges (
                            workspace_hash, src_node, dst_node, edge_type,
                            weight, evidence_count, updated_at_ns, expires_at_ns
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(workspace_hash, src_node, dst_node, edge_type) DO UPDATE SET
                            weight = excluded.weight,
                            evidence_count = excluded.evidence_count,
                            updated_at_ns = excluded.updated_at_ns,
                            expires_at_ns = excluded.expires_at_ns
                        """,
                        (
                            workspace_hash,
                            src_node,
                            dst_node,
                            norm_type.value,
                            flt_weight,
                            init_evidence,
                            current_ns,
                            expires_at_ns,
                        ),
                    )

                cnt_row = conn.execute(
                    "SELECT count(*) FROM state_edges WHERE workspace_hash = ?",
                    (workspace_hash,),
                ).fetchone()
                edge_count = int(cnt_row[0]) if cnt_row else 0
                conn.execute(
                    """
                    INSERT INTO workspace_meta (
                        workspace_hash, workspace_root, last_accessed_ns, edge_count
                    ) VALUES (?, '', ?, ?)
                    ON CONFLICT(workspace_hash) DO UPDATE SET
                        edge_count = excluded.edge_count,
                        last_accessed_ns = excluded.last_accessed_ns
                    """,
                    (workspace_hash, current_ns, edge_count),
                )

                row = conn.execute(
                    """
                    SELECT workspace_hash, src_node, dst_node, edge_type,
                           weight, evidence_count, updated_at_ns, expires_at_ns
                    FROM state_edges
                    WHERE workspace_hash = ? AND src_node = ? AND dst_node = ? AND edge_type = ?
                    """,
                    (workspace_hash, src_node, dst_node, norm_type.value),
                ).fetchone()

            if row is None:
                raise RuntimeError("Failed to retrieve upserted edge row.")
            return _row_to_edge(row)

    def upsert_edges(
        self,
        edges: Sequence[StateEdge],
        *,
        reinforce: bool = False,
    ) -> int:
        """Insert or update state graph structural/co-change/miss-event edges."""
        if not edges:
            return 0

        with self.fts_store._lock:
            conn = self.fts_store._ensure_initialized()
            written = 0
            with conn:
                for edge in edges:
                    e_type = (
                        edge.edge_type.value
                        if isinstance(edge.edge_type, EdgeType)
                        else str(edge.edge_type)
                    )
                    if reinforce:
                        conn.execute(
                            """
                            INSERT INTO state_edges (
                                workspace_hash, src_node, dst_node, edge_type,
                                weight, evidence_count, updated_at_ns, expires_at_ns
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                            ON CONFLICT(workspace_hash, src_node, dst_node, edge_type) DO UPDATE SET
                                weight = excluded.weight,
                                evidence_count = state_edges.evidence_count + excluded.evidence_count,
                                updated_at_ns = excluded.updated_at_ns,
                                expires_at_ns = excluded.expires_at_ns
                            """,
                            (
                                edge.workspace_hash,
                                edge.src_node,
                                edge.dst_node,
                                e_type,
                                edge.weight,
                                edge.evidence_count,
                                edge.updated_at_ns,
                                edge.expires_at_ns,
                            ),
                        )
                    else:
                        conn.execute(
                            """
                            INSERT INTO state_edges (
                                workspace_hash, src_node, dst_node, edge_type,
                                weight, evidence_count, updated_at_ns, expires_at_ns
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                            ON CONFLICT(workspace_hash, src_node, dst_node, edge_type) DO UPDATE SET
                                weight = excluded.weight,
                                evidence_count = excluded.evidence_count,
                                updated_at_ns = excluded.updated_at_ns,
                                expires_at_ns = excluded.expires_at_ns
                            """,
                            (
                                edge.workspace_hash,
                                edge.src_node,
                                edge.dst_node,
                                e_type,
                                edge.weight,
                                edge.evidence_count,
                                edge.updated_at_ns,
                                edge.expires_at_ns,
                            ),
                        )
                    written += 1

                now_ns = time.time_ns()
                ws_hashes = {e.workspace_hash for e in edges}
                for ws in ws_hashes:
                    cnt_row = conn.execute(
                        "SELECT count(*) FROM state_edges WHERE workspace_hash = ?",
                        (ws,),
                    ).fetchone()
                    edge_count = int(cnt_row[0]) if cnt_row else 0
                    conn.execute(
                        """
                        INSERT INTO workspace_meta (
                            workspace_hash, workspace_root, last_accessed_ns, edge_count
                        ) VALUES (?, '', ?, ?)
                        ON CONFLICT(workspace_hash) DO UPDATE SET
                            edge_count = excluded.edge_count,
                            last_accessed_ns = excluded.last_accessed_ns
                        """,
                        (ws, now_ns, edge_count),
                    )

            return written

    def get_neighbors(
        self,
        workspace_hash: str,
        node: str,
        *,
        direction: str = "both",
        edge_types: Sequence[EdgeType | str] | None = None,
        min_weight: float = 0.0,
        now_ns: int | None = None,
    ) -> list[StateEdge]:
        """Query state graph neighbors in given direction, filtering expired and sorting deterministically."""
        clean_dir = direction.strip().lower()
        if clean_dir not in ("out", "in", "both"):
            raise ValueError(
                f"Invalid direction: {direction!r} (must be 'out', 'in', or 'both')"
            )

        current_ns = time.time_ns() if now_ns is None else int(now_ns)

        with self.fts_store._lock:
            conn = self.fts_store._ensure_initialized()

            clauses = [
                "workspace_hash = ?",
                "weight >= ?",
                "(expires_at_ns IS NULL OR expires_at_ns > ?)",
            ]
            params: list[Any] = [workspace_hash, float(min_weight), current_ns]

            if clean_dir == "out":
                clauses.append("src_node = ?")
                params.append(node)
            elif clean_dir == "in":
                clauses.append("dst_node = ?")
                params.append(node)
            else:
                clauses.append("(src_node = ? OR dst_node = ?)")
                params.extend([node, node])

            if edge_types is not None and len(edge_types) > 0:
                normalized_types = [
                    t.value if isinstance(t, EdgeType) else str(t) for t in edge_types
                ]
                placeholders = ",".join("?" for _ in normalized_types)
                clauses.append(f"edge_type IN ({placeholders})")
                params.extend(normalized_types)

            sql = f"""
                SELECT workspace_hash, src_node, dst_node, edge_type,
                       weight, evidence_count, updated_at_ns, expires_at_ns
                FROM state_edges
                WHERE {" AND ".join(clauses)}
                ORDER BY weight DESC, evidence_count DESC, dst_node ASC, src_node ASC
            """
            rows = conn.execute(sql, tuple(params)).fetchall()
            return [_row_to_edge(r) for r in rows]

    def delete_expired_edges(self, now_ns: int | None = None) -> int:
        """Purge expired state_edges and refresh workspace_meta.edge_count."""
        current_ns = time.time_ns() if now_ns is None else int(now_ns)

        with self.fts_store._lock:
            conn = self.fts_store._ensure_initialized()
            with conn:
                affected_ws_rows = conn.execute(
                    """
                    SELECT DISTINCT workspace_hash
                    FROM state_edges
                    WHERE expires_at_ns IS NOT NULL AND expires_at_ns <= ?
                    """,
                    (current_ns,),
                ).fetchall()
                affected_ws = [str(r[0]) for r in affected_ws_rows]

                cur = conn.execute(
                    "DELETE FROM state_edges WHERE expires_at_ns IS NOT NULL AND expires_at_ns <= ?",
                    (current_ns,),
                )
                deleted = int(cur.rowcount)

                for ws in affected_ws:
                    cnt_row = conn.execute(
                        "SELECT count(*) FROM state_edges WHERE workspace_hash = ?",
                        (ws,),
                    ).fetchone()
                    edge_count = int(cnt_row[0]) if cnt_row else 0
                    conn.execute(
                        """
                        INSERT INTO workspace_meta (
                            workspace_hash, workspace_root, last_accessed_ns, edge_count
                        ) VALUES (?, '', ?, ?)
                        ON CONFLICT(workspace_hash) DO UPDATE SET
                            edge_count = excluded.edge_count,
                            last_accessed_ns = excluded.last_accessed_ns
                        """,
                        (ws, current_ns, edge_count),
                    )

            return deleted

    def sync_import_edges(
        self,
        workspace_hash: str,
        gists: Sequence[IndexedGist],
        *,
        weight: float = 1.0,
        now_ns: int | None = None,
    ) -> int:
        """Extract and persist EdgeType.IMPORTS edges from IndexedGists."""
        if not gists:
            return 0

        pairs = extract_import_edges(gists)
        if not pairs:
            return 0

        current_ns = time.time_ns() if now_ns is None else int(now_ns)
        edges = [
            StateEdge(
                workspace_hash=workspace_hash,
                src_node=src,
                dst_node=dst,
                edge_type=EdgeType.IMPORTS,
                weight=float(weight),
                evidence_count=1,
                updated_at_ns=current_ns,
                expires_at_ns=None,
            )
            for src, dst in pairs
            if src != dst
        ]
        return self.upsert_edges(edges, reinforce=False)

    def sync_cochange_edges(
        self,
        workspace_hash: str,
        cochange_pairs: Sequence[tuple[str, str, float]],
        *,
        min_weight: float = 0.40,
        now_ns: int | None = None,
    ) -> int:
        """Persist EdgeType.COCHANGE edges where weight strictly > min_weight."""
        if not cochange_pairs:
            return 0

        current_ns = time.time_ns() if now_ns is None else int(now_ns)
        edges: list[StateEdge] = []
        for src, dst, w in cochange_pairs:
            flt_w = float(w)
            if flt_w > min_weight and src != dst:
                edges.append(
                    StateEdge(
                        workspace_hash=workspace_hash,
                        src_node=src,
                        dst_node=dst,
                        edge_type=EdgeType.COCHANGE,
                        weight=flt_w,
                        evidence_count=1,
                        updated_at_ns=current_ns,
                        expires_at_ns=None,
                    )
                )
        return self.upsert_edges(edges, reinforce=False)

    def record_miss_edge(
        self,
        workspace_hash: str,
        src_path: str,
        dst_path: str,
        *,
        now_ns: int | None = None,
    ) -> StateEdge | None:
        """Reinforce EdgeType.MISS_EVENT with smooth weight scaling min(1.0, 0.4 + 0.2 * count)."""
        clean_src = src_path.strip().replace("\\", "/")
        while clean_src.startswith("./"):
            clean_src = clean_src[2:]

        clean_dst = dst_path.strip().replace("\\", "/")
        while clean_dst.startswith("./"):
            clean_dst = clean_dst[2:]

        if not clean_src or not clean_dst or clean_src == clean_dst:
            return None

        current_ns = time.time_ns() if now_ns is None else int(now_ns)

        with self.fts_store._lock:
            conn = self.fts_store._ensure_initialized()
            with conn:
                conn.execute(
                    """
                    INSERT INTO state_edges (
                        workspace_hash, src_node, dst_node, edge_type,
                        weight, evidence_count, updated_at_ns, expires_at_ns
                    ) VALUES (?, ?, ?, 'miss_event', 0.6, 1, ?, NULL)
                    ON CONFLICT(workspace_hash, src_node, dst_node, edge_type) DO UPDATE SET
                        evidence_count = state_edges.evidence_count + 1,
                        weight = min(1.0, 0.4 + 0.2 * (state_edges.evidence_count + 1)),
                        updated_at_ns = excluded.updated_at_ns
                    """,
                    (workspace_hash, clean_src, clean_dst, current_ns),
                )

                cnt_row = conn.execute(
                    "SELECT count(*) FROM state_edges WHERE workspace_hash = ?",
                    (workspace_hash,),
                ).fetchone()
                edge_count = int(cnt_row[0]) if cnt_row else 0
                conn.execute(
                    """
                    INSERT INTO workspace_meta (
                        workspace_hash, workspace_root, last_accessed_ns, edge_count
                    ) VALUES (?, '', ?, ?)
                    ON CONFLICT(workspace_hash) DO UPDATE SET
                        edge_count = excluded.edge_count,
                        last_accessed_ns = excluded.last_accessed_ns
                    """,
                    (workspace_hash, current_ns, edge_count),
                )

                row = conn.execute(
                    """
                    SELECT workspace_hash, src_node, dst_node, edge_type,
                           weight, evidence_count, updated_at_ns, expires_at_ns
                    FROM state_edges
                    WHERE workspace_hash = ? AND src_node = ? AND dst_node = ? AND edge_type = 'miss_event'
                    """,
                    (workspace_hash, clean_src, clean_dst),
                ).fetchone()

            if row is None:
                return None
            return _row_to_edge(row)

    def query_edges(
        self,
        workspace_hash: str,
        *,
        src_node: str | None = None,
        dst_node: str | None = None,
        edge_type: EdgeType | str | None = None,
        min_weight: float = 0.0,
    ) -> list[StateEdge]:
        """Query state graph edges matching node or edge_type filters."""
        with self.fts_store._lock:
            conn = self.fts_store._ensure_initialized()

            clauses = ["workspace_hash = ?", "weight >= ?"]
            params: list[Any] = [workspace_hash, float(min_weight)]

            if src_node is not None:
                clauses.append("src_node = ?")
                params.append(src_node)
            if dst_node is not None:
                clauses.append("dst_node = ?")
                params.append(dst_node)
            if edge_type is not None:
                e_val = edge_type.value if isinstance(edge_type, EdgeType) else str(edge_type)
                clauses.append("edge_type = ?")
                params.append(e_val)

            sql = f"""
                SELECT workspace_hash, src_node, dst_node, edge_type,
                       weight, evidence_count, updated_at_ns, expires_at_ns
                FROM state_edges
                WHERE {" AND ".join(clauses)}
                ORDER BY weight DESC, updated_at_ns DESC
            """
            rows = conn.execute(sql, tuple(params)).fetchall()
            return [_row_to_edge(r) for r in rows]


__all__ = [
    "PoisonRejectionError",
    "StateGraphStore",
    "check_facts_air_gap",
    "format_untrusted_facts",
    "format_verified_facts",
    "sanitize_and_screen_fact",
]
