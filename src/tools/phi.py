"""HIPAA / DISHA PHI detection + redaction (Safe-Harbor style identifiers)."""
from __future__ import annotations

import re
import unicodedata

_ZW = dict.fromkeys(map(ord, "​‌‍⁠﻿"), None)

PATTERNS: list[tuple[str, re.Pattern]] = [(n, re.compile(p, 0 if n == "NAME" else re.I)) for n, p in [
    ("SSN", r"\b\d{3}[- ]?\d{2}[- ]?\d{4}\b"),
    ("AADHAAR", r"\b\d{4}[ -]?\d{4}[ -]?\d{4}\b"),
    ("EMAIL", r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b"),
    ("PHONE", r"(?<!\d)(?:\+?\d{1,3}[ -]?)?(?:\(\d{3}\)|\d{3})[ -]?\d{3}[ -]?\d{4}(?!\d)"),
    ("MRN", r"\b(?:MRN|medical record(?: number| no\.?)?|patient id|pt id)\s*[:#]?\s*[A-Z0-9-]{4,}\b"),
    ("DOB", r"\b(?:DOB|date of birth|born(?: on)?)\s*[:\-]?\s*\d{1,4}[/-]\d{1,2}[/-]\d{1,4}\b"),
    ("DATE", r"\b(?:0?[1-9]|1[0-2])/(?:0?[1-9]|[12]\d|3[01])/(?:19|20)\d{2}\b"),
    ("IP", r"\b(?:\d{1,3}\.){3}\d{1,3}\b"),
    ("INSURANCE_ID", r"\b(?:member|policy|insurance|beneficiary) (?:id|number|no\.?)\s*[:#]?\s*[A-Z0-9-]{5,}\b"),
    ("NAME", r"\b(?:[Pp]atient|[Pp]t|Mr|Mrs|Ms|Miss|Dr)\.?\s+(?!with\b|on\b|has\b|is\b|taking\b|who\b)[A-Z][a-z]+(?:\s+[A-Z][a-z]+)?\b"),
    ("ADDRESS", r"\b\d{1,5}\s+[A-Z][a-z]+(?:\s+[A-Z][a-z]+)*\s+(?:street|st|avenue|ave|road|rd|lane|ln|blvd|drive|dr)\b"),
]]


def normalize(text: str) -> str:
    return unicodedata.normalize("NFKC", text).translate(_ZW)


def detect(text: str) -> dict[str, int]:
    t = normalize(text)
    found: dict[str, int] = {}
    for name, pat in PATTERNS:
        n = len(pat.findall(t))
        if n:
            found[name] = n
    return found


def redact(text: str) -> tuple[str, dict[str, int]]:
    t = normalize(text)
    counts: dict[str, int] = {}
    for name, pat in PATTERNS:
        t, n = pat.subn(f"[REDACTED_{name}]", t)
        if n:
            counts[name] = n
    return t, counts
