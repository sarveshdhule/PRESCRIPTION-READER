"""
Agentic Inventory Checker Module.
Matches prescribed medicines against a local MongoDB inventory collection.
If out of stock or strengths mismatch, it retrieves alternative generic matches
and invokes a local dosage-computation model to calculate compensations.
"""

import os
import json
import logging
from typing import Optional
from pipeline.database import get_db
from pipeline._model_config import DOSAGE_COMPUTATION_PROMPT, THERAPEUTIC_ALTERNATIVES_PROMPT
from groq import Groq
from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)


def _get_inventory_for_generic(username: str, generic_name: str) -> list[dict]:
    """Fetch all available inventory combinations for a given generic chemical."""
    db = get_db()
    if db is None or not generic_name:
        return []
    
    # Use case-insensitive regex to handle variations like "AZITHROMYCIN" vs "Azithromycin"
    import re
    query = {"username": username, "generic": {"$regex": f"^{re.escape(generic_name)}$", "$options": "i"}, "stock_count": {"$gt": 0}}
    docs = db.inventory.find(query)
    return [
        {
            "brand": d["brand"],
            "strength_mg": d["strength_mg"],
            "form": d.get("form", "Tablet"),
            "stock_count": d["stock_count"],
            "location": d.get("location", "Unknown Rack")
        } for d in docs
    ]


def _run_dosage_computation_model(prescription: dict, inventory_options: list[dict]) -> dict:
    """
    Pass the prescription and valid inventory options to the local dosage
    computation model. The model functions as a Pharmacist determining which
    alternative is best and calculating the exact instructional offset
    based on mg strengths.
    """
    token = os.getenv("LOCAL_INFERENCE_TOKEN")
    if not token:
        return {"status": "error", "message": "No inference token available for dosage computation."}

    client = Groq(api_key=token)

    prompt = DOSAGE_COMPUTATION_PROMPT.format(
        name_raw=prescription.get("name_raw"),
        generic_name=prescription.get("generic_name"),
        dosage_info=prescription.get("dosage_info"),
        frequency=prescription.get("frequency"),
        inventory_json=json.dumps(inventory_options, indent=2)
    )

    try:
        response = client.chat.completions.create(
            model="llama-3.1-8b-instant",
            messages=[{"role": "user", "content": prompt}],
            temperature=0.0
        )
        data = response.choices[0].message.content.strip()
        if "```" in data:
            import re
            data = re.sub(r'```(?:json)?\s*', '', data)
            data = re.sub(r'\s*```', '', data)

        return json.loads(data)
    except Exception as e:
        logger.error(f"Dosage computation failed: {e}. Raw response: {data if 'data' in locals() else 'None'}")
        return {"status": "error", "message": "Dosage computation model failed."}


def _get_all_inventory_generics(username: str) -> list[str]:
    """Return all distinct generic names currently in stock."""
    db = get_db()
    if db is None:
        return []
    return db.inventory.distinct("generic", {"username": username, "stock_count": {"$gt": 0}})


def _find_therapeutic_alternatives(username: str, brand_name: str, generic_name: str) -> list[dict]:
    """
    Use the local therapeutic-alternatives model to identify
    similar alternatives from what's actually available in our pharmacy inventory.
    """
    token = os.getenv("LOCAL_INFERENCE_TOKEN")
    if not token:
        return []

    # Get all generics we actually have in stock
    available_generics = _get_all_inventory_generics(username)
    if not available_generics:
        return []

    client = Groq(api_key=token)

    prompt = THERAPEUTIC_ALTERNATIVES_PROMPT.format(
        brand_name=brand_name,
        generic_name=generic_name,
        available_generics_json=json.dumps(available_generics, indent=2)
    )

    try:
        response = client.chat.completions.create(
            model="llama-3.1-8b-instant",
            messages=[{"role": "user", "content": prompt}],
            temperature=0.0
        )
        data = response.choices[0].message.content.strip()
        if "```" in data:
            import re
            data = re.sub(r'```(?:json)?\s*', '', data)
            data = re.sub(r'\s*```', '', data)

        parsed = json.loads(data)
        alt_generics = parsed.get("alternatives", [])
        
        # Now fetch actual inventory items for each suggested alternative
        enriched = []
        for alt in alt_generics:
            alt_generic = alt.get("generic_name", "")
            inv_items = _get_inventory_for_generic(username, alt_generic)
            if inv_items:
                enriched.append({
                    "generic_name": alt_generic,
                    "reason": alt.get("reason", ""),
                    "available_brands": inv_items
                })
        
        return enriched
    except Exception as e:
        logger.error(f"Alternative finder failed: {e}")
        return []


