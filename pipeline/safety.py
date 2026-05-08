"""
Drug safety intelligence module.
Uses the RxNorm Interactions API for real drug-drug interaction checks,
plus rule-based dosage range validation and duplicate detection.
"""

import logging
import asyncio
from typing import Optional
import aiohttp

logger = logging.getLogger(__name__)

RXNORM_BASE = "https://rxnav.nlm.nih.gov/REST"


async def _get_rxcui(session: aiohttp.ClientSession, drug_name: str) -> Optional[str]:
    """
    Look up the RxCUI (RxNorm Concept Unique Identifier) for a drug name.
    """
    url = f"{RXNORM_BASE}/rxcui.json"
    params = {"name": drug_name, "search": 2}  # search=2 allows approximate match
    try:
        async with session.get(url, params=params, timeout=aiohttp.ClientTimeout(total=8)) as resp:
            if resp.status == 200:
                data = await resp.json()
                group = data.get("idGroup", {})
                rxnorm_ids = group.get("rxnormId")
                if rxnorm_ids and len(rxnorm_ids) > 0:
                    return rxnorm_ids[0]
    except (aiohttp.ClientError, asyncio.TimeoutError) as e:
        logger.warning("RxNorm rxcui lookup failed for '%s': %s", drug_name, e)
    return None


async def _get_interactions(session: aiohttp.ClientSession, rxcuis: list[str]) -> list[dict]:
    """
    Query the RxNorm Interaction API for a list of RxCUIs.
    Returns a list of interaction details.
    """
    if len(rxcuis) < 2:
        return []

    url = f"{RXNORM_BASE}/interaction/list.json"
    params = {"rxcuis": "+".join(rxcuis)}
    try:
        async with session.get(url, params=params, timeout=aiohttp.ClientTimeout(total=12)) as resp:
            if resp.status == 200:
                data = await resp.json()
                interactions = []
                for group in data.get("fullInteractionTypeGroup", []):
                    for itype in group.get("fullInteractionType", []):
                        for pair in itype.get("interactionPair", []):
                            desc = pair.get("description", "Unknown interaction")
                            severity = pair.get("severity", "N/A")
                            concepts = pair.get("interactionConcept", [])
                            names = [
                                c.get("minConceptItem", {}).get("name", "?")
                                for c in concepts
                            ]
                            interactions.append({
                                "description": desc,
                                "severity": severity,
                                "drugs": names,
                            })
                return interactions
    except (aiohttp.ClientError, asyncio.TimeoutError) as e:
        logger.warning("RxNorm interaction check failed: %s", e)
    return []


# ─── Dosage range checks (common drugs) ───

MAX_DAILY_DOSAGES = {
    "paracetamol": 4000,   # mg
    "ibuprofen": 3200,
    "aspirin": 4000,
    "metformin": 2550,
    "amoxicillin": 3000,
    "azithromycin": 500,
    "ciprofloxacin": 1500,
    "atorvastatin": 80,
    "amlodipine": 10,
    "losartan": 100,
    "omeprazole": 40,
    "pantoprazole": 80,
    "cetirizine": 10,
    "montelukast": 10,
    "prednisolone": 60,
    "diclofenac": 150,
    "naproxen": 1250,
    "dolo": 4000,   # Indian brand paracetamol
    "crocin": 4000,
    "combiflam": 3200,
}


def _check_dosage_ranges(medicines: list[dict]) -> list[dict]:
    """
    Flag medicines with potentially dangerous dosage sums.
    """
    alerts = []
    from pipeline.nlp import clean_medicine_name

    for med in medicines:
        name = clean_medicine_name(med.get("name_raw", "")).lower()
        max_dose = MAX_DAILY_DOSAGES.get(name)
        if max_dose is None:
            continue

        # Sum all dosages
        total = 0.0
        for d in med.get("dosages", []):
            if isinstance(d, dict) and d.get("unit", "").lower() == "mg":
                # Multiply by frequency
                schedule = med.get("schedule_1_0_1")
                times = 1
                if schedule:
                    times = schedule.get("morning", 0) + schedule.get("noon", 0) + schedule.get("night", 0)
                    times = max(times, 1)
                total += d.get("value", 0) * times

        if total > max_dose:
            alerts.append({
                "type": "Dosage Warning",
                "severity": "high",
                "detail": f"'{med.get('name_raw', '')}' estimated daily dose ({total:.0f} mg) exceeds max recommended ({max_dose} mg/day).",
            })

    return alerts


async def check_safety(medicines: list[dict], validation_result: Optional[dict] = None) -> list[dict]:
    """
    Full safety check pipeline:
    1. Duplicate detection (from nlp module)
    2. RxNorm drug interaction API
    3. Dosage range validation

    Returns a list of SafetyAlert dicts.
    """
    from pipeline.nlp import detect_duplicates, clean_medicine_name

    alerts = []

    # 1. Duplicate detection
    dup_alerts = detect_duplicates(medicines)
    alerts.extend(dup_alerts)

    # 2. Dosage range checks
    dosage_alerts = _check_dosage_ranges(medicines)
    alerts.extend(dosage_alerts)

    # 3. RxNorm interaction checks
    drug_names_resolved = []
    
    for m in medicines:
        raw_name = m.get("name_raw", "").strip()
        if not raw_name:
            continue
            
        search_name = None
        # Try to get the generic name from the validation step since RxNorm
        # is much better at mapping generics than local/Indian brand names.
        if validation_result and "drugs" in validation_result:
            for vdrug in validation_result["drugs"]:
                if vdrug.get("input") == raw_name and "openfda" in vdrug:
                    search_name = vdrug["openfda"].get("generic_name") or vdrug["openfda"].get("substance_name")
                    break
        
        if not search_name:
            search_name = clean_medicine_name(raw_name)
            
        drug_names_resolved.append((search_name, raw_name))

    if len(drug_names_resolved) >= 2:
        async with aiohttp.ClientSession() as session:
            # Resolve RxCUIs using the best available search names (generics)
            rxcui_tasks = [_get_rxcui(session, name) for name, _ in drug_names_resolved]
            rxcuis_raw = await asyncio.gather(*rxcui_tasks)

            # Build mapping
            rxcui_map = {}
            valid_rxcuis = []
            for (search_name, raw_name), rxcui in zip(drug_names_resolved, rxcuis_raw):
                if rxcui:
                    rxcui_map[rxcui] = raw_name
                    valid_rxcuis.append(rxcui)

            if len(valid_rxcuis) >= 2:
                interactions = await _get_interactions(session, valid_rxcuis)
                for interaction in interactions:
                    sev = interaction.get("severity", "N/A").lower()
                    severity_level = "high" if "high" in sev else "medium"
                    alerts.append({
                        "type": "Drug Interaction",
                        "severity": severity_level,
                        "detail": interaction.get("description", "Unknown interaction"),
                        "pair": interaction.get("drugs", []),
                    })

                if not interactions:
                    logger.info(
                        "No interactions found for %d drugs (RxCUIs: %s)",
                        len(valid_rxcuis),
                        valid_rxcuis
                    )
            else:
                logger.info(
                    "Only %d/%d drugs resolved to RxCUI — skipping interaction check",
                    len(valid_rxcuis), len(drug_names_resolved)
                )

    # If no alerts at all, we can note it
    if not alerts:
        alerts.append({
            "type": "Info",
            "severity": "low",
            "detail": "No safety concerns detected for this prescription.",
        })

    return alerts
