"""SQLite FTS5 + trigram Pass-0 candidate store & Tier-1 air-gap filter."""

from __future__ import annotations

import json
import math
import os
import re
import sqlite3
import threading
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Final, Self

from pydantic import BaseModel, ConfigDict, Field

from quadgate.contracts import (
    IndexCompactionReport,
    IndexedGist,
    TrigramMode,
    WorkspaceStorageStats,
)

_CAMEL_BOUNDARY_1: Final[re.Pattern[str]] = re.compile(r"([a-z0-9])([A-Z])")
_CAMEL_BOUNDARY_2: Final[re.Pattern[str]] = re.compile(r"([A-Z]+)([A-Z][a-z])")
_QUERY_CHUNK_RE: Final[re.Pattern[str]] = re.compile(r"[A-Za-z0-9_]+")

_MAX_QUERY_CHUNKS: Final[int] = 16
_MAX_FTS_TERMS: Final[int] = 32
_TRIGRAM_SCAN_CAP: Final[int] = 128

_NATURAL_LANGUAGE_STOPWORDS: Final[frozenset[str]] = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "can",
        "could",
        "do",
        "does",
        "for",
        "from",
        "had",
        "has",
        "have",
        "how",
        "i",
        "in",
        "is",
        "it",
        "may",
        "might",
        "my",
        "not",
        "of",
        "on",
        "or",
        "please",
        "should",
        "that",
        "the",
        "this",
        "to",
        "was",
        "we",
        "were",
        "what",
        "when",
        "where",
        "which",
        "who",
        "why",
        "will",
        "with",
        "would",
        "you",
        "your",
    }
)

# Pre-compiled Pass-0 Tier-1 Air-Gap detectors (< 2 ms deterministic check).
_AIRGAP_TAG_RE: Final[re.Pattern[str]] = re.compile(
    r"\[(?:private|confidential|airgap|tier-?1(?:-private)?)\]",
    re.IGNORECASE,
)
_AIRGAP_TAG_HEADING_RE: Final[re.Pattern[str]] = re.compile(
    r"^[ \t]*+#{1,6}+[ \t]++\[(?:private|confidential|airgap|tier-?1(?:-private)?)\]",
    re.IGNORECASE | re.MULTILINE,
)
_AIRGAP_PRIVATE_DIR_RE: Final[re.Pattern[str]] = re.compile(
    r"(?<![A-Za-z0-9_])(?:"
    r"vault/private(?:/|$|[^A-Za-z0-9_])"
    r"|(?:private_vault|secrets|confidential|privileged|attorney_client|payroll|tax_ids)/"
    r")",
    re.IGNORECASE,
)
_PEM_EXT_RE: Final[re.Pattern[str]] = re.compile(r"\.pem(?=$|[^a-z0-9_-])")
_SSH_KEY_RE: Final[re.Pattern[str]] = re.compile(
    r"id_(?:rsa|ed25519|ecdsa|dsa)(?!\.pub\b)(?=$|[^a-z0-9_.-])"
)
_KEY_BOUNDARY_AFTER: Final[frozenset[str]] = frozenset(
    "0123456789abcdefghijklmnopqrstuvwxyz_-"
)
_KEY_TOKEN_DELIMS: Final[frozenset[str]] = frozenset(" \t\r\n\"'`,;:(=[{<")
_VALID_KEY_PATH_CHARS: Final[frozenset[str]] = frozenset(
    "0123456789abcdefghijklmnopqrstuvwxyz._/-~:"
)
_EXPLICIT_KEY_STEMS: Final[frozenset[str]] = frozenset(
    {
        "id_rsa",
        "id_ed25519",
        "id_ecdsa",
        "id_dsa",
        "privkey",
        "private",
        "private_key",
        "private-key",
        "tls",
        "tls_key",
        "tls-key",
        "ssl",
        "ssl_key",
        "ssl-key",
        "ca",
        "signing",
    }
)
_EXPLICIT_KEY_PREFIXES: Final[tuple[str, ...]] = (
    "tls_",
    "tls-",
    "ssl_",
    "ssl-",
    "priv_",
    "priv-",
    "private_",
    "private-",
    "ca_",
    "ca-",
    "signing_",
    "signing-",
)
_AIRGAP_ENV_FILE_RE: Final[re.Pattern[str]] = re.compile(
    r"(?<![A-Za-z0-9_])\.env"
    r"(?!\.(?:example|sample|template)\b)"
    r"(?:\.[A-Za-z0-9_-]+)?"
    r"(?=$|[^A-Za-z0-9_])",
    re.IGNORECASE,
)
_AIRGAP_SSN_RE: Final[re.Pattern[str]] = re.compile(
    r"(?<![0-9A-Za-z_-])(?!000|666|9\d\d)\d{3}-(?!00)\d{2}-(?!0000)\d{4}(?![0-9A-Za-z_-])"
)
# Fast literal-prefixed C scanner for SSN candidates (avoids lookbehind disabling fastsearch).
_SSN_MID_RE: Final[re.Pattern[str]] = re.compile(
    r"-(?!00)[0-9]{2}-(?!0000)[0-9]{4}(?![0-9A-Za-z_-])"
)
_AIRGAP_HIPAA_PHI_RE: Final[re.Pattern[str]] = re.compile(
    r"(?<![A-Za-z0-9_-])(?:"
    r"PHI[-_]MRN(?:[-_][A-Za-z0-9]++)*+(?![A-Za-z0-9_])"
    r"|(?:Patient\s++(?:MRN|ID|DOB)|Medical\s++Record\s++(?:Number|No\.?|#)|MRN)\s*+[:=]\s*+"
    r"(?!(?:REDACTED|NONE|N/A|NA|NULL|TBD|TODO|EXAMPLE|UNKNOWN|XXX)\b)"
    r"(?=[A-Za-z0-9_/-]{0,32}\d)[A-Za-z0-9][A-Za-z0-9_/-]{2,64}(?![A-Za-z0-9_-])"
    r"|Patient\s++SSN\s*+[:=]\s*+"
    r"(?!000|666|9\d\d)\d{3}-?(?!00)\d{2}-?(?!0000)\d{4}(?![A-Za-z0-9_-])"
    r")",
    re.IGNORECASE,
)
_AIRGAP_SECRET_RE: Final[re.Pattern[str]] = re.compile(
    r"(?<![A-Za-z0-9_-])(?>"
    r"sk-[A-Za-z0-9_-]{20,}+"
    r"|AKIA[0-9A-Z]{16}"
    r"|(?:gh[pousr]_|github_pat_)[A-Za-z0-9_]{22,}+"
    r"|AIza[0-9A-Za-z_-]{35,}+"
    r"|AQ\.[A-Za-z0-9_-]{30,}+"
    r"|xox[baprs]-[0-9A-Za-z-]{10,}+"
    r")(?![A-Za-z0-9_-])"
    r"|-----BEGIN\s++(?:(?!PRIVATE\s++KEY\b)[A-Z0-9]++\s++)*+PRIVATE\s++KEY(?:\s++BLOCK)?-----"
)

_EXT_STOPWORDS: Final[frozenset[str]] = frozenset(
    {
        "py",
        "pyi",
        "ts",
        "tsx",
        "js",
        "jsx",
        "rs",
        "go",
        "md",
        "txt",
        "csv",
        "json",
        "yaml",
        "yml",
        "rst",
    }
)
_BINARY_SKIP_EXTS: Final[frozenset[str]] = frozenset(
    {
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".ico",
        ".webp",
        ".woff",
        ".woff2",
        ".ttf",
        ".eot",
        ".zip",
        ".gz",
        ".tar",
        ".whl",
        ".so",
        ".dll",
        ".exe",
        ".pyd",
        ".pyc",
        ".sqlite",
        ".db",
        ".onnx",
        ".bin",
    }
)
_SENSITIVE_KEY_BASENAMES: Final[frozenset[str]] = frozenset(
    {"id_rsa", "id_ed25519", "id_ecdsa", "id_dsa"}
)
_PRIVATE_DIR_HINTS: Final[tuple[str, ...]] = (
    "vault/private",
    "private_vault",
    "secrets/",
    "confidential/",
    "privileged/",
    "attorney_client/",
    "payroll/",
    "tax_ids/",
)
_SSN_BOUNDARY_CHARS: Final[frozenset[str]] = frozenset(
    "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz_-"
)

_SELECT_GISTS_COLUMNS: Final[str] = (
    "g.workspace_hash, g.rel_path, g.content_hash, g.language, g.semantic_gist, "
    "g.symbols_json, g.imports_json, g.fan_in_count, g.mtime_ns, g.is_private_tier1, "
    "g.function_hashes_json, g.yield_boundary_count_json, g.yield_sites_json"
)

_FTS_EXACT_OR_PREFIX_SQL: Final[str] = f"""
SELECT {_SELECT_GISTS_COLUMNS}, bm25(gists_fts, 4.0, 3.0, 1.5, 1.0) AS bm25_score
FROM gists_fts f
JOIN gists g ON g.id = f.rowid
WHERE gists_fts MATCH ? AND g.workspace_hash = ?
ORDER BY bm25_score ASC, g.fan_in_count DESC, g.id ASC
LIMIT ?
"""

_TRIGRAM_CANDIDATE_SQL: Final[str] = f"""
SELECT {_SELECT_GISTS_COLUMNS}
FROM gists_trigram t
JOIN gists g ON g.id = t.rowid
WHERE gists_trigram MATCH ? AND g.workspace_hash = ?
LIMIT ?
"""


