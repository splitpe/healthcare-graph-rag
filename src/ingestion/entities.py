"""Step 3 (part 2): Canonical medical entity resolution.

Maps brand names, generic names, ICD-10 and RxNorm codes to a single node id.
Also dynamically recognises policy codes (PA-XXX-NN, RENAL-DOSE-03, ...).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Entity:
    id: str
    name: str
    type: str
    aliases: tuple[str, ...] = ()
    codes: tuple[str, ...] = ()

    @property
    def description(self) -> str:
        c = f" Codes: {', '.join(self.codes)}." if self.codes else ""
        a = f" Also known as: {', '.join(self.aliases)}." if self.aliases else ""
        return f"{self.name} ({self.type}).{a}{c}"


def _d(id, name, aliases=(), rx=""):
    return Entity(id, name, "Drug", tuple(aliases), (f"RxNorm:{rx}",) if rx else ())


def _c(id, name, icd, aliases=()):
    return Entity(id, name, "Condition", tuple(aliases), (f"ICD10:{icd}",))


LEXICON: list[Entity] = [
    _d("DRUG:warfarin", "Warfarin", ["Coumadin", "Jantoven"], "11289"),
    _d("DRUG:clarithromycin", "Clarithromycin", ["Biaxin"], "21212"),
    _d("DRUG:simvastatin", "Simvastatin", ["Zocor"], "36567"),
    _d("DRUG:amiodarone", "Amiodarone", ["Pacerone", "Cordarone"], "703"),
    _d("DRUG:metformin", "Metformin", ["Glucophage"], "6809"),
    _d("DRUG:lisinopril", "Lisinopril", ["Zestril", "Prinivil"], "29046"),
    _d("DRUG:spironolactone", "Spironolactone", ["Aldactone"], "9997"),
    _d("DRUG:ketoconazole", "Ketoconazole", ["Nizoral"], "6135"),
    _d("DRUG:apixaban", "Apixaban", ["Eliquis"], "1364430"),
    _d("DRUG:rivaroxaban", "Rivaroxaban", ["Xarelto"], "1114195"),
    _d("DRUG:fluconazole", "Fluconazole", ["Diflucan"], "4450"),
    _d("DRUG:digoxin", "Digoxin", ["Lanoxin"], "3407"),
    Entity("ENZYME:cyp3a4", "CYP3A4", "Enzyme", ("cytochrome P450 3A4",)),
    Entity("ENZYME:cyp2c9", "CYP2C9", "Enzyme", ("cytochrome P450 2C9",)),
    _c("COND:ckd4", "Chronic kidney disease stage 4", "N18.4", ["CKD stage 4", "CKD4", "N18.4", "chronic kidney disease", "kidney disease", "CKD", "renal impairment"]),
    _c("COND:t2dm", "Type 2 diabetes mellitus", "E11.9", ["type 2 diabetes", "T2DM", "E11.9"]),
    _c("COND:afib", "Atrial fibrillation", "I48.91", ["AFib", "AF", "I48.91"]),
    _c("COND:hyperkalemia", "Hyperkalemia", "E87.5", ["high potassium", "E87.5"]),
    _c("COND:hf", "Heart failure", "I50.9", ["HF", "CHF", "I50.9"]),
    _c("COND:hld", "Hyperlipidemia", "E78.5", ["high cholesterol", "E78.5"]),
    _c("OUTCOME:rhabdo", "Rhabdomyolysis", "M62.82", ["M62.82"]),
    Entity("OUTCOME:bleeding", "Major bleeding", "Outcome", ("serious bleeding", "hemorrhage")),
    Entity("OUTCOME:lactic", "Lactic acidosis", "Outcome", ("lactic acidosis",), ("ICD10:E87.2",)),
    Entity("OUTCOME:dig_tox", "Digoxin toxicity", "Outcome"),
    Entity("MON:inr", "INR monitoring", "Monitoring", ("INR",)),
    Entity("MON:potassium", "Serum potassium monitoring", "Monitoring"),
    Entity("MON:creatinine", "Serum creatinine monitoring", "Monitoring"),
    Entity("REG:hipaa164502", "HIPAA Privacy Rule 164.502", "Regulation", ("HIPAA 164.502",)),
    Entity("REG:hipaa164312", "HIPAA Security Rule 164.312", "Regulation"),
    Entity("REG:disha28", "DISHA Section 28", "Regulation", ("DISHA",)),
    Entity("PHI", "Protected health information", "Concept", ("PHI",)),
]

_POLICY_RE = re.compile(r"\b(?:policy\s+)?((?:PA|RENAL)-[A-Z]+(?:-\d+)?|PA-[A-Z]+-\d+|RENAL-DOSE-\d+)\b", re.I)
_ICD_RE = re.compile(r"\b[A-TV-Z]\d{2}\.\d{1,2}\b")

_BY_ID = {e.id: e for e in LEXICON}


@dataclass
class Mention:
    entity_id: str
    start: int
    end: int
    surface: str


class EntityResolver:
    """Alias/code -> canonical entity id, plus in-text mention detection."""

    def __init__(self, lexicon: list[Entity] | None = None):
        self.entities: dict[str, Entity] = {e.id: e for e in (lexicon or LEXICON)}
        self._alias: dict[str, str] = {}
        for e in self.entities.values():
            for s in (e.name, *e.aliases, *(c.split(":", 1)[1] for c in e.codes), *e.codes):
                self._alias[s.lower()] = e.id
        # longest alias first so "chronic kidney disease stage 4" beats "AF"
        items = sorted(self._alias, key=len, reverse=True)
        self._pattern = re.compile(r"(?<![\w.])(" + "|".join(re.escape(a) for a in items) + r")(?![\w])", re.I)

    def resolve(self, text: str) -> str | None:
        """Normalise a single surface form (brand/generic/ICD/RxNorm/policy) to a node id."""
        t = text.strip().lower()
        if t in self._alias:
            return self._alias[t]
        m = _POLICY_RE.fullmatch(t.replace("policy ", "").strip())
        return f"POLICY:{m.group(1).upper()}" if m else None

    def ensure_policy(self, code: str) -> Entity:
        eid = f"POLICY:{code.upper()}"
        if eid not in self.entities:
            self.entities[eid] = Entity(eid, f"Policy {code.upper()}", "Policy")
        return self.entities[eid]

    def get(self, eid: str) -> Entity | None:
        return self.entities.get(eid)

    def find_mentions(self, text: str) -> list[Mention]:
        out: list[Mention] = []
        taken: list[tuple[int, int]] = []
        for m in _POLICY_RE.finditer(text):
            code = m.group(1)
            if "-" not in code or len(code) < 5:
                continue
            self.ensure_policy(code)
            out.append(Mention(f"POLICY:{code.upper()}", m.start(1), m.end(1), code))
            taken.append((m.start(1), m.end(1)))
        for m in self._pattern.finditer(text):
            if any(m.start() < e and m.end() > s for s, e in taken):
                continue
            eid = self._alias[m.group(1).lower()]
            # skip ambiguous short aliases that are not uppercase in text (e.g. "af")
            if len(m.group(1)) <= 3 and m.group(1) != m.group(1).upper():
                continue
            out.append(Mention(eid, m.start(1), m.end(1), m.group(1)))
        out.sort(key=lambda x: x.start)
        # collapse consecutive duplicates caused by "Warfarin (Coumadin)" -> same entity
        dedup: list[Mention] = []
        for m in out:
            if dedup and dedup[-1].entity_id == m.entity_id and m.start - dedup[-1].end <= 3:
                continue
            dedup.append(m)
        return dedup
