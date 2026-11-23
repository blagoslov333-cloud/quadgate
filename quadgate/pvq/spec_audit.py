"""Deterministic 3-line SPEC_AUDIT.md contract card builder, renderer, upserter, and validator."""

from __future__ import annotations

import re
from collections.abc import Iterable
from pathlib import Path

from quadgate.contracts import SpecAuditCard, VerificationReceipt
from quadgate.pvq.locks import load_invariants_lock

_PLACEHOLDER_EXACT = frozenset(
    {
        "tbd",
        "todo",
        "n/a",
        "na",
        "none",
        "nothing",
        "nil",
        "null",
        "unknown",
        "unspecified",
        "placeholder",
        "-",
        "...",
        "tba",
    }
)

_PLACEHOLDER_PREFIX_RE = re.compile(
    r"^(?:tbd|todo|n/?a|none|nothing|unknown|unspecified|placeholder)\b(?:\s*[:\-–—]|$)",
    re.IGNORECASE,
)

_NUMBERED_LINE_RE = re.compile(r"^([1-9][0-9]*)\.\s+(.*)$")
_SECTION_HEADER_RE = re.compile(r"^###\s+`([^`]+)`\s*$")
_MAX_LINE_LEN = 500


def _clean_single_line(text: str) -> str:
    return " ".join(str(text).replace("\r", " ").replace("\n", " ").split())


def _is_placeholder_text(text: str) -> bool:
    cleaned = _clean_single_line(text).strip(" .;:[](){}\"'`")
    if not cleaned:
        return True
    low = cleaned.lower()
    if low in _PLACEHOLDER_EXACT:
        return True
    return bool(_PLACEHOLDER_PREFIX_RE.match(cleaned))


def _bound_line(text: str, max_len: int = _MAX_LINE_LEN) -> str:
    cleaned = _clean_single_line(text)
    if len(cleaned) <= max_len:
        return cleaned
    return cleaned[: max_len - 3].rstrip() + "..."


def _resolve_lock_status(
    *,
    lock_status: str | None,
    workspace_root: Path | str | None,
    spec_path: str | None,
) -> str:
    if lock_status is not None and _clean_single_line(lock_status):
        return _clean_single_line(lock_status)
    if workspace_root is None:
        return "UNLOCKED (lock_status unspecified)"

    ws_path = Path(workspace_root)
    lock_file = ws_path / ".formal" / "invariants.lock"
    if not lock_file.exists():
        return "UNLOCKED (.formal/invariants.lock missing)"

    lock_map = load_invariants_lock(ws_path)
    if not lock_map:
        return "UNLOCKED (.formal/invariants.lock empty)"

    entries = list(lock_map.values())
    if spec_path:
        norm_sp = spec_path.replace("\\", "/").lstrip("./")
        matched = [
            e
            for e in entries
            if e.spec_path == norm_sp or e.spec_path.rsplit("/", 1)[-1] == norm_sp.rsplit("/", 1)[-1]
        ]
        if matched:
            entries = matched

    digest_preview = entries[0].sha256[:12]
    return f"LOCKED ({len(entries)} invariant(s) in .formal/invariants.lock, sha256:{digest_preview}...)"


def _format_triad_summary(receipt: VerificationReceipt, states_checked: int) -> str:
    if receipt.triad is None:
        return f"status={receipt.status.value}, states_checked={states_checked}"
    t = receipt.triad
    triad_word = "PASS" if t.all_passed else "FAIL"
    return (
        f"Triad={triad_word} "
        f"(safety={t.safety_passed}, canary={t.non_vacuity_passed}, liveness={t.liveness_passed}), "
        f"status={receipt.status.value}, states_checked={states_checked}"
    )