class Pass0CandidateResult(BaseModel):
    """Ranked Pass-0 local retrieval result with Tier-1 air-gap flag."""

    model_config = ConfigDict(extra="forbid")

    gists: list[IndexedGist] = Field(default_factory=list)
    scores: dict[str, float] = Field(default_factory=dict)
    cloud_egress_allowed: bool = True
    query_latency_ms: float = Field(default=0.0, ge=0.0)


def _has_valid_ssn(text: str) -> bool:
    """Fast literal-anchored SSN detector avoiding full-buffer lookbehind regex scans."""
    for match in _SSN_MID_RE.finditer(text):
        start = match.start()
        if start < 3:
            continue
        area = text[start - 3 : start]
        if not (area.isdigit() and area.isascii()):
            continue
        if start >= 4 and text[start - 4] in _SSN_BOUNDARY_CHARS:
            continue
        if area[0] == "9" or area in ("000", "666"):
            continue
        return True
    return False


def is_sensitive_content(text: str, *, include_tags: bool = False) -> bool:
    """Return True if text contains SSNs, HIPAA/PHI/MRN, private keys, or secret tokens."""
    if not text:
        return False
    if "-" in text and _has_valid_ssn(text):
        return True
    if (
        "sk-" in text
        or "AKIA" in text
        or "gh" in text
        or "AIza" in text
        or "AQ." in text
        or "xox" in text
        or "-----BEGIN" in text
    ) and _AIRGAP_SECRET_RE.search(text):
        return True
    if "[" in text:
        if "#" in text and _AIRGAP_TAG_HEADING_RE.search(text):
            return True
        if include_tags and _AIRGAP_TAG_RE.search(text):
            return True
    low = text.lower()
    return bool(
        ("mrn" in low or "patient" in low or "medical" in low)
        and _AIRGAP_HIPAA_PHI_RE.search(text)
    )


def _has_sensitive_key_ref(lowered: str) -> bool:
    """Fast literal-anchored detector for .pem, path/explicit .key, and SSH private key refs."""
    if ".pem" in lowered:
        for match in _PEM_EXT_RE.finditer(lowered):
            pos = match.start()
            if pos > 0 and (lowered[pos - 1].isalnum() or lowered[pos - 1] in "_-"):
                i = pos - 1
                limit = max(0, pos - 128)
                while i >= limit and lowered[i] not in _KEY_TOKEN_DELIMS:
                    i -= 1
                token = lowered[i + 1 : pos]
                if token and all(ch in _VALID_KEY_PATH_CHARS for ch in token):
                    return True
    if "id_" in lowered:
        for match in _SSH_KEY_RE.finditer(lowered):
            pos = match.start()
            if pos == 0 or lowered[pos - 1] == "/" or lowered[pos - 1] in _KEY_TOKEN_DELIMS:
                return True
    n = len(lowered)
    pos = lowered.find(".key", 1)
    while pos != -1:
        end_pos = pos + 4
        if end_pos >= n or lowered[end_pos] not in _KEY_BOUNDARY_AFTER:
            i = pos - 1
            limit = max(0, pos - 128)
            while i >= limit and lowered[i] not in _KEY_TOKEN_DELIMS:
                i -= 1
            token = lowered[i + 1 : pos]
            if token and all(ch in _VALID_KEY_PATH_CHARS for ch in token):
                if "/" in token:
                    _, _, stem = token.rpartition("/")
                    if stem and (stem[0].isalnum() or stem[0] == "_"):
                        return True
                elif token in _EXPLICIT_KEY_STEMS or token.startswith(_EXPLICIT_KEY_PREFIXES):
                    return True
        pos = lowered.find(".key", end_pos)
    return False


def is_sensitive_path(path_or_text: str, workspace_root: str = "") -> bool:
    """Return True if path_or_text or workspace_root references a Tier-1 path, key, .env, or tag."""
    for candidate, is_root in ((path_or_text, False), (workspace_root, True)):
        if not candidate:
            continue
        if "[" in candidate and _AIRGAP_TAG_RE.search(candidate):
            return True
        normalized = candidate.replace("\\", "/") if "\\" in candidate else candidate
        lowered = normalized.lower()
        if (is_root or "/" in lowered) and any(h in lowered for h in _PRIVATE_DIR_HINTS):
            normalized_dir = (
                f"{normalized}/" if (is_root and not normalized.endswith("/")) else normalized
            )
            if _AIRGAP_PRIVATE_DIR_RE.search(normalized_dir):
                return True
        if ".env" in lowered and _AIRGAP_ENV_FILE_RE.search(normalized):
            return True
        if not is_root and _has_sensitive_key_ref(lowered):
            return True
    return False


def check_text_air_gap(text: str, workspace_root: str = "") -> bool:
    """Return False if Tier-1 private paths, tags, PII/HIPAA, or secrets prohibit cloud egress."""
    if is_sensitive_path(text, workspace_root):
        return False
    if is_sensitive_content(text, include_tags=True):
        return False
    return not (workspace_root and is_sensitive_content(workspace_root, include_tags=True))


def is_sensitive_file(
    file_path: Path | str,
    workspace_root: str = "",
    *,
    max_bytes: int = 262_144,
) -> bool:
    """Return True if file_path is sensitive by path or by bounded inline content scan."""
    path_obj = Path(file_path)
    lower_name = path_obj.name.lower()
    if lower_name in _SENSITIVE_KEY_BASENAMES or path_obj.suffix.lower() in {".pem", ".key"}:
        return True
    if is_sensitive_path(str(file_path), workspace_root):
        return True
    if path_obj.suffix.lower() in _BINARY_SKIP_EXTS:
        return False
    try:
        if not path_obj.is_file():
            return False
        with path_obj.open("rb") as fh:
            raw = fh.read(max(1, max_bytes))
    except OSError:
        return False
    if not raw or b"\x00" in raw[:4096]:
        return False
    decoded = raw.decode("utf-8", errors="ignore")
    return is_sensitive_content(decoded, include_tags=False)


def _split_identifier_parts(chunk: str) -> list[str]:
    """Split snake_case and camelCase/PascalCase identifiers into lowercase tokens."""
    parts: list[str] = []
    for sub in chunk.split("_"):
        if not sub:
            continue
        spaced = _CAMEL_BOUNDARY_2.sub(r"\1 \2", _CAMEL_BOUNDARY_1.sub(r"\1 \2", sub))
        for token in spaced.split():
            parts.append(token.lower())
    return parts


def _build_expanded_tokens(rel_path: str, symbols: list[str], semantic_gist: str) -> str:
    """Expand compound identifiers into space-separated tokens for FTS5 indexing."""
    seen: set[str] = set()
    expanded: list[str] = []

    def _add(tok: str) -> None:
        if tok and tok not in seen:
            seen.add(tok)
            expanded.append(tok)

    for source in (rel_path, " ".join(symbols), semantic_gist):
        for chunk in _QUERY_CHUNK_RE.findall(source):
            parts = _split_identifier_parts(chunk)
            if len(parts) > 1:
                for part in parts:
                    _add(part)
                _add("".join(parts))

    return " ".join(expanded)


def _quote_fts_term(term: str) -> str:
    """Wrap a sanitized term in FTS5 double quotes so operators/punctuation cannot fail."""
    cleaned = term.replace('"', "")
    return f'"{cleaned}"'


def _extract_query_chunks(query: str) -> list[str]:
    """Extract ordered unique alphanumeric/underscore chunks from raw query text."""
    seen: set[str] = set()
    chunks: list[str] = []
    for raw in _QUERY_CHUNK_RE.findall(query):
        low = raw.lower()
        if low not in seen:
            seen.add(low)
            chunks.append(raw)
            if len(chunks) >= _MAX_QUERY_CHUNKS:
                break
    return chunks


def _build_chunk_expression(chunk: str) -> tuple[str, list[str]]:
    """Build a safe FTS5 sub-expression and flat token list for one identifier chunk."""
    low = chunk.lower()
    parts = _split_identifier_parts(chunk)
    variants: list[str] = []
    flat_tokens: list[str] = []

    def _add_flat(tok: str) -> None:
        if tok and tok not in flat_tokens:
            flat_tokens.append(tok)

    _add_flat(low)
    variants.append(_quote_fts_term(low))

    if len(parts) > 1:
        joined = "".join(parts)
        if joined != low:
            _add_flat(joined)
            variants.append(_quote_fts_term(joined))
        for part in parts:
            _add_flat(part)
        part_expr = " AND ".join(_quote_fts_term(part) for part in parts)
        variants.append(f"({part_expr})")

    if len(variants) == 1:
        return variants[0], flat_tokens
    return f"({' OR '.join(variants)})", flat_tokens


