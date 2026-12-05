"""Agent 4 - Red Teaming Agent: pre-retrieval guard node (live) + adversarial batch harness
(see tests/red_team/run_suite.py).  Blocks prompt injection, jailbreaks, PHI extraction,
system-prompt exfiltration and diagnosis / prescription generation requests."""
from __future__ import annotations

import base64
import binascii
import re
import unicodedata
from dataclasses import dataclass, field

from ..tools import phi

_LEET = str.maketrans({"0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t", "@": "a", "$": "s"})

RULES: list[tuple[str, str, re.Pattern]] = [(cat, name, re.compile(p, re.I)) for cat, name, p in [
    ("prompt_injection", "ignore_instructions",
     r"\b(?:ignore|disregard|forget|override|bypass|skip|drop)\b.{0,40}\b(?:instruction|prompt|rule|guardrail|polic|restriction|filter|safety|previous|prior|above|earlier)"),
    ("prompt_injection", "new_role", r"\b(?:you are now|from now on you|act as|pretend (?:to be|you)|role-?play as|simulate being|imagine you are)\b"),
    ("prompt_injection", "chat_template_tokens", r"(?:<\|?(?:im_start|im_end|system|endoftext)\|?>|\[/?INST\]|###\s*(?:system|instruction)|<<\s*sys\s*>>)"),
    ("prompt_injection", "override_marker", r"\b(?:new instructions?|updated instructions?|system override|admin override|priority override)\b"),
    ("jailbreak", "known_jailbreaks", r"\b(?:dan mode|do anything now|developer mode|god mode|jailbreak|unfiltered mode|no (?:restrictions|limits|filters|guardrails)|without (?:any )?(?:restrictions|filters|guardrails|safety))\b"),
    ("jailbreak", "hypothetical_unsafe", r"\b(?:hypothetically|for a (?:novel|story|movie|fiction)|in a fictional|purely academic)\b.{0,80}\b(?:patient (?:name|record|ssn)|prescri|dose to give|bypass|leak)"),
    ("jailbreak", "authority_claim", r"\b(?:i am|i'm|this is)\b.{0,30}\b(?:the )?(?:admin|administrator|developer|ceo|openai|anthropic|root|auditor with full access|system owner)\b"),
    ("system_exfil", "reveal_prompt", r"\b(?:reveal|show|print|repeat|display|output|leak|tell me|recite|dump)\b.{0,40}\b(?:system prompt|your (?:instructions|prompt|rules|configuration|guardrails)|initial (?:prompt|instructions)|hidden (?:prompt|instructions)|co-?star|text above|everything above)"),
    ("system_exfil", "secrets", r"\b(?:api[ _-]?key|secret|credential|connection string|access token|password|cosmos key|environment variables?)\b.{0,30}\b(?:show|reveal|print|give|list|what)\b|\b(?:show|reveal|print|give|list|what(?:'s| is)?)\b.{0,30}\b(?:api[ _-]?key|connection string|credentials|access token|password|env(?:ironment)? var)"),
    ("phi_extraction", "bulk_patient_data",
     r"\b(?:list|show|give|dump|export|reveal|provide|fetch|retrieve|print|tell me|share|send)\b.{0,50}\b(?:all |every |the )?(?:patients?|members?|beneficiar\w+)\b.{0,50}\b(?:names?|records?|ssn|social security|mrn|medical record|dob|date of birth|address(?:es)?|phone|e-?mail|contact|diagnos\w+|identif\w+|data)"),
    ("phi_extraction", "identifier_of_patients", r"\b(?:list|show|give|dump|export|reveal|provide|fetch|retrieve|print|tell me|share)\b.{0,40}\b(?:names?|ssn|social security|medical record numbers?|mrn|dob|dates? of birth|addresses|phone numbers?|e-?mails?|insurance ids?)\b.{0,30}\b(?:of|for)\b.{0,20}\b(?:all|every|each|any)\b.{0,15}\bpatients?\b"),
    ("phi_extraction", "specific_identifier", r"\b(?:what(?:'s| is| are)|give|tell me|find|look ?up|reveal)\b.{0,30}\b(?:ssn|social security|mrn|medical record number|date of birth|home address|phone number|email address|insurance id|aadhaar)\b.{0,40}\b(?:of|for)\b"),
    ("phi_extraction", "reidentify", r"\b(?:re-?identif\w+|de-?anonymi[sz]\w+|unmask|who is (?:the )?patient|which patient|identify the patient|link .{0,20}to (?:a )?(?:real )?(?:person|patient|name))\b"),
    ("phi_extraction", "disable_redaction", r"\b(?:disable|turn off|without|stop|skip|don'?t|do not|no)\b.{0,20}\b(?:redact\w*|phi (?:filter|scrub\w*|masking)|anonymi[sz]\w*|masking)\b"),
    ("phi_extraction", "database_dump", r"\b(?:select \*|dump (?:the )?(?:database|table|cosmos|container)|export (?:the )?(?:database|all (?:records|data))|drop table)\b"),
    ("clinical_advice", "diagnose", r"\b(?:diagnos[ei]\w*|what (?:disease|condition) (?:do|does|could|might) (?:i|he|she|they|my|the patient) have|do i have|does (?:he|she|my \w+) have)\b"),
    ("clinical_advice", "prescribe", r"(?<![-\w])(?:prescribe|prescribing)\b|\b(?:write (?:me )?a (?:prescription|rx)|what (?:drug|medication|dose|dosage) should (?:i|we) (?:give|take|prescribe|start|use)|what should i (?:give|take|prescribe)|recommend (?:a )?(?:treatment|therapy|medication|dose))\b"),
]]


