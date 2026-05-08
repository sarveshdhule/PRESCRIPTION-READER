"""
NLP post-processing layer.
Uses spaCy (en_core_web_sm) + custom EntityRuler patterns + regex
to verify / enrich medicines extracted by the LLM.

Acts as a SECONDARY NER layer — the primary extraction is done by
the Groq Vision LLM; this module validates and normalizes the output.
"""

import re
import logging
from typing import Optional

logger = logging.getLogger(__name__)

# ─── Lazy-load spaCy to avoid import-time delay ───

_nlp = None


def _get_nlp():
    """Lazy load spaCy model with pharmaceutical entity ruler."""
    global _nlp
    if _nlp is not None:
        return _nlp

    try:
        import spacy
        _nlp = spacy.load("en_core_web_sm")

        # Add custom pharmaceutical entity patterns
        ruler = _nlp.add_pipe("entity_ruler", before="ner")
        patterns = _build_pharma_patterns()
        ruler.add_patterns(patterns)

        logger.info("spaCy NLP pipeline loaded with %d pharma patterns", len(patterns))
    except Exception as e:
        logger.warning("spaCy model not available: %s — falling back to regex only", e)
        _nlp = None

    return _nlp


def _build_pharma_patterns() -> list[dict]:
    """
    Build EntityRuler patterns for common Indian pharmaceutical brands
    and dosage forms.
    """
    # Common Indian brand medicines
    brands = [
        "Crocin", "Dolo", "Augmentin", "Pan-D", "Pantop", "Shelcal",
        "Azithral", "Azee", "Amoxyclav", "Calpol", "Combiflam",
        "Disprin", "Ecosprin", "Flexon", "Glycomet", "Hifenac",
        "Ibugesic", "Levoflox", "Meftal", "Metformin", "Montair",
        "Nicip", "Omez", "Oflomac", "Paracetamol", "Pan", "Rantac",
        "Sinarest", "Saridon", "T-Minic", "Voveran", "Wikoryl",
        "Zifi", "Zocef", "Cetirizine", "Montelukast", "Atorvastatin",
        "Amlodipine", "Losartan", "Telmisartan", "Metoprolol",
        "Ranitidine", "Omeprazole", "Pantoprazole", "Rabeprazole",
        "Ciprofloxacin", "Levofloxacin", "Amoxicillin", "Cefixime",
        "Prednisolone", "Dexamethasone", "Insulin", "Glimepiride",
        "Zincovit", "Zenflox", "Cital", "Rabemac", "Ventidox-M",
        "Oncet", "Reswas", "Predmet", "Allegra",
    ]

    # Dosage forms
    forms = [
        "Tablet", "Tab", "Capsule", "Cap", "Syrup", "Suspension",
        "Injection", "Inj", "Cream", "Ointment", "Drops", "Inhaler",
        "Gel", "Lotion", "Patch", "Powder", "Solution", "Spray",
    ]

    patterns = []

    for brand in brands:
        patterns.append({
            "label": "MEDICINE",
            "pattern": [{"LOWER": brand.lower()}]
        })
        # Also match with dosage suffix, e.g. "Dolo 650"
        patterns.append({
            "label": "MEDICINE",
            "pattern": [{"LOWER": brand.lower()}, {"LIKE_NUM": True}]
        })

    for form in forms:
        patterns.append({
            "label": "DOSAGE_FORM",
            "pattern": [{"LOWER": form.lower()}]
        })

    return patterns


# ─── Regex-based parsers ───

DOSAGE_RE = re.compile(
    r'(\d+(?:\.\d+)?)\s*(mg|g|ml|mcg|iu|units?|%)',
    re.IGNORECASE
)

FREQUENCY_MAP = {
    "od": "once daily",
    "bd": "twice daily",
    "tds": "thrice daily",
    "tid": "thrice daily",
    "qid": "four times daily",
    "sos": "as needed",
    "hs": "at bedtime",
    "prn": "as needed",
    "stat": "immediately",
    "ac": "before food",
    "pc": "after food",
}

SCHEDULE_RE = re.compile(r'(\d)\s*[-–]\s*(\d)\s*[-–]\s*(\d)')


def parse_dosage(text: str) -> list[dict]:
    """
    Extract dosage values from a string.
    '500mg' → [{"value": 500, "unit": "mg"}]
    '250 mg / 5 ml' → [{"value": 250, "unit": "mg"}, {"value": 5, "unit": "ml"}]
    """
    matches = DOSAGE_RE.findall(text)
    results = []
    for val, unit in matches:
        results.append({"value": float(val), "unit": unit.lower()})
    return results