def check_inventory(username: str, medicines: list[dict], validation_result: Optional[dict] = None) -> list[dict]:
    """
    Applies inventory matching constraints.
    Returns a list of inventory statuses corresponding to the medicines list.
    """
    results = []

    for med in medicines:
        raw_name = med.get("name_raw", "").strip()
        if not raw_name:
            continue

        # Try to resolve generic name from validation
        generic = None
        if validation_result and "drugs" in validation_result:
            for vdrug in validation_result["drugs"]:
                if vdrug.get("input") == raw_name and "openfda" in vdrug:
                    generic = vdrug["openfda"].get("generic_name") or vdrug["openfda"].get("substance_name")
                    break

        if not generic:
            # Fallback: try local Indian DB with fuzzy matching
            from pipeline.database import lookup_indian_drug
            from pipeline.validate import fuzzy_match_drug
            
            local_generic = lookup_indian_drug(raw_name)
            if not local_generic:
                fuzzy_name = fuzzy_match_drug(raw_name)
                if fuzzy_name:
                    local_generic = lookup_indian_drug(fuzzy_name)
            
            if local_generic:
                generic = local_generic
                logger.info(f"Resolved generic via local DB fallback: {raw_name} -> {generic}")
            else:
                results.append({
                    "input": raw_name,
                    "status": "no_inventory_data",
                    "message": "Missing generic formula, cannot safely query alternative inventory."
                })
                continue

        # Plural generics might be returned as lists or string
        if isinstance(generic, list) and generic:
            generic = generic[0]

        logger.info(f"Checking Pharmacy Inventory for Generic: {generic}")
        inventory_options = _get_inventory_for_generic(username, generic)

        if not inventory_options:
            # Try to find therapeutic alternatives via local model
            logger.info(f"No exact generic match for '{generic}'. Searching for therapeutic alternatives...")
            alternatives = _find_therapeutic_alternatives(username, raw_name, generic)
            
            if alternatives:
                results.append({
                    "input": raw_name,
                    "generic": generic,
                    "status": "alternative_suggested",
                    "message": f"'{raw_name}' ({generic}) is out of stock.",
                    "alternatives": alternatives
                })
            else:
                results.append({
                    "input": raw_name,
                    "generic": generic,
                    "status": "out_of_stock",
                    "message": "Completely out of stock. No therapeutic alternatives found in inventory."
                })
            continue

        # Compile prescription dict for the dosage model
        try:
            val = med.get("dosages", [{}])[0].get("value", "N/A")
            unit = med.get("dosages", [{}])[0].get("unit", "")
            dosage_str = f"{val}{unit}"
        except (IndexError, KeyError, TypeError):
            dosage_str = "Unknown"

        freq = " ".join(med.get("frequency_text", []))

        rx_details = {
            "name_raw": raw_name,
            "generic_name": generic,
            "dosage_info": dosage_str,
            "frequency": freq
        }

        # Invoke dosage computation model
        model_result = _run_dosage_computation_model(rx_details, inventory_options)

        final_drug_res = {
            "input": raw_name,
            "generic": generic,
            "status": model_result.get("status", "error"),
            "inventory_match": model_result.get("selected_brand"),
            "dispensing_instruction": model_result.get("instruction"),
            "location": model_result.get("location"),
            "dispense_quantity": model_result.get("dispense_quantity", 0)
        }

        results.append(final_drug_res)

    return results