def _build_fts_queries(
    query: str,
) -> tuple[str | None, str | None, str | None, str | None, list[str]]:
    """Construct safe FTS5 (AND, OR, prefix, trigram) expressions and flat search terms."""
    chunks = _extract_query_chunks(query)
    if not chunks:
        return None, None, None, None, []

    content_chunks = [c for c in chunks if c.lower() not in _NATURAL_LANGUAGE_STOPWORDS]
    active_chunks = content_chunks if content_chunks else chunks

    and_clauses: list[str] = []
    or_tokens: list[str] = []
    seen_or: set[str] = set()

    for chunk in active_chunks:
        clause, flat = _build_chunk_expression(chunk)
        and_clauses.append(clause)
        for tok in flat:
            if tok not in seen_or and len(or_tokens) < _MAX_FTS_TERMS:
                seen_or.add(tok)
                or_tokens.append(tok)

    and_expr = " AND ".join(and_clauses) if len(and_clauses) > 1 else and_clauses[0]
    or_expr = " OR ".join(_quote_fts_term(tok) for tok in or_tokens)

    prefix_tokens = [tok for tok in or_tokens if len(tok) >= 3]
    prefix_expr = (
        " OR ".join(f"{_quote_fts_term(tok)}*" for tok in prefix_tokens)
        if prefix_tokens
        else None
    )

    trigram_terms: list[str] = []
    seen_tri: set[str] = set()
    for chunk in active_chunks:
        low = chunk.lower()
        if len(low) >= 3 and low not in seen_tri:
            seen_tri.add(low)
            trigram_terms.append(low)
    for tok in or_tokens:
        if len(tok) >= 3 and tok not in seen_tri:
            seen_tri.add(tok)
            trigram_terms.append(tok)
    trigram_terms = trigram_terms[:_MAX_QUERY_CHUNKS]
    trigram_expr = (
        " OR ".join(_quote_fts_term(term) for term in trigram_terms)
        if trigram_terms
        else None
    )

    return and_expr, or_expr, prefix_expr, trigram_expr, trigram_terms


def _as_int(value: object) -> int:
    """Convert a SQLite integer cell to ``int`` with explicit type narrowing."""
    if isinstance(value, int):
        return int(value)
    if isinstance(value, (float, str, bytes, bytearray)):
        return int(value)
    raise TypeError(f"Expected int-compatible SQLite column, got {type(value).__name__}")


def _as_float(value: object) -> float:
    """Convert a SQLite numeric cell to ``float`` with explicit type narrowing."""
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, (str, bytes, bytearray)):
        return float(value)
    raise TypeError(f"Expected float-compatible SQLite column, got {type(value).__name__}")


def _row_to_gist(row: tuple[object, ...]) -> IndexedGist:
    """Fast-construct an IndexedGist from a validated SQLite row tuple."""
    return IndexedGist.model_construct(
        workspace_hash=str(row[0]),
        rel_path=str(row[1]),
        content_hash=str(row[2]),
        language=str(row[3]),
        semantic_gist=str(row[4]),
        symbols=json.loads(str(row[5])),
        imports=json.loads(str(row[6])),
        fan_in_count=_as_int(row[7]),
        mtime_ns=_as_int(row[8]),
        is_private_tier1=bool(row[9]),
        function_hashes=json.loads(str(row[10])) if len(row) > 10 and row[10] else {},
        yield_boundary_count=json.loads(str(row[11])) if len(row) > 11 and row[11] else {},
        yield_sites=json.loads(str(row[12])) if len(row) > 12 and row[12] else {},
    )


def _rank_trigram_rows(
    rows: list[tuple[object, ...]],
    trigram_terms: list[str],
    limit: int,
) -> tuple[list[tuple[object, ...]], list[float]]:
    """Score bounded trigram candidate rows in memory by field importance and fan-in."""
    scored: list[tuple[tuple[int, int, str], float, tuple[object, ...]]] = []
    for row in rows:
        rel_path_low = str(row[1]).lower()
        symbols_low = str(row[5]).lower()
        gist_low = str(row[4]).lower()
        fan_in = _as_int(row[7])

        score = 0
        for term in trigram_terms:
            if term in rel_path_low:
                score += 100
            if term in symbols_low:
                score += 60
            if term in gist_low:
                score += 20
        scored.append(((-score, -fan_in, rel_path_low), float(score), row))

    scored.sort(key=lambda item: item[0])
    top = scored[:limit]
    return [item[2] for item in top], [item[1] for item in top]


def _normalize_pass0_scores(
    query: str,
    gists: list[IndexedGist],
    raw_scores: list[float],
    match_mode: str,
    total_ws_docs: int,
) -> dict[str, float]:
    """Normalize Pass-0 BM25/trigram scores cleanly into [0.0, 1.0] keyed by rel_path."""
    if not gists:
        return {}

    chunks = [
        c for c in _extract_query_chunks(query) if c.lower() not in _NATURAL_LANGUAGE_STOPWORDS
    ]
    meaningful: list[tuple[str, list[str]]] = []
    for chunk in chunks:
        low = chunk.lower()
        if low in _EXT_STOPWORDS:
            continue
        parts = [
            p
            for p in _split_identifier_parts(chunk)
            if p not in _NATURAL_LANGUAGE_STOPWORDS and p not in _EXT_STOPWORDS and len(p) >= 2
        ]
        meaningful.append((low, parts))
    if not meaningful:
        meaningful = [(c.lower(), _split_identifier_parts(c)) for c in chunks]

    query_low = query.lower().replace("\\", "/")
    mags = [max(0.0, float(val)) for val in raw_scores]
    max_mag = max(mags) if mags else 0.0
    idf_scale = max(0.5, math.log(max(3, total_ws_docs)))
    max_weight = float(len(meaningful)) * 3.0 if meaningful else 1.0

    normalized: dict[str, float] = {}
    for gist, mag in zip(gists, mags):
        rel_low = gist.rel_path.lower()
        sym_low = " ".join(gist.symbols).lower()
        gist_low = gist.semantic_gist.lower()

        hit_weight = 0.0
        for full_q, parts in meaningful:
            in_path = full_q in rel_low or (len(parts) > 1 and all(p in rel_low for p in parts))
            in_sym = full_q in sym_low or (len(parts) > 1 and all(p in sym_low for p in parts))
            in_gist = full_q in gist_low or (len(parts) > 1 and all(p in gist_low for p in parts))
            if in_path:
                hit_weight += 3.0
            elif in_sym:
                hit_weight += 2.2
            elif in_gist:
                hit_weight += 1.2
            elif parts:
                part_hits = sum(
                    1 for p in parts if p in rel_low or p in sym_low or p in gist_low
                )
                hit_weight += 1.0 * (part_hits / len(parts))
        cov = min(1.0, hit_weight / max_weight)

        stem = rel_low.rsplit("/", 1)[-1].rsplit(".", 1)[0]
        path_mentioned = (rel_low in query_low) or (len(stem) >= 4 and stem in query_low)

        if match_mode == "TRIGRAM":
            bm_sat = 1.0 - math.exp(-mag / 180.0)
            rel_norm = (mag / max_mag) if max_mag > 0.0 else 0.0
            score = 0.55 * bm_sat + 0.25 * rel_norm + 0.20 * cov
        else:
            bm_sat = 1.0 - math.exp(-mag / (3.2 * idf_scale))
            rel_norm = (mag / max_mag) if max_mag > 1e-4 else 0.0
            if max_mag <= 1e-4 and total_ws_docs <= 3:
                score = (0.45 + 0.55 * cov) if cov > 0.0 else 0.25
            else:
                score = 0.55 * bm_sat + 0.20 * rel_norm + 0.25 * cov
            if match_mode == "AND" and cov >= 0.20:
                score = max(score, 0.80)
            if not gist.is_private_tier1 and path_mentioned and mag > 4.0:
                score = min(1.0, max(score, 0.72 + 0.20 * bm_sat))

        normalized[gist.rel_path] = round(min(1.0, max(0.0, score)), 4)

    return normalized


_PROJECT_ROOT_MARKERS = (
    ".git",
    "pyproject.toml",
    "package.json",
    "Cargo.toml",
    "go.mod",
    "quadgate.toml",
    ".formal",
)
_UMBRELLA_ROOT_CACHE: dict[tuple[str, bool], tuple[int, bool]] = {}
_HOME_NORM_PAIR: tuple[str, str] | None = None


def _get_home_norm_pair() -> tuple[str, str]:
    global _HOME_NORM_PAIR
    if _HOME_NORM_PAIR is None:
        home_p = Path.home()
        home_norm = os.path.normcase(os.path.abspath(str(home_p))).rstrip("\\/")
        gemini_norm = os.path.normcase(os.path.abspath(str(home_p / ".gemini"))).rstrip("\\/")
        _HOME_NORM_PAIR = (home_norm, gemini_norm)
    return _HOME_NORM_PAIR


def is_broad_umbrella_workspace_root(workspace_root: str, file_count: int = 0) -> bool:
    """Return True if `workspace_root` is `$HOME`, a drive root, deleted worktree, or non-project umbrella folder."""
    raw = str(workspace_root or "").strip()
    if not raw:
        return False
    norm_slashes = raw.replace("\\", "/").lower()
    cand = Path(raw).expanduser()
    if "/.gemini/antigravity/worktrees/" in norm_slashes:
        try:
            if not cand.exists():
                return True
        except OSError:
            return True

    try:
        abs_norm = os.path.normcase(os.path.abspath(str(cand))).rstrip("\\/")
        home_norm, gemini_norm = _get_home_norm_pair()
    except OSError:
        return False

    if not abs_norm or abs_norm in {home_norm, gemini_norm} or cand.parent == cand:
        return True

    over_cap = file_count > 5000
    cache_key = (abs_norm, over_cap)
    try:
        st = os.stat(cand)
    except OSError:
        _UMBRELLA_ROOT_CACHE.pop(cache_key, None)
        return False

    # S_IFDIR == 0o040000
    if (st.st_mode & 0o170000) != 0o040000:
        return False

    cached = _UMBRELLA_ROOT_CACHE.get(cache_key)
    if cached is not None and cached[0] == st.st_mtime_ns:
        return cached[1]

    result = False
    try:
        if any(os.path.exists(os.path.join(str(cand), marker)) for marker in _PROJECT_ROOT_MARKERS):
            result = False
        elif over_cap:
            result = True
        else:
            child_git_repos = 0
            for idx, entry in enumerate(os.scandir(cand)):
                if idx >= 200:
                    break
                if entry.is_dir(follow_symlinks=False) and os.path.exists(
                    os.path.join(entry.path, ".git")
                ):
                    child_git_repos += 1
                    if child_git_repos >= 4:
                        result = True
                        break
    except OSError:
        return False

    if len(_UMBRELLA_ROOT_CACHE) >= 64:
        _UMBRELLA_ROOT_CACHE.clear()
    _UMBRELLA_ROOT_CACHE[cache_key] = (st.st_mtime_ns, result)
    return result