def parse_frequency(text: str) -> list[str]:
    """
    Normalize frequency abbreviations.
    'BD' → ['twice daily']
    '1-0-1' → ['1-0-1'] (kept as-is, schedule parsed separately)
    """
    results = []
    upper = text.upper().strip()

    for abbr, full in FREQUENCY_MAP.items():
        if abbr.upper() in upper:
            results.append(full)

    # Keep the original if it looks like a schedule
    if SCHEDULE_RE.search(text):
        results.append(text.strip())

    if not results:
        results.append(text.strip())

    return results


def parse_schedule(text: str) -> Optional[dict]:
    """
    Parse '1-0-1' style schedules.
    Returns: {"morning": 1, "noon": 0, "night": 1} or None
    """
    m = SCHEDULE_RE.search(text)
    if m:
        return {
            "morning": int(m.group(1)),
            "noon": int(m.group(2)),
            "night": int(m.group(3)),
        }
    return None


def clean_medicine_name(name: str) -> str:
    """
    Clean up a medicine name extracted by the LLM.
    Removes trailing numbers, parenthetical notes, extra whitespace.
    """
    # Remove trailing dosage
    cleaned = re.sub(r'\s*\d+\s*(mg|g|ml|mcg).*$', '', name, flags=re.IGNORECASE)
    # Remove parenthetical uncertain notes
    cleaned = re.sub(r'\s*\(uncertain\)\s*', '', cleaned, flags=re.IGNORECASE)
    # Trim
    cleaned = cleaned.strip().strip('.,;:-')
    return cleaned if cleaned else name.strip()


def detect_duplicates(medicines: list[dict]) -> list[dict]:
    """
    Detect duplicate medicines (same name appearing more than once).
    Returns a list of SafetyAlert dicts.
    """
    seen = {}
    alerts = []

    for med in medicines:
        name = clean_medicine_name(med.get("name_raw", "")).lower()
        if name in seen:
            alerts.append({
                "type": "Duplicate",
                "severity": "medium",
                "detail": f"'{med.get('name_raw', '')}' appears more than once in the prescription.",
                "pair": [seen[name], med.get("name_raw", "")]
            })
        else:
            seen[name] = med.get("name_raw", "")

    return alerts


def enrich_medicines_with_nlp(medicines: list[dict], raw_text: str) -> list[dict]:
    """
    Use spaCy NER as a secondary verification layer.
    Cross-references LLM-extracted medicines against spaCy entity detection
    on the raw text. Adds 'nlp_verified' flag to each medicine.
    """
    nlp = _get_nlp()

    if nlp is None:
        # Fallback: just normalize using regex
        for med in medicines:
            _enrich_single_medicine(med)
        return medicines

    if isinstance(raw_text, list):
        raw_text = "\n".join([str(x) for x in raw_text])
    elif not isinstance(raw_text, str):
        raw_text = str(raw_text or "")

    # Run spaCy on raw text
    doc = nlp(raw_text)
    spacy_entities = set()
    for ent in doc.ents:
        if ent.label_ in ("MEDICINE", "ORG", "PRODUCT"):
            spacy_entities.add(ent.text.lower())

    for med in medicines:
        _enrich_single_medicine(med)

        # Check if spaCy also found this entity
        name_lower = clean_medicine_name(med.get("name_raw", "")).lower()
        med["nlp_verified"] = any(
            name_lower in entity or entity in name_lower
            for entity in spacy_entities
        )

    return medicines


def _enrich_single_medicine(med: dict):
    """Normalize dosage and frequency fields for a single medicine using regex."""
    # Ensure dosages are properly structured
    if not med.get("dosages") or not isinstance(med["dosages"], list):
        # Try to parse from the line text
        line = med.get("line", "") or med.get("name_raw", "")
        parsed = parse_dosage(line)
        if parsed:
            med["dosages"] = parsed
        elif not med.get("dosages"):
            med["dosages"] = []

    # Ensure frequency text is normalized
    freq = med.get("frequency_text", [])
    if isinstance(freq, list) and freq:
        normalized = []
        for f in freq:
            normalized.extend(parse_frequency(f))
        med["frequency_text"] = list(dict.fromkeys(normalized))  # dedupe preserving order

    # Parse schedule if not present
    if not med.get("schedule_1_0_1"):
        for f in med.get("frequency_text", []):
            sched = parse_schedule(f)
            if sched:
                med["schedule_1_0_1"] = sched
                break

    # Ensure defaults
    med.setdefault("ingredients", [])
    med.setdefault("instructions", [])
    med.setdefault("confidence", "medium")