def build_spec_audit_card(
    receipt: VerificationReceipt,
    *,
    module_name: str = "unknown_module",
    fn_name: str | None = None,
    fn_ast_hash: str | None = None,
    lock_status: str | None = None,
    workspace_root: Path | str | None = None,
    spec_path: str | None = None,
    states_checked: int | None = None,
    proven_law: str | None = None,
    assumed_preconditions: str = "",
    external_vendor_assumptions: Iterable[str] | None = None,
    out_of_scope: str | None = None,
    out_of_scope_and_receipt: str | None = None,
) -> SpecAuditCard:
    """Build a deterministic SpecAuditCard from a VerificationReceipt and explicit contract metadata."""
    resolved_module = _clean_single_line(module_name) or "unknown_module"
    resolved_fn = _clean_single_line(fn_name or receipt.fn_name)
    resolved_ast_hash = _clean_single_line(fn_ast_hash or receipt.fn_ast_hash)
    resolved_lock = _resolve_lock_status(
        lock_status=lock_status,
        workspace_root=workspace_root,
        spec_path=spec_path,
    )
    resolved_states = (
        int(states_checked)
        if states_checked is not None
        else (receipt.triad.states_explored if receipt.triad is not None else 0)
    )

    triad_summary = _format_triad_summary(receipt, resolved_states)
    raw_proven = _clean_single_line(proven_law) if proven_law is not None else ""
    if not raw_proven:
        resolved_proven = triad_summary
    elif _is_placeholder_text(raw_proven):
        resolved_proven = raw_proven
    else:
        resolved_proven = (
            raw_proven
            if "states_checked=" in raw_proven or "Triad=" in raw_proven
            else f"{raw_proven} ({triad_summary})"
        )

    vendor_list = [
        _clean_single_line(item)
        for item in (external_vendor_assumptions or ())
        if _clean_single_line(item)
    ]
    precond_clean = _clean_single_line(assumed_preconditions)
    if precond_clean and vendor_list:
        missing_vendors = [v for v in vendor_list if v not in precond_clean]
        resolved_precond = (
            f"{precond_clean}; Vendor SLAs: {'; '.join(missing_vendors)}"
            if missing_vendors
            else precond_clean
        )
    elif precond_clean:
        resolved_precond = precond_clean
    elif vendor_list:
        non_placeholder_vendors = [v for v in vendor_list if not _is_placeholder_text(v)]
        resolved_precond = (
            f"Vendor SLAs: {'; '.join(non_placeholder_vendors)}"
            if non_placeholder_vendors
            else vendor_list[0]
        )
    else:
        resolved_precond = "MISSING"

    raw_scope = (
        out_of_scope_and_receipt
        if out_of_scope_and_receipt is not None
        else (out_of_scope or "")
    )
    scope_clean = _clean_single_line(raw_scope) or "MISSING"
    receipt_digest = receipt.receipt_sha256 or receipt.receipt_id
    if "fn_ast_hash=" in scope_clean and "receipt_sha256=" in scope_clean:
        resolved_scope_receipt = scope_clean
    else:
        resolved_scope_receipt = (
            f"{scope_clean} | fn_ast_hash={resolved_ast_hash} | lock={resolved_lock} | "
            f"solver={receipt.solver.value} | status={receipt.status.value} | "
            f"receipt_sha256={receipt_digest}"
        )

    return SpecAuditCard(
        module_name=resolved_module,
        fn_name=resolved_fn,
        fn_ast_hash=resolved_ast_hash,
        lock_status=resolved_lock,
        proven_law=resolved_proven,
        assumed_preconditions=resolved_precond,
        out_of_scope_and_receipt=resolved_scope_receipt,
        states_checked=resolved_states,
        external_vendor_assumptions=vendor_list,
    )


def render_spec_audit_markdown(card: SpecAuditCard) -> str:
    """Render a bounded, deterministic 3-line SPEC_AUDIT.md section for a component."""
    proven_text = _clean_single_line(card.proven_law)
    if (
        not _is_placeholder_text(proven_text)
        and "states_checked" not in proven_text
        and f"{card.states_checked}" not in proven_text
    ):
        proven_text = f"{proven_text} (states_checked={card.states_checked})"

    precond_text = _clean_single_line(card.assumed_preconditions)
    if card.external_vendor_assumptions and not _is_placeholder_text(precond_text):
        extras = [
            _clean_single_line(v)
            for v in card.external_vendor_assumptions
            if _clean_single_line(v) and _clean_single_line(v) not in precond_text
        ]
        if extras:
            precond_text = f"{precond_text}; Vendor SLAs: {'; '.join(extras)}"

    scope_text = _clean_single_line(card.out_of_scope_and_receipt)
    meta_parts: list[str] = []
    if card.fn_ast_hash not in scope_text:
        meta_parts.append(f"fn_ast_hash={card.fn_ast_hash}")
    if card.lock_status not in scope_text:
        meta_parts.append(f"lock={card.lock_status}")
    if meta_parts:
        scope_text = f"{scope_text} | {' | '.join(meta_parts)}"

    line1 = _bound_line(f"1. **Proven Law & Triad:** {proven_text}")
    line2 = _bound_line(
        f"2. **Assumed Preconditions (Unchecked External SLAs):** {precond_text}"
    )
    line3 = _bound_line(f"3. **Explicit Out-of-Scope & Receipt:** {scope_text}")

    return "\n".join(
        [
            f"### `{card.module_name}::{card.fn_name}`",
            line1,
            line2,
            line3,
            "",
        ]
    )