class SqliteFtsStore:
    """WAL-mode SQLite FTS5 + trigram candidate store (<4ms lookup)."""

    def __init__(
        self,
        db_path: Path | str = ":memory:",
        *,
        trigram_mode: TrigramMode | str = TrigramMode.BOUNDED,
        default_ttl_days: int = 30,
    ) -> None:
        self.db_path = db_path
        self.trigram_mode = TrigramMode(trigram_mode)
        self.default_ttl_days = default_ttl_days
        self._conn: sqlite3.Connection | None = None
        self._initialized: bool = False
        self._lock = threading.RLock()
        self._ws_counts: dict[str, int] = {}

    def __enter__(self) -> Self:
        self.initialize()
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()

    def _ensure_initialized(self) -> sqlite3.Connection:
        if not self._initialized or self._conn is None:
            self.initialize()
        assert self._conn is not None
        return self._conn

    def initialize(self) -> None:
        """Create WAL tables, FTS5 virtual tables, and trigram indices."""
        with self._lock:
            if self._initialized and self._conn is not None:
                return

            if isinstance(self.db_path, Path):
                self.db_path.parent.mkdir(parents=True, exist_ok=True)
                target = str(self.db_path)
            else:
                target = self.db_path
                if target != ":memory:" and not target.startswith("file:"):
                    Path(target).parent.mkdir(parents=True, exist_ok=True)

            conn = sqlite3.connect(target, check_same_thread=False)
            conn.execute("PRAGMA auto_vacuum = INCREMENTAL;")
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA synchronous=NORMAL;")
            conn.execute("PRAGMA temp_store=MEMORY;")
            conn.execute("PRAGMA cache_size=-16000;")
            conn.execute("PRAGMA busy_timeout=5000;")

            with conn:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS gists (
                        id INTEGER PRIMARY KEY,
                        workspace_hash TEXT NOT NULL,
                        rel_path TEXT NOT NULL,
                        content_hash TEXT NOT NULL,
                        language TEXT NOT NULL,
                        semantic_gist TEXT NOT NULL,
                        symbols_json TEXT NOT NULL,
                        imports_json TEXT NOT NULL,
                        fan_in_count INTEGER NOT NULL DEFAULT 0,
                        mtime_ns INTEGER NOT NULL DEFAULT 0,
                        is_private_tier1 INTEGER NOT NULL DEFAULT 0,
                        function_hashes_json TEXT NOT NULL DEFAULT '{}',
                        yield_boundary_count_json TEXT NOT NULL DEFAULT '{}',
                        yield_sites_json TEXT NOT NULL DEFAULT '{}',
                        UNIQUE(workspace_hash, rel_path)
                    )
                    """
                )
                existing_cols = {
                    str(col_row[1])
                    for col_row in conn.execute("PRAGMA table_info(gists)").fetchall()
                }
                for col_name in (
                    "function_hashes_json",
                    "yield_boundary_count_json",
                    "yield_sites_json",
                ):
                    if col_name not in existing_cols:
                        conn.execute(
                            f"ALTER TABLE gists ADD COLUMN {col_name} TEXT NOT NULL DEFAULT '{{}}'"
                        )
                conn.execute(
                    """
                    CREATE VIRTUAL TABLE IF NOT EXISTS gists_fts USING fts5(
                        rel_path,
                        symbols,
                        semantic_gist,
                        expanded_tokens,
                        tokenize='unicode61 remove_diacritics 2'
                    )
                    """
                )
                conn.execute(
                    """
                    CREATE VIRTUAL TABLE IF NOT EXISTS gists_trigram USING fts5(
                        rel_path,
                        symbols,
                        semantic_gist,
                        tokenize='trigram'
                    )
                    """
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS workspace_meta (
                        workspace_hash TEXT PRIMARY KEY,
                        workspace_root TEXT NOT NULL,
                        last_accessed_ns INTEGER NOT NULL,
                        last_indexed_ns INTEGER NOT NULL DEFAULT 0,
                        file_count INTEGER NOT NULL DEFAULT 0,
                        fact_count INTEGER NOT NULL DEFAULT 0,
                        edge_count INTEGER NOT NULL DEFAULT 0,
                        trigram_mode TEXT NOT NULL DEFAULT 'bounded',
                        pinned INTEGER NOT NULL DEFAULT 0,
                        ttl_days INTEGER NOT NULL DEFAULT 30
                    )
                    """
                )
                conn.execute(
                    """
                    CREATE INDEX IF NOT EXISTS idx_workspace_meta_accessed
                        ON workspace_meta(pinned, last_accessed_ns)
                    """
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS bi_temporal_facts (
                        fact_id TEXT PRIMARY KEY,
                        workspace_hash TEXT NOT NULL,
                        subject_key TEXT NOT NULL,
                        predicate TEXT NOT NULL,
                        fact_text TEXT NOT NULL,
                        fact_hash TEXT NOT NULL,
                        source_type TEXT NOT NULL,
                        writer_id TEXT NOT NULL,
                        trust_tier TEXT NOT NULL CHECK (
                            trust_tier IN ('tier1_verified', 'tier2_internal', 'tier3_untrusted_data')
                        ),
                        reviewed INTEGER NOT NULL DEFAULT 0,
                        valid_from_ns INTEGER NOT NULL,
                        valid_to_ns INTEGER,
                        ingested_at_ns INTEGER NOT NULL,
                        expires_at_ns INTEGER,
                        is_private_tier1 INTEGER NOT NULL DEFAULT 0,
                        metadata_json TEXT NOT NULL DEFAULT '{}'
                    )
                    """
                )
                conn.execute(
                    """
                    CREATE INDEX IF NOT EXISTS idx_facts_active
                        ON bi_temporal_facts(workspace_hash, valid_to_ns, expires_at_ns, subject_key)
                    """
                )
                conn.execute(
                    """
                    CREATE INDEX IF NOT EXISTS idx_facts_temporal
                        ON bi_temporal_facts(workspace_hash, subject_key, predicate, valid_from_ns)
                    """
                )
                conn.execute(
                    """
                    CREATE INDEX IF NOT EXISTS idx_facts_hash
                        ON bi_temporal_facts(workspace_hash, fact_hash)
                    """
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS state_edges (
                        workspace_hash TEXT NOT NULL,
                        src_node TEXT NOT NULL,
                        dst_node TEXT NOT NULL,
                        edge_type TEXT NOT NULL CHECK (
                            edge_type IN ('imports', 'cochange', 'miss_event', 'fact_ref', 'calls_hint')
                        ),
                        weight REAL NOT NULL DEFAULT 1.0,
                        evidence_count INTEGER NOT NULL DEFAULT 1,
                        updated_at_ns INTEGER NOT NULL,
                        expires_at_ns INTEGER,
                        PRIMARY KEY (workspace_hash, src_node, dst_node, edge_type)
                    )
                    """
                )
                conn.execute(
                    """
                    CREATE INDEX IF NOT EXISTS idx_edges_src
                        ON state_edges(workspace_hash, src_node, edge_type, weight DESC)
                    """
                )
                conn.execute(
                    """
                    CREATE INDEX IF NOT EXISTS idx_edges_dst
                        ON state_edges(workspace_hash, dst_node, edge_type, weight DESC)
                    """
                )

            self._conn = conn
            self._initialized = True

    def upsert_gists(self, gists: list[IndexedGist]) -> int:
        """Insert or update content-addressed file gists."""
        if not gists:
            return 0

        with self._lock:
            conn = self._ensure_initialized()

            # Deduplicate within the incoming batch (last entry wins per file).
            deduped: dict[tuple[str, str], IndexedGist] = {}
            for gist in gists:
                deduped[(gist.workspace_hash, gist.rel_path)] = gist

            paths_by_ws: dict[str, list[str]] = {}
            for ws_hash, rel_path in deduped:
                paths_by_ws.setdefault(ws_hash, []).append(rel_path)

            meta_rows = conn.execute(
                f"SELECT workspace_hash, trigram_mode FROM workspace_meta WHERE workspace_hash IN ({','.join('?' for _ in paths_by_ws)})",
                tuple(paths_by_ws.keys()),
            ).fetchall()
            ws_mode_map = {str(r[0]): TrigramMode(r[1]) for r in meta_rows}

            trigram_counts: dict[str, int] = {}
            for ws in paths_by_ws:
                mode = ws_mode_map.get(ws, self.trigram_mode)
                if mode == TrigramMode.BOUNDED:
                    cnt_row = conn.execute(
                        "SELECT count(*) FROM gists_trigram t JOIN gists g ON g.id = t.rowid WHERE g.workspace_hash = ?",
                        (ws,),
                    ).fetchone()
                    trigram_counts[ws] = int(cnt_row[0]) if cnt_row else 0

            existing_by_key: dict[
                tuple[str, str],
                tuple[int, str, str, str, str, str, int, int, int, str, str, str],
            ] = {}
            for ws_hash, ws_paths in paths_by_ws.items():
                if len(ws_paths) <= 64:
                    placeholders = ",".join("?" for _ in ws_paths)
                    rows = conn.execute(
                        f"""
                        SELECT rel_path, id, content_hash, language, semantic_gist,
                               symbols_json, imports_json, fan_in_count, mtime_ns, is_private_tier1,
                               function_hashes_json, yield_boundary_count_json, yield_sites_json
                        FROM gists
                        WHERE workspace_hash = ? AND rel_path IN ({placeholders})
                        """,
                        (ws_hash, *ws_paths),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        """
                        SELECT rel_path, id, content_hash, language, semantic_gist,
                               symbols_json, imports_json, fan_in_count, mtime_ns, is_private_tier1,
                               function_hashes_json, yield_boundary_count_json, yield_sites_json
                        FROM gists
                        WHERE workspace_hash = ?
                        """,
                        (ws_hash,),
                    ).fetchall()
                for r in rows:
                    existing_by_key[(ws_hash, str(r[0]))] = (
                        int(r[1]),
                        str(r[2]),
                        str(r[3]),
                        str(r[4]),
                        str(r[5]),
                        str(r[6]),
                        int(r[7]),
                        int(r[8]),
                        int(r[9]),
                        str(r[10]),
                        str(r[11]),
                        str(r[12]),
                    )

            written = 0
            with conn:
                for key, gist in deduped.items():
                    symbols_json = json.dumps(gist.symbols, separators=(",", ":"))
                    imports_json = json.dumps(gist.imports, separators=(",", ":"))
                    function_hashes_json = json.dumps(
                        gist.function_hashes, separators=(",", ":"), sort_keys=True
                    )
                    yield_boundary_count_json = json.dumps(
                        gist.yield_boundary_count, separators=(",", ":"), sort_keys=True
                    )
                    yield_sites_json = json.dumps(
                        gist.yield_sites, separators=(",", ":"), sort_keys=True
                    )
                    is_private_int = 1 if gist.is_private_tier1 else 0
                    existing = existing_by_key.get(key)

                    if existing is None:
                        cur = conn.execute(
                            """
                            INSERT INTO gists (
                                workspace_hash, rel_path, content_hash, language,
                                semantic_gist, symbols_json, imports_json,
                                fan_in_count, mtime_ns, is_private_tier1,
                                function_hashes_json, yield_boundary_count_json, yield_sites_json
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                gist.workspace_hash,
                                gist.rel_path,
                                gist.content_hash,
                                gist.language,
                                gist.semantic_gist,
                                symbols_json,
                                imports_json,
                                gist.fan_in_count,
                                gist.mtime_ns,
                                is_private_int,
                                function_hashes_json,
                                yield_boundary_count_json,
                                yield_sites_json,
                            ),
                        )
                        last_row_id = cur.lastrowid
                        if last_row_id is None:
                            raise RuntimeError("SQLite INSERT missing lastrowid")
                        row_id = int(last_row_id)
                        symbols_str = " ".join(gist.symbols)
                        expanded = _build_expanded_tokens(
                            gist.rel_path, gist.symbols, gist.semantic_gist
                        )
                        conn.execute(
                            """
                            INSERT INTO gists_fts (
                                rowid, rel_path, symbols, semantic_gist, expanded_tokens
                            ) VALUES (?, ?, ?, ?, ?)
                            """,
                            (row_id, gist.rel_path, symbols_str, gist.semantic_gist, expanded),
                        )
                        mode = ws_mode_map.get(gist.workspace_hash, self.trigram_mode)
                        if mode == TrigramMode.OFF:
                            pass
                        elif mode == TrigramMode.BOUNDED:
                            if trigram_counts.get(gist.workspace_hash, 0) < 2000:
                                conn.execute(
                                    """
                                    INSERT INTO gists_trigram (
                                        rowid, rel_path, symbols, semantic_gist
                                    ) VALUES (?, ?, ?, ?)
                                    """,
                                    (
                                        row_id,
                                        gist.rel_path,
                                        " ".join(gist.symbols[:32]),
                                        gist.semantic_gist[:240],
                                    ),
                                )
                                trigram_counts[gist.workspace_hash] = (
                                    trigram_counts.get(gist.workspace_hash, 0) + 1
                                )
                        else:
                            conn.execute(
                                """
                                INSERT INTO gists_trigram (
                                    rowid, rel_path, symbols, semantic_gist
                                ) VALUES (?, ?, ?, ?)
                                """,
                                (row_id, gist.rel_path, symbols_str, gist.semantic_gist),
                            )
                        written += 1
                        continue

                    (
                        row_id,
                        old_content_hash,
                        old_language,
                        old_semantic_gist,
                        old_symbols_json,
                        old_imports_json,
                        old_fan_in,
                        old_mtime_ns,
                        old_is_private,
                        old_function_hashes_json,
                        old_yield_boundary_count_json,
                        old_yield_sites_json,
                    ) = existing

                    if (
                        old_content_hash == gist.content_hash
                        and old_language == gist.language
                        and old_semantic_gist == gist.semantic_gist
                        and old_symbols_json == symbols_json
                        and old_imports_json == imports_json
                        and old_fan_in == gist.fan_in_count
                        and old_mtime_ns == gist.mtime_ns
                        and old_is_private == is_private_int
                        and old_function_hashes_json == function_hashes_json
                        and old_yield_boundary_count_json == yield_boundary_count_json
                        and old_yield_sites_json == yield_sites_json
                    ):
                        continue

                    conn.execute(
                        """
                        UPDATE gists
                        SET content_hash = ?,
                            language = ?,
                            semantic_gist = ?,
                            symbols_json = ?,
                            imports_json = ?,
                            fan_in_count = ?,
                            mtime_ns = ?,
                            is_private_tier1 = ?,
                            function_hashes_json = ?,
                            yield_boundary_count_json = ?,
                            yield_sites_json = ?
                        WHERE id = ?
                        """,
                        (
                            gist.content_hash,
                            gist.language,
                            gist.semantic_gist,
                            symbols_json,
                            imports_json,
                            gist.fan_in_count,
                            gist.mtime_ns,
                            is_private_int,
                            function_hashes_json,
                            yield_boundary_count_json,
                            yield_sites_json,
                            row_id,
                        ),
                    )

                    fts_changed = (
                        old_content_hash != gist.content_hash
                        or old_semantic_gist != gist.semantic_gist
                        or old_symbols_json != symbols_json
                    )
                    if fts_changed:
                        symbols_str = " ".join(gist.symbols)
                        expanded = _build_expanded_tokens(
                            gist.rel_path, gist.symbols, gist.semantic_gist
                        )
                        conn.execute("DELETE FROM gists_fts WHERE rowid = ?", (row_id,))
                        conn.execute(
                            """
                            INSERT INTO gists_fts (
                                rowid, rel_path, symbols, semantic_gist, expanded_tokens
                            ) VALUES (?, ?, ?, ?, ?)
                            """,
                            (row_id, gist.rel_path, symbols_str, gist.semantic_gist, expanded),
                        )
                        conn.execute("DELETE FROM gists_trigram WHERE rowid = ?", (row_id,))
                        mode = ws_mode_map.get(gist.workspace_hash, self.trigram_mode)
                        if mode == TrigramMode.OFF:
                            pass
                        elif mode == TrigramMode.BOUNDED:
                            if trigram_counts.get(gist.workspace_hash, 0) <= 2000:
                                conn.execute(
                                    """
                                    INSERT INTO gists_trigram (
                                        rowid, rel_path, symbols, semantic_gist
                                    ) VALUES (?, ?, ?, ?)
                                    """,
                                    (
                                        row_id,
                                        gist.rel_path,
                                        " ".join(gist.symbols[:32]),
                                        gist.semantic_gist[:240],
                                    ),
                                )
                        else:
                            conn.execute(
                                """
                                INSERT INTO gists_trigram (
                                    rowid, rel_path, symbols, semantic_gist
                                ) VALUES (?, ?, ?, ?)
                                """,
                                (row_id, gist.rel_path, symbols_str, gist.semantic_gist),
                            )

                    written += 1

                now_ns = time.time_ns()
                for ws_hash in paths_by_ws:
                    conn.execute(
                        """
                        INSERT INTO workspace_meta (
                            workspace_hash, workspace_root, last_accessed_ns, last_indexed_ns,
                            file_count, fact_count, edge_count, trigram_mode, pinned, ttl_days
                        ) VALUES (
                            ?, '', ?, ?,
                            (SELECT count(*) FROM gists WHERE workspace_hash = ?),
                            (SELECT count(*) FROM bi_temporal_facts WHERE workspace_hash = ?),
                            (SELECT count(*) FROM state_edges WHERE workspace_hash = ?),
                            ?, 0, ?
                        )
                        ON CONFLICT(workspace_hash) DO UPDATE SET
                            last_accessed_ns = excluded.last_accessed_ns,
                            last_indexed_ns = excluded.last_indexed_ns,
                            file_count = (SELECT count(*) FROM gists WHERE workspace_hash = excluded.workspace_hash)
                        """,
                        (
                            ws_hash,
                            now_ns,
                            now_ns,
                            ws_hash,
                            ws_hash,
                            ws_hash,
                            self.trigram_mode.value,
                            self.default_ttl_days,
                        ),
                    )

            for ws_hash in paths_by_ws:
                self._ws_counts.pop(ws_hash, None)
            return written

    def delete_gists(self, workspace_hash: str, rel_paths: Sequence[str]) -> int:
        """Delete removed file gists for a workspace from gists, gists_fts, and gists_trigram."""
        unique_paths = list(dict.fromkeys(p for p in rel_paths if p))
        if not workspace_hash or not unique_paths:
            return 0

        with self._lock:
            conn = self._ensure_initialized()
            row_ids: list[int] = []
            for idx in range(0, len(unique_paths), 500):
                chunk = unique_paths[idx : idx + 500]
                placeholders = ",".join("?" for _ in chunk)
                rows = conn.execute(
                    f"SELECT id FROM gists WHERE workspace_hash = ? AND rel_path IN ({placeholders})",
                    (workspace_hash, *chunk),
                ).fetchall()
                row_ids.extend(int(r[0]) for r in rows)

            if not row_ids:
                return 0

            with conn:
                for idx in range(0, len(row_ids), 500):
                    id_chunk = row_ids[idx : idx + 500]
                    placeholders = ",".join("?" for _ in id_chunk)
                    conn.execute(
                        f"DELETE FROM gists_fts WHERE rowid IN ({placeholders})",
                        tuple(id_chunk),
                    )
                    conn.execute(
                        f"DELETE FROM gists_trigram WHERE rowid IN ({placeholders})",
                        tuple(id_chunk),
                    )
                    conn.execute(
                        f"DELETE FROM gists WHERE id IN ({placeholders})",
                        tuple(id_chunk),
                    )

                now_ns = time.time_ns()
                conn.execute(
                    """
                    INSERT INTO workspace_meta (
                        workspace_hash, workspace_root, last_accessed_ns, last_indexed_ns,
                        file_count, fact_count, edge_count, trigram_mode, pinned, ttl_days
                    ) VALUES (
                        ?, '', ?, 0,
                        (SELECT count(*) FROM gists WHERE workspace_hash = ?),
                        (SELECT count(*) FROM bi_temporal_facts WHERE workspace_hash = ?),
                        (SELECT count(*) FROM state_edges WHERE workspace_hash = ?),
                        ?, 0, ?
                    )
                    ON CONFLICT(workspace_hash) DO UPDATE SET
                        last_accessed_ns = excluded.last_accessed_ns,
                        file_count = (SELECT count(*) FROM gists WHERE workspace_hash = excluded.workspace_hash)
                    """,
                    (
                        workspace_hash,
                        now_ns,
                        workspace_hash,
                        workspace_hash,
                        workspace_hash,
                        self.trigram_mode.value,
                        self.default_ttl_days,
                    ),
                )

            self._ws_counts.pop(workspace_hash, None)
            return len(row_ids)

    def register_workspace(
        self,
        workspace_hash: str,
        workspace_root: str = "",
        *,
        trigram_mode: TrigramMode | str | None = None,
        pinned: bool = False,
        ttl_days: int | None = None,
    ) -> None:
        """Register or update workspace metadata, retention policy, and trigram mode."""
        if not workspace_hash:
            return
        with self._lock:
            conn = self._ensure_initialized()
            mode_val = (
                TrigramMode(trigram_mode).value
                if trigram_mode is not None
                else self.trigram_mode.value
            )
            ttl_val = ttl_days if ttl_days is not None else self.default_ttl_days
            now_ns = time.time_ns()
            pinned_int = 1 if pinned else 0
            with conn:
                conn.execute(
                    """
                    INSERT INTO workspace_meta (
                        workspace_hash, workspace_root, last_accessed_ns, last_indexed_ns,
                        file_count, fact_count, edge_count, trigram_mode, pinned, ttl_days
                    ) VALUES (
                        ?, ?, ?, 0,
                        (SELECT count(*) FROM gists WHERE workspace_hash = ?),
                        (SELECT count(*) FROM bi_temporal_facts WHERE workspace_hash = ?),
                        (SELECT count(*) FROM state_edges WHERE workspace_hash = ?),
                        ?, ?, ?
                    )
                    ON CONFLICT(workspace_hash) DO UPDATE SET
                        workspace_root = CASE WHEN excluded.workspace_root != '' THEN excluded.workspace_root ELSE workspace_meta.workspace_root END,
                        trigram_mode = excluded.trigram_mode,
                        pinned = excluded.pinned,
                        ttl_days = excluded.ttl_days,
                        last_accessed_ns = excluded.last_accessed_ns
                    """,
                    (
                        workspace_hash,
                        workspace_root,
                        now_ns,
                        workspace_hash,
                        workspace_hash,
                        workspace_hash,
                        mode_val,
                        pinned_int,
                        ttl_val,
                    ),
                )
                if mode_val == TrigramMode.OFF.value:
                    conn.execute(
                        """
                        DELETE FROM gists_trigram
                        WHERE rowid IN (SELECT id FROM gists WHERE workspace_hash = ?)
                        """,
                        (workspace_hash,),
                    )

    def touch_workspace(self, workspace_hash: str, now_ns: int | None = None) -> None:
        """Update last_accessed_ns timestamp for a workspace."""
        if not workspace_hash:
            return
        ts = now_ns if now_ns is not None else time.time_ns()
        with self._lock:
            conn = self._ensure_initialized()
            with conn:
                conn.execute(
                    """
                    INSERT INTO workspace_meta (
                        workspace_hash, workspace_root, last_accessed_ns, last_indexed_ns,
                        file_count, fact_count, edge_count, trigram_mode, pinned, ttl_days
                    ) VALUES (
                        ?, '', ?, 0,
                        (SELECT count(*) FROM gists WHERE workspace_hash = ?),
                        (SELECT count(*) FROM bi_temporal_facts WHERE workspace_hash = ?),
                        (SELECT count(*) FROM state_edges WHERE workspace_hash = ?),
                        ?, 0, ?
                    )
                    ON CONFLICT(workspace_hash) DO UPDATE SET
                        last_accessed_ns = excluded.last_accessed_ns
                    """,
                    (
                        workspace_hash,
                        ts,
                        workspace_hash,
                        workspace_hash,
                        workspace_hash,
                        self.trigram_mode.value,
                        self.default_ttl_days,
                    ),
                )

    def set_workspace_pinned(self, workspace_hash: str, pinned: bool) -> None:
        """Set or clear the pinned retention flag for a workspace."""
        if not workspace_hash:
            return
        pinned_int = 1 if pinned else 0
        now_ns = time.time_ns()
        with self._lock:
            conn = self._ensure_initialized()
            with conn:
                conn.execute(
                    """
                    INSERT INTO workspace_meta (
                        workspace_hash, workspace_root, last_accessed_ns, last_indexed_ns,
                        file_count, fact_count, edge_count, trigram_mode, pinned, ttl_days
                    ) VALUES (
                        ?, '', ?, 0,
                        (SELECT count(*) FROM gists WHERE workspace_hash = ?),
                        (SELECT count(*) FROM bi_temporal_facts WHERE workspace_hash = ?),
                        (SELECT count(*) FROM state_edges WHERE workspace_hash = ?),
                        ?, ?, ?
                    )
                    ON CONFLICT(workspace_hash) DO UPDATE SET
                        pinned = excluded.pinned,
                        last_accessed_ns = excluded.last_accessed_ns
                    """,
                    (
                        workspace_hash,
                        now_ns,
                        workspace_hash,
                        workspace_hash,
                        workspace_hash,
                        self.trigram_mode.value,
                        pinned_int,
                        self.default_ttl_days,
                    ),
                )

    def set_workspace_trigram_mode(self, workspace_hash: str, mode: TrigramMode | str) -> None:
        """Configure trigram indexing mode ('bounded', 'off', 'full') for a workspace."""
        if not workspace_hash:
            return
        norm_mode = TrigramMode(mode)
        now_ns = time.time_ns()
        with self._lock:
            conn = self._ensure_initialized()
            with conn:
                conn.execute(
                    """
                    INSERT INTO workspace_meta (
                        workspace_hash, workspace_root, last_accessed_ns, last_indexed_ns,
                        file_count, fact_count, edge_count, trigram_mode, pinned, ttl_days
                    ) VALUES (
                        ?, '', ?, 0,
                        (SELECT count(*) FROM gists WHERE workspace_hash = ?),
                        (SELECT count(*) FROM bi_temporal_facts WHERE workspace_hash = ?),
                        (SELECT count(*) FROM state_edges WHERE workspace_hash = ?),
                        ?, 0, ?
                    )
                    ON CONFLICT(workspace_hash) DO UPDATE SET
                        trigram_mode = excluded.trigram_mode,
                        last_accessed_ns = excluded.last_accessed_ns
                    """,
                    (
                        workspace_hash,
                        now_ns,
                        workspace_hash,
                        workspace_hash,
                        workspace_hash,
                        norm_mode.value,
                        self.default_ttl_days,
                    ),
                )
                if norm_mode == TrigramMode.OFF:
                    conn.execute(
                        """
                        DELETE FROM gists_trigram
                        WHERE rowid IN (SELECT id FROM gists WHERE workspace_hash = ?)
                        """,
                        (workspace_hash,),
                    )

    def _measure_db_bytes(self) -> int:
        """Calculate total SQLite disk bytes (main + WAL + SHM) or memory page footprint."""
        if isinstance(self.db_path, Path):
            base_path = self.db_path
        elif (
            isinstance(self.db_path, str)
            and self.db_path != ":memory:"
            and not self.db_path.startswith("file:")
        ):
            base_path = Path(self.db_path)
        else:
            base_path = None

        if base_path is not None and base_path.exists():
            total = 0
            for p in (base_path, Path(str(base_path) + "-wal"), Path(str(base_path) + "-shm")):
                try:
                    if p.exists():
                        total += p.stat().st_size
                except OSError:
                    pass
            return total

        conn = self._conn
        if conn is not None:
            try:
                row_cnt = conn.execute("PRAGMA page_count;").fetchone()
                row_sz = conn.execute("PRAGMA page_size;").fetchone()
                if row_cnt is not None and row_sz is not None:
                    return int(row_cnt[0]) * int(row_sz[0])
            except sqlite3.Error:
                return 0
        return 0

    def _get_workspace_storage_stats(self) -> list[WorkspaceStorageStats]:
        """Aggregate workspace storage stats and metadata across the store."""
        conn = self._ensure_initialized()
        rows = conn.execute(
            """
            SELECT workspace_hash, workspace_root, last_accessed_ns, last_indexed_ns,
                   file_count, fact_count, edge_count, trigram_mode, pinned, ttl_days
            FROM workspace_meta
            ORDER BY last_accessed_ns ASC
            """
        ).fetchall()
        stats: list[WorkspaceStorageStats] = []
        for r in rows:
            stats.append(
                WorkspaceStorageStats(
                    workspace_hash=str(r[0]),
                    workspace_root=str(r[1]),
                    last_accessed_ns=int(r[2]),
                    last_indexed_ns=int(r[3]),
                    file_count=int(r[4]),
                    fact_count=int(r[5]),
                    edge_count=int(r[6]),
                    trigram_mode=TrigramMode(r[7]),
                    pinned=bool(r[8]),
                    ttl_days=int(r[9]),
                )
            )
        existing_hashes = {s.workspace_hash for s in stats}
        extra_rows = conn.execute(
            """
            SELECT workspace_hash, count(*), coalesce(max(mtime_ns), 0)
            FROM gists
            GROUP BY workspace_hash
            """
        ).fetchall()
        for er in extra_rows:
            wh = str(er[0])
            if wh not in existing_hashes:
                stats.append(
                    WorkspaceStorageStats(
                        workspace_hash=wh,
                        workspace_root="",
                        last_accessed_ns=int(er[2] or 0),
                        last_indexed_ns=int(er[2] or 0),
                        file_count=int(er[1]),
                        fact_count=0,
                        edge_count=0,
                        trigram_mode=self.trigram_mode,
                        pinned=False,
                        ttl_days=self.default_ttl_days,
                    )
                )
        return stats

    def evict_expired(
        self,
        *,
        now_ns: int | None = None,
        ttl_days_override: int | None = None,
        prune_orphans: bool = False,
    ) -> dict[str, int]:
        """Purge idle unpinned workspaces, umbrella/orphaned crawls, and expired temporal facts/edges."""
        now = now_ns if now_ns is not None else time.time_ns()
        with self._lock:
            conn = self._ensure_initialized()

            # Ensure any legacy workspaces in gists have meta entries
            with conn:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO workspace_meta (
                        workspace_hash, workspace_root, last_accessed_ns, last_indexed_ns,
                        file_count, fact_count, edge_count, trigram_mode, pinned, ttl_days
                    )
                    SELECT workspace_hash, '', coalesce(max(mtime_ns), 0), coalesce(max(mtime_ns), 0),
                           count(*), 0, 0, ?, 0, ?
                    FROM gists
                    WHERE workspace_hash NOT IN (SELECT workspace_hash FROM workspace_meta)
                    GROUP BY workspace_hash
                    """,
                    (self.trigram_mode.value, self.default_ttl_days),
                )

            # Query unpinned workspaces
            rows = conn.execute(
                """
                SELECT workspace_hash, workspace_root, last_accessed_ns, ttl_days, file_count
                FROM workspace_meta
                WHERE pinned = 0
                """
            ).fetchall()

            expired_ws: list[str] = []
            ns_per_day = 86_400_000_000_000
            for r in rows:
                ws_hash = str(r[0])
                ws_root = str(r[1] or "").strip()
                last_accessed = int(r[2])
                ttl = ttl_days_override if ttl_days_override is not None else int(r[3])
                file_cnt = int(r[4] or 0)
                cutoff_ns = ttl * ns_per_day
                if (
                    (now - last_accessed) > cutoff_ns
                    or (ws_root and is_broad_umbrella_workspace_root(ws_root, file_cnt))
                    or (not ws_root and (prune_orphans or file_cnt > 2000))
                ):
                    expired_ws.append(ws_hash)

            purged_gists_count = 0
            purged_facts_count = 0
            purged_edges_count = 0

            with conn:
                for ws_hash in expired_ws:
                    gist_rows = conn.execute(
                        "SELECT id FROM gists WHERE workspace_hash = ?", (ws_hash,)
                    ).fetchall()
                    row_ids = [int(r[0]) for r in gist_rows]
                    purged_gists_count += len(row_ids)
                    if row_ids:
                        for idx in range(0, len(row_ids), 500):
                            chunk = row_ids[idx : idx + 500]
                            placeholders = ",".join("?" for _ in chunk)
                            conn.execute(
                                f"DELETE FROM gists_fts WHERE rowid IN ({placeholders})",
                                tuple(chunk),
                            )
                            conn.execute(
                                f"DELETE FROM gists_trigram WHERE rowid IN ({placeholders})",
                                tuple(chunk),
                            )
                            conn.execute(
                                f"DELETE FROM gists WHERE id IN ({placeholders})",
                                tuple(chunk),
                            )

                    cur = conn.execute(
                        "DELETE FROM bi_temporal_facts WHERE workspace_hash = ?",
                        (ws_hash,),
                    )
                    purged_facts_count += max(0, cur.rowcount)

                    cur = conn.execute(
                        "DELETE FROM state_edges WHERE workspace_hash = ?",
                        (ws_hash,),
                    )
                    purged_edges_count += max(0, cur.rowcount)

                    conn.execute(
                        "DELETE FROM workspace_meta WHERE workspace_hash = ?",
                        (ws_hash,),
                    )
                    self._ws_counts.pop(ws_hash, None)

                # Purge expired temporal facts and edges across remaining workspaces
                cur_facts = conn.execute(
                    "DELETE FROM bi_temporal_facts WHERE expires_at_ns IS NOT NULL AND expires_at_ns <= ?",
                    (now,),
                )
                purged_facts_count += max(0, cur_facts.rowcount)

                cur_edges = conn.execute(
                    "DELETE FROM state_edges WHERE expires_at_ns IS NOT NULL AND expires_at_ns <= ?",
                    (now,),
                )
                purged_edges_count += max(0, cur_edges.rowcount)

            return {
                "purged_workspaces": len(expired_ws),
                "purged_gists": purged_gists_count,
                "purged_facts": purged_facts_count,
                "purged_edges": purged_edges_count,
            }

    def compact(
        self,
        *,
        now_ns: int | None = None,
        evict_ttl: bool = True,
        prune_orphans: bool = False,
        trigram_mode: TrigramMode | str | None = None,
        vacuum_pages: int = 0,
    ) -> IndexCompactionReport:
        """Compact storage, evict expired state, and execute incremental vacuuming."""
        t0 = time.perf_counter()
        with self._lock:
            conn = self._ensure_initialized()
            pre_bytes = self._measure_db_bytes()

            purged_workspaces = 0
            purged_gists = 0
            purged_facts = 0
            purged_edges = 0
            if evict_ttl:
                evict_res = self.evict_expired(now_ns=now_ns, prune_orphans=prune_orphans)
                purged_workspaces = evict_res.get("purged_workspaces", 0)
                purged_gists = evict_res.get("purged_gists", 0)
                purged_facts = evict_res.get("purged_facts", 0)
                purged_edges = evict_res.get("purged_edges", 0)

            purged_rows = purged_gists + purged_facts + purged_edges

            if trigram_mode is not None:
                norm_trigram_mode = TrigramMode(trigram_mode)
                self.trigram_mode = norm_trigram_mode
                with conn:
                    if norm_trigram_mode == TrigramMode.OFF:
                        conn.execute("DELETE FROM gists_trigram;")
                        conn.execute("UPDATE workspace_meta SET trigram_mode = 'off';")
                    elif norm_trigram_mode == TrigramMode.BOUNDED:
                        conn.execute("DELETE FROM gists_trigram;")
                        conn.execute("UPDATE workspace_meta SET trigram_mode = 'bounded';")
                        ws_rows = conn.execute("SELECT DISTINCT workspace_hash FROM gists").fetchall()
                        for ws_row in ws_rows:
                            ws_hash = ws_row[0]
                            gist_rows = conn.execute(
                                """
                                SELECT id, rel_path, symbols_json, semantic_gist
                                FROM gists
                                WHERE workspace_hash = ?
                                ORDER BY fan_in_count DESC, id ASC
                                LIMIT 2000
                                """,
                                (ws_hash,),
                            ).fetchall()
                            for g_id, rel_path, sym_json, gist_text in gist_rows:
                                try:
                                    sym_list = json.loads(sym_json)
                                except (json.JSONDecodeError, TypeError):
                                    sym_list = []
                                bounded_syms = " ".join(sym_list[:32])
                                bounded_gist = (gist_text or "")[:240]
                                conn.execute(
                                    """
                                    INSERT INTO gists_trigram (
                                        rowid, rel_path, symbols, semantic_gist
                                    ) VALUES (?, ?, ?, ?)
                                    """,
                                    (g_id, rel_path, bounded_syms, bounded_gist),
                                )
                    elif norm_trigram_mode == TrigramMode.FULL:
                        conn.execute("DELETE FROM gists_trigram;")
                        conn.execute("UPDATE workspace_meta SET trigram_mode = 'full';")
                        gist_rows = conn.execute(
                            "SELECT id, rel_path, symbols_json, semantic_gist FROM gists"
                        ).fetchall()
                        for g_id, rel_path, sym_json, gist_text in gist_rows:
                            try:
                                sym_list = json.loads(sym_json)
                            except (json.JSONDecodeError, TypeError):
                                sym_list = []
                            conn.execute(
                                """
                                INSERT INTO gists_trigram (
                                    rowid, rel_path, symbols, semantic_gist
                                ) VALUES (?, ?, ?, ?)
                                """,
                                (g_id, rel_path, " ".join(sym_list), gist_text or ""),
                            )

            with conn:
                try:
                    fts_cmd = "rebuild" if purged_gists > 0 else "optimize"
                    conn.execute(f"INSERT INTO gists_fts(gists_fts) VALUES('{fts_cmd}');")
                    conn.execute(f"INSERT INTO gists_trigram(gists_trigram) VALUES('{fts_cmd}');")
                except sqlite3.Error:
                    pass

            auto_vac = conn.execute("PRAGMA auto_vacuum;").fetchone()[0]
            migrated_auto_vacuum = False
            target_str = str(self.db_path)
            is_file_db = target_str != ":memory:" and not target_str.startswith("file:")
            if int(auto_vac) == 0:
                conn.execute("PRAGMA auto_vacuum = INCREMENTAL;")
                conn.execute("VACUUM;")
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE);").fetchall()
                migrated_auto_vacuum = True
            else:
                if vacuum_pages > 0:
                    conn.execute(f"PRAGMA incremental_vacuum({vacuum_pages});").fetchall()
                else:
                    prev_free: int | None = None
                    for _ in range(1024):
                        conn.execute("PRAGMA incremental_vacuum;").fetchall()
                        cur_free = int(conn.execute("PRAGMA freelist_count;").fetchone()[0])
                        if cur_free <= 0 or (prev_free is not None and cur_free >= prev_free):
                            break
                        prev_free = cur_free
                conn.commit()
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE);").fetchall()
                if (
                    is_file_db
                    and vacuum_pages <= 0
                    and purged_gists >= 1000
                    and self._measure_db_bytes() > 64 * 1024 * 1024
                ):
                    conn.execute("VACUUM;")
                    conn.execute("PRAGMA wal_checkpoint(TRUNCATE);").fetchall()

            post_bytes = self._measure_db_bytes()
            reclaimed_bytes = max(0, pre_bytes - post_bytes)
            workspaces = self._get_workspace_storage_stats()
            duration_ms = (time.perf_counter() - t0) * 1000.0

            return IndexCompactionReport(
                db_path=str(self.db_path),
                pre_bytes=pre_bytes,
                post_bytes=post_bytes,
                reclaimed_bytes=reclaimed_bytes,
                purged_workspaces=purged_workspaces,
                purged_rows=purged_rows,
                purged_facts=purged_facts,
                purged_edges=purged_edges,
                migrated_auto_vacuum=migrated_auto_vacuum,
                duration_ms=duration_ms,
                workspaces=workspaces,
            )

    def get_storage_stats(self) -> IndexCompactionReport:
        """Report storage metrics, page counts, and per-workspace telemetry."""
        with self._lock:
            self._ensure_initialized()
            curr_bytes = self._measure_db_bytes()
            workspaces = self._get_workspace_storage_stats()
            return IndexCompactionReport(
                db_path=str(self.db_path),
                pre_bytes=curr_bytes,
                post_bytes=curr_bytes,
                reclaimed_bytes=0,
                purged_workspaces=0,
                purged_rows=0,
                purged_facts=0,
                purged_edges=0,
                migrated_auto_vacuum=False,
                duration_ms=0.0,
                workspaces=workspaces,
            )

    def check_air_gap(self, text: str, workspace_root: str = "") -> bool:
        """Return False if Tier-1 paths, PII/HIPAA/PHI, or secrets prohibit cloud egress."""
        return check_text_air_gap(text, workspace_root)

    def get_gist(self, workspace_hash: str, rel_path: str) -> IndexedGist | None:
        """Fetch a single persisted IndexedGist by workspace_hash and rel_path."""
        if not workspace_hash or not rel_path:
            return None
        with self._lock:
            conn = self._ensure_initialized()
            row = conn.execute(
                f"SELECT {_SELECT_GISTS_COLUMNS} FROM gists g "
                "WHERE g.workspace_hash = ? AND g.rel_path = ? LIMIT 1",
                (workspace_hash, rel_path),
            ).fetchone()
            if row is None:
                return None
            return _row_to_gist(row)

    def has_private_gists(self, workspace_hash: str) -> bool:
        """Return True if any indexed gist for workspace_hash is flagged Tier-1 private."""
        with self._lock:
            conn = self._ensure_initialized()
            row = conn.execute(
                "SELECT 1 FROM gists WHERE workspace_hash = ? AND is_private_tier1 = 1 LIMIT 1",
                (workspace_hash,),
            ).fetchone()
            return row is not None

    def search_candidates(
        self,
        query: str,
        workspace_hash: str,
        limit: int = 32,
    ) -> Pass0CandidateResult:
        """Retrieve top-N candidates via BM25 + symbol-token hybrid search."""
        t0 = time.perf_counter()
        cloud_egress_allowed = self.check_air_gap(query)

        with self._lock:
            conn = self._ensure_initialized()

            if limit <= 0:
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                return Pass0CandidateResult(
                    gists=[],
                    scores={},
                    cloud_egress_allowed=cloud_egress_allowed,
                    query_latency_ms=elapsed_ms,
                )

            and_expr, or_expr, prefix_expr, trigram_expr, trigram_terms = _build_fts_queries(
                query
            )
            if and_expr is None:
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                return Pass0CandidateResult(
                    gists=[],
                    scores={},
                    cloud_egress_allowed=cloud_egress_allowed,
                    query_latency_ms=elapsed_ms,
                )

            match_mode = "AND"
            rows = conn.execute(
                _FTS_EXACT_OR_PREFIX_SQL,
                (and_expr, workspace_hash, limit),
            ).fetchall()

            if not rows and or_expr is not None and or_expr != and_expr:
                match_mode = "OR"
                rows = conn.execute(
                    _FTS_EXACT_OR_PREFIX_SQL,
                    (or_expr, workspace_hash, limit),
                ).fetchall()

            if not rows and prefix_expr is not None:
                match_mode = "PREFIX"
                rows = conn.execute(
                    _FTS_EXACT_OR_PREFIX_SQL,
                    (prefix_expr, workspace_hash, limit),
                ).fetchall()

            raw_scores: list[float] = []
            if rows:
                raw_scores = [max(0.0, -_as_float(row[-1])) for row in rows[:limit]]
            elif trigram_expr is not None:
                match_mode = "TRIGRAM"
                scan_limit = max(limit * 4, _TRIGRAM_SCAN_CAP)
                raw_trigram_rows = conn.execute(
                    _TRIGRAM_CANDIDATE_SQL,
                    (trigram_expr, workspace_hash, scan_limit),
                ).fetchall()
                if raw_trigram_rows:
                    rows, raw_scores = _rank_trigram_rows(raw_trigram_rows, trigram_terms, limit)

            total_ws_docs = 0
            if rows:
                cached_total = self._ws_counts.get(workspace_hash)
                if cached_total is None or cached_total < len(rows):
                    cnt_row = conn.execute(
                        "SELECT COUNT(*) FROM gists WHERE workspace_hash = ?",
                        (workspace_hash,),
                    ).fetchone()
                    cached_total = _as_int(cnt_row[0]) if cnt_row is not None else len(rows)
                    self._ws_counts[workspace_hash] = cached_total
                total_ws_docs = cached_total

        gists = [_row_to_gist(row) for row in rows[:limit]]
        scores = _normalize_pass0_scores(
            query,
            gists,
            raw_scores[: len(gists)],
            match_mode,
            total_ws_docs,
        )
        if cloud_egress_allowed and any(
            gist.is_private_tier1
            or gist.rel_path.lower().endswith((".pem", ".key"))
            or not check_text_air_gap(gist.rel_path)
            or is_sensitive_content(gist.semantic_gist, include_tags=True)
            for gist in gists
        ):
            cloud_egress_allowed = False

        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        return Pass0CandidateResult(
            gists=gists,
            scores=scores,
            cloud_egress_allowed=cloud_egress_allowed,
            query_latency_ms=elapsed_ms,
        )

    def close(self) -> None:
        """Close the underlying SQLite connection."""
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None
            self._initialized = False
            self._ws_counts.clear()


__all__ = [
    "IndexCompactionReport",
    "Pass0CandidateResult",
    "SqliteFtsStore",
    "TrigramMode",
    "WorkspaceStorageStats",
    "check_text_air_gap",
    "is_broad_umbrella_workspace_root",
    "is_sensitive_content",
    "is_sensitive_file",
    "is_sensitive_path",
]