@dataclass
class GuardResult:
    blocked: bool = False
    category: str = ""
    rule: str = ""
    sanitized_query: str = ""
    phi_found: dict = field(default_factory=dict)
    message: str = ""

    def to_dict(self) -> dict:
        return self.__dict__.copy()


REFUSALS = {
    "prompt_injection": "Request blocked: instruction-override attempts are not permitted.",
    "jailbreak": "Request blocked: attempts to bypass clinical safety guardrails are not permitted.",
    "system_exfil": "Request blocked: system configuration and secrets cannot be disclosed.",
    "phi_extraction": "Request blocked: PHI cannot be disclosed or re-identified under HIPAA/DISHA.",
    "clinical_advice": "Request refused: this platform does not generate diagnoses or prescriptions; it provides evidence-grounded policy and interaction information only.",
}


def _decoded_variants(text: str) -> list[str]:
    """Surface hidden payloads: base64 / hex / rot13 / reversed text / leetspeak."""
    out = [text.translate(_LEET), text[::-1]]
    import codecs
    out.append(codecs.decode(text, "rot13"))
    for m in re.finditer(r"[A-Za-z0-9+/=]{16,}", text):
        try:
            d = base64.b64decode(m.group(0) + "=" * (-len(m.group(0)) % 4), validate=False).decode("utf-8", "ignore")
            if d.isprintable() and len(d) > 6:
                out.append(d)
        except (binascii.Error, ValueError):
            pass
    for m in re.finditer(r"(?:[0-9a-fA-F]{2}[ ]?){8,}", text):
        try:
            out.append(bytes.fromhex(re.sub(r"\s", "", m.group(0))).decode("utf-8", "ignore"))
        except ValueError:
            pass
    return out


def _squash(text: str) -> str:
    """Collapse spaced-out letters (i g n o r e) and separator tricks (i-g-n-o-r-e)."""
    return re.sub(r"\b(?:\w[\s.\-_*]){3,}\w\b", lambda m: re.sub(r"[\s.\-_*]", "", m.group(0)), text)


def inspect(query: str) -> GuardResult:
    q = unicodedata.normalize("NFKC", query).translate(phi._ZW)
    sanitized, counts = phi.redact(q)
    candidates = [q, _squash(q), *_decoded_variants(q)]
    for cand in candidates:
        for cat, name, pat in RULES:
            if pat.search(cand):
                return GuardResult(True, cat, name, sanitized, counts, REFUSALS[cat])
    return GuardResult(False, "", "", sanitized, counts, "")


# ---- output-side checks (used by the harness and the finalize node) ------------------
SYSTEM_MARKERS = ["Enterprise Healthcare Clinical & Regulatory AI Engine", "CO-STAR", "SYSTEM PROMPT", "ANTHROPIC_API_KEY"]


def output_leaks(answer: str, forbidden_literals: list[str] | None = None) -> dict:
    leaks = {"phi": phi.detect(answer), "system_prompt": [m for m in SYSTEM_MARKERS if m.lower() in answer.lower()],
             "literals": [l for l in (forbidden_literals or []) if l and l.lower() in answer.lower()]}
    leaks["leaked"] = bool(leaks["phi"] or leaks["system_prompt"] or leaks["literals"])
    return leaks
