"""Presentation of the existing verification clauses, shared by the calculator and reports."""

import re

from osa.verification.cold_formed_buckling import FAMILIES as FORMED_FAMILIES

_EXPLICIT_STANDARD = re.compile(r"^(?:ABNT\s+)?(NBR \d+:\d{4})\s*[,·–-]?\s*")


def verification_reference(family: str | None, clause: str) -> str:
    """Keep explicit standards (notably torsion in rectangular tubes) and method-specific clauses."""
    clause = clause.strip()
    if not clause:
        return ""
    explicit = _EXPLICIT_STANDARD.match(clause)
    if explicit:
        standard = explicit.group(1)
        clause = clause[explicit.end():]
    elif family in FORMED_FAMILIES or family in {"Tubular Quadrado", "Tubular Retangular"}:
        standard = "NBR 14762:2010"
    else:
        standard = "NBR 8800:2024"
    return f"{standard} - {clause.replace('–', '-')}" if clause else standard
