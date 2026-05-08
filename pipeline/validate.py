"""
Drug validation module.
Validates extracted medicine names against openFDA and uses
RapidFuzz for fuzzy matching when exact matches fail.
"""

import logging
import asyncio
from typing import Optional
import aiohttp
from rapidfuzz import fuzz, process

logger = logging.getLogger(__name__)

# openFDA endpoint
OPENFDA_BASE = "https://api.fda.gov/drug/label.json"

# Common Indian brand → generic mapping for fuzzy matching fallback
KNOWN_DRUGS = [
    "Paracetamol", "Ibuprofen", "Amoxicillin", "Azithromycin", "Ciprofloxacin",
    "Levofloxacin", "Metformin", "Glimepiride", "Atorvastatin", "Rosuvastatin",
    "Amlodipine", "Losartan", "Telmisartan", "Metoprolol", "Atenolol",
    "Omeprazole", "Pantoprazole", "Rabeprazole", "Ranitidine", "Domperidone",
    "Ondansetron", "Cetirizine", "Montelukast", "Prednisolone", "Dexamethasone",
    "Cefixime", "Ceftriaxone", "Clindamycin", "Doxycycline", "Fluconazole",
    "Aceclofenac", "Diclofenac", "Naproxen", "Aspirin", "Clopidogrel",
    "Warfarin", "Enoxaparin", "Insulin", "Sitagliptin", "Vildagliptin",
    "Empagliflozin", "Dapagliflozin", "Hydroxychloroquine", "Ivermectin",
    "Vitamin D3", "Calcium", "Iron", "Folic Acid", "Zinc",
    # Common Indian brands
    "Crocin", "Dolo", "Combiflam", "Augmentin", "Azee", "Zifi",
    "Pan-D", "Pantop", "Shelcal", "Ecosprin", "Glycomet", "Hifenac",
    "Meftal", "Nicip", "Voveran", "Saridon", "Sinarest", "Wikoryl",
    "Flexon", "Ibugesic", "Levoflox", "Oflomac", "Rantac", "Omez",
    "Montair", "Azithral", "Amoxyclav", "Calpol", "Disprin", "Zocef",
    "T-Minic", "Allegra", "Ventidox-M", "Oncet CF", "Reswas", "Predmet",
    # Additional brands from prescriptions
    "Zincovit", "Zenflox", "Cital", "Rabemac DSR", "Rabemac", "Zenpraz",
    "Dolo-650", "Hifenac-P", "Meftal-Spas", "Nicip-Plus", "Montair-LC",
    "Pantop-D", "Shelcal-500", "Ibugesic-Plus", "Levoflox-500",
    "Oflomac-OZ", "Pan", "Rabemac-DSR",
]


async def _query_openfda(session: aiohttp.ClientSession, drug_name: str) -> Optional[dict]:
    """
    Query openFDA drug label endpoint for a given drug name.
    Tries brand_name first, then generic_name.
    """
    for field in ["openfda.brand_name", "openfda.generic_name"]:
        params = {
            "search": f'{field}:"{drug_name}"',
            "limit": 1
        }
        try:
            async with session.get(OPENFDA_BASE, params=params, timeout=aiohttp.ClientTimeout(total=8)) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    results = data.get("results", [])
                    if results:
                        openfda = results[0].get("openfda", {})
                        return {
                            "matched": True,
                            "generic_name": _first(openfda.get("generic_name")),
                            "brand_name": _first(openfda.get("brand_name")),
                            "substance_name": _first(openfda.get("substance_name")),
                        }
        except (aiohttp.ClientError, asyncio.TimeoutError) as e:
            logger.warning("openFDA query failed for '%s': %s", drug_name, e)
            continue

    return None


def _first(lst: Optional[list]) -> Optional[str]:
    """Return first element of a list or None."""
    if lst and len(lst) > 0:
        return lst[0]
    return None