def _split_scope_clause(out_of_scope_and_receipt: str) -> str:
    head = out_of_scope_and_receipt.split("|", 1)[0]
    head = re.split(r";\s*receipt\b", head, maxsplit=1, flags=re.IGNORECASE)[0]
    return head.strip()


def _validate_single_card_obj(card: SpecAuditCard) -> list[str]:
    errors: list[str] = []
    if _is_placeholder_text(card.fn_ast_hash):
        errors.append("SpecAuditCard missing valid fn_ast_hash.")
    if _is_placeholder_text(card.lock_status):
        errors.append("SpecAuditCard missing valid .formal/invariants.lock status.")
    if _is_placeholder_text(card.proven_law):
        errors.append("Line 1 (Proven Law & Triad) is missing or contains placeholder text.")
    if _is_placeholder_text(card.assumed_preconditions):
        errors.append(
            "Line 2 (Assumed Preconditions / External SLAs) is missing or contains placeholder text."
        )
    if any(_is_placeholder_text(v) for v in card.external_vendor_assumptions):
        errors.append(
            "external_vendor_assumptions contains empty or placeholder entries."
        )
    scope_clause = _split_scope_clause(card.out_of_scope_and_receipt)
    if _is_placeholder_text(scope_clause):
        errors.append(
            "Line 3 (Explicit Out-of-Scope & Receipt) is missing an explicit out-of-scope boundary."
        )
    return errors


def _validate_markdown_section(section_text: str, label: str = "SPEC_AUDIT") -> list[str]:
    errors: list[str] = []
    numbered: dict[int, str] = {}
    extra_numbered: list[str] = []

    for raw_line in section_text.splitlines():
        stripped = raw_line.strip()
        m = _NUMBERED_LINE_RE.match(stripped)
        if not m:
            continue
        num = int(m.group(1))
        body = m.group(2).strip()
        if num in (1, 2, 3) and num not in numbered:
            numbered[num] = body
        else:
            extra_numbered.append(stripped)

    if extra_numbered or len(numbered) != 3 or set(numbered.keys()) != {1, 2, 3}:
        errors.append(
            f"{label}: expected exactly 3 numbered contract lines (1., 2., 3.), found {sorted(numbered.keys())}."
        )
        return errors

    def _strip_label_prefix(line_body: str) -> str:
        # Remove leading markdown bold label such as "**Proven Law & Triad:**"
        stripped = re.sub(r"^\*\*[^*]+?\*\*\s*:?\s*", "", line_body).strip()
        return stripped

    val1 = _strip_label_prefix(numbered[1])
    val2 = _strip_label_prefix(numbered[2])
    val3 = _strip_label_prefix(numbered[3])

    if "proven law" not in numbered[1].lower() or _is_placeholder_text(val1):
        errors.append(f"{label}: Line 1 (Proven Law & Triad) is missing or placeholder.")
    if "assumed preconditions" not in numbered[2].lower() or _is_placeholder_text(val2):
        errors.append(
            f"{label}: Line 2 (Assumed Preconditions) is missing or contains placeholder text."
        )
    scope_clause = _split_scope_clause(val3)
    if "out-of-scope" not in numbered[3].lower() or _is_placeholder_text(scope_clause):
        errors.append(
            f"{label}: Line 3 (Explicit Out-of-Scope & Receipt) is missing or contains placeholder text."
        )
    if "fn_ast_hash=" not in val3 and "ast_hash" not in val3.lower():
        errors.append(f"{label}: Line 3 is missing fn_ast_hash.")
    if (
        "lock=" not in val3
        and "invariants.lock" not in val3.lower()
        and "locked" not in val3.lower()
        and "unlocked" not in val3.lower()
    ):
        errors.append(f"{label}: Line 3 is missing .formal/invariants.lock status.")

    return errors


def validate_spec_audit_card(card_or_markdown: SpecAuditCard | str) -> list[str]:
    """Validate a SpecAuditCard or SPEC_AUDIT.md string, rejecting missing or placeholder contracts."""
    if isinstance(card_or_markdown, SpecAuditCard):
        return _validate_single_card_obj(card_or_markdown)

    text = str(card_or_markdown or "").strip()
    if not text:
        return ["SPEC_AUDIT markdown is empty."]

    lines = text.splitlines()
    sections: list[tuple[str, list[str]]] = []
    cur_header: str | None = None
    cur_lines: list[str] = []
    for ln in lines:
        hm = _SECTION_HEADER_RE.match(ln.strip())
        if hm:
            if cur_header is not None:
                sections.append((cur_header, cur_lines))
            cur_header = hm.group(1)
            cur_lines = []
        elif cur_header is not None:
            cur_lines.append(ln)
    if cur_header is not None:
        sections.append((cur_header, cur_lines))

    if sections:
        all_errors: list[str] = []
        for header, sec_lines in sections:
            all_errors.extend(_validate_markdown_section("\n".join(sec_lines), label=header))
        return all_errors

    return _validate_markdown_section(text, label="SPEC_AUDIT")


def upsert_spec_audit_md(
    workspace_root: Path | str,
    card: SpecAuditCard,
    filename: str = "SPEC_AUDIT.md",
) -> Path:
    """Idempotently create or update a component's 3-line review card in SPEC_AUDIT.md."""
    errors = validate_spec_audit_card(card)
    if errors:
        raise ValueError(f"Invalid SpecAuditCard cannot be written to {filename}: {'; '.join(errors)}")

    ws_path = Path(workspace_root or ".")
    audit_path = ws_path / filename
    audit_path.parent.mkdir(parents=True, exist_ok=True)

    section_md = render_spec_audit_markdown(card).rstrip()
    target_key = f"{card.module_name}::{card.fn_name}"

    if not audit_path.exists():
        content = (
            "# SPEC_AUDIT\n\n"
            "Standardized 3-line human verification contract cards.\n\n"
            f"{section_md}\n"
        )
        audit_path.write_text(content, encoding="utf-8")
        return audit_path

    existing = audit_path.read_text(encoding="utf-8")
    lines = existing.splitlines()
    preamble: list[str] = []
    sections: list[tuple[str, list[str]]] = []
    cur_key: str | None = None
    cur_body: list[str] = []

    for ln in lines:
        hm = _SECTION_HEADER_RE.match(ln.strip())
        if hm:
            if cur_key is None:
                preamble = list(cur_body)
            else:
                sections.append((cur_key, cur_body))
            cur_key = hm.group(1)
            cur_body = [ln]
        else:
            cur_body.append(ln)

    if cur_key is None:
        preamble = list(cur_body)
    else:
        sections.append((cur_key, cur_body))

    new_section_lines = section_md.splitlines()
    replaced = False
    updated_sections: list[str] = []
    for sec_key, sec_lines in sections:
        if sec_key == target_key:
            updated_sections.append("\n".join(new_section_lines))
            replaced = True
        else:
            updated_sections.append("\n".join(sec_lines).rstrip())

    if not replaced:
        updated_sections.append("\n".join(new_section_lines))

    preamble_text = "\n".join(preamble).rstrip()
    if not preamble_text:
        preamble_text = "# SPEC_AUDIT\n\nStandardized 3-line human verification contract cards."

    final_text = preamble_text + "\n\n" + "\n\n".join(updated_sections) + "\n"
    audit_path.write_text(final_text, encoding="utf-8")
    return audit_path


__all__ = [
    "build_spec_audit_card",
    "render_spec_audit_markdown",
    "upsert_spec_audit_md",
    "validate_spec_audit_card",
]