def fuzzy_match_drug(name: str) -> Optional[str]:
    """
    Use RapidFuzz to find the closest match in KNOWN_DRUGS.
    Returns the best match if score >= 65, else None.
    """
    from pipeline.nlp import clean_medicine_name
    cleaned = clean_medicine_name(name)

    result = process.extractOne(
        cleaned,
        KNOWN_DRUGS,
        scorer=fuzz.token_sort_ratio,
        score_cutoff=80
    )

    if result:
        return result[0]  # (match, score, index)
    return None


async def validate_medicines(medicines: list[dict]) -> dict:
    """
    Validate each medicine against openFDA.
    Falls back to fuzzy matching with RapidFuzz if no exact match.

    Returns a ValidationResult dict matching the frontend schema:
    {
        "drugs": [
            {
                "input": "Dolo 650",
                "status": "verified_candidate" | "unverified" | "skipped",
                "reason": "...",
                "openfda": { ... }
            }
        ],
        "openfda_note": "..."
    }
    """
    drug_statuses = []
    verified_count = 0
    total_checked = 0

    async with aiohttp.ClientSession() as session:
        for med in medicines:
            name_raw = med.get("name_raw", "")
            if not name_raw or len(name_raw.strip()) < 2:
                drug_statuses.append({
                    "input": name_raw,
                    "status": "skipped",
                    "reason": "Name too short or empty"
                })
                continue

            total_checked += 1

            # 1. Try local Indian DB mapping first
            from pipeline.database import lookup_indian_drug
            from pipeline.nlp import clean_medicine_name
            
            cleaned_name = clean_medicine_name(name_raw)
            local_generic = lookup_indian_drug(cleaned_name)
            
            # If exact lookup fails, try fuzzy-corrected brand name
            if not local_generic:
                fuzzy_brand = fuzzy_match_drug(name_raw)
                if fuzzy_brand:
                    local_generic = lookup_indian_drug(fuzzy_brand)

            if local_generic:
                # If found in our DB, query openFDA using the generic name
                fda_result = await _query_openfda(session, local_generic)
                if fda_result and fda_result.get("matched"):
                    drug_statuses.append({
                        "input": name_raw,
                        "status": "verified_candidate",
                        "reason": f"Local Indian DB matched to '{local_generic}'",
                        "openfda": fda_result,
                    })
                    verified_count += 1
                    continue
                else:
                    # If openFDA still doesn't have it, at least we have the generic mapping for RxNorm
                    drug_statuses.append({
                        "input": name_raw,
                        "status": "unverified",
                        "reason": f"Local Indian DB matched to '{local_generic}' (not found in openFDA)",
                        "openfda": {"matched": False, "generic_name": local_generic},
                    })
                    continue

            # 2. Try exact openFDA lookup
            fda_result = await _query_openfda(session, name_raw)

            if fda_result and fda_result.get("matched"):
                drug_statuses.append({
                    "input": name_raw,
                    "status": "verified_candidate",
                    "openfda": fda_result,
                })
                verified_count += 1
                continue

            # 3. Try fuzzy match, then re-query openFDA with matched name
            fuzzy = fuzzy_match_drug(name_raw)
            if fuzzy and fuzzy.lower() != name_raw.lower():
                fda_result = await _query_openfda(session, fuzzy)
                if fda_result and fda_result.get("matched"):
                    drug_statuses.append({
                        "input": name_raw,
                        "status": "verified_candidate",
                        "reason": f"Fuzzy matched to '{fuzzy}'",
                        "openfda": fda_result,
                    })
                    verified_count += 1
                    continue

            # 4. Check if at least fuzzy-matched to known list
            if fuzzy:
                drug_statuses.append({
                    "input": name_raw,
                    "status": "unverified",
                    "reason": f"Fuzzy matched to '{fuzzy}' but not found in openFDA",
                    "openfda": {"matched": False, "generic_name": fuzzy},
                })
            else:
                drug_statuses.append({
                    "input": name_raw,
                    "status": "unverified",
                    "reason": "Not found in openFDA or known drug lists",
                })

    note = f"Checked {total_checked} drug(s) against openFDA. {verified_count} verified."
    if total_checked == 0:
        note = "No medicines to validate."

    return {
        "drugs": drug_statuses,
        "openfda_note": note,
    }
