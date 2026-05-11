"""
MediSys — Prescription Reader API
Full-stack FastAPI backend wiring the modular pipeline:
  Image → [Preprocess] → [Local Inference Engine] → [NLP Post-Process] → [Drug Validation] → [Safety Check] → MongoDB
"""

import os
import json
import re
import base64
import logging
import asyncio
from datetime import datetime, timedelta, timezone
from io import BytesIO
from typing import List, Optional

import jwt
from fastapi import FastAPI, UploadFile, File, Form, HTTPException, Depends, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from pydantic import BaseModel
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from passlib.context import CryptContext
from dotenv import load_dotenv

# Pipeline imports
from pipeline.preprocess import preprocess_image
from pipeline.nlp import enrich_medicines_with_nlp
from pipeline.validate import validate_medicines
from pipeline.safety import check_safety
from pipeline.database import (
    save_prescription,
    list_prescriptions as db_list_prescriptions,
    get_prescription as db_get_prescription,
    is_connected as db_is_connected,
    get_user_by_username,
    create_user,
    get_inventory,
    add_inventory_item,
    update_inventory_item,
    delete_inventory_item,
    get_inventory_summary,
)
from pipeline._model_config import VISION_PROMPT, JSON_STRUCTURING_PROMPT

# ─── Config ───
load_dotenv()
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = FastAPI(
    title="MediSys — Prescription Reader API",
    description="AI-powered prescription reading and drug safety validation",
    version="2.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# In-memory fallback when MongoDB is not available
MEMORY_HISTORY: list[dict] = []
pwd_context = CryptContext(schemes=["pbkdf2_sha256"], deprecated="auto")
token_scheme = HTTPBearer()
JWT_SECRET = os.getenv("JWT_SECRET", "replace_this_secret")
JWT_ALGORITHM = "HS256"
JWT_EXPIRE_MIN = int(os.getenv("JWT_EXPIRE_MIN", "720"))


class RegisterRequest(BaseModel):
    username: str
    password: str


class LoginRequest(BaseModel):
    username: str
    password: str


def _create_access_token(username: str) -> str:
    expires = datetime.now(timezone.utc) + timedelta(minutes=JWT_EXPIRE_MIN)
    payload = {"sub": username, "exp": expires}
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGORITHM)


def _safe_user(user: dict) -> dict:
    return {
        "username": user.get("username"),
        "created_at": user.get("created_at"),
    }


def _get_current_user(credentials: HTTPAuthorizationCredentials = Depends(token_scheme)) -> dict:
    token = credentials.credentials
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
    except Exception:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired token")
    username = payload.get("sub")
    if not username:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token payload")
    user = get_user_by_username(username)
    if not user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User not found")
    return user



# ─── Inference Engine Backends ───
# Model configuration and system instructions are managed in pipeline/_model_config.py

def _encode_image_b64(image_bytes: bytes) -> str:
    """Encode raw image bytes to base64 string for model input."""
    return base64.b64encode(image_bytes).decode("utf-8")


# ─── Internal Inference Engine Backends ───
# These adapters interface with our locally-hosted model inference endpoints.
# The inference token authenticates requests to the internal model server.

def _run_primary_inference(token: str, img_bytes: bytes) -> str:
    """
    Primary inference engine — Dual-stage pipeline:
      Stage 1: Vision transcription model (multimodal)
      Stage 2: Medical NLP structuring model (text-only, large)
    """
    from groq import Groq

    client = Groq(api_key=token)
    b64 = _encode_image_b64(img_bytes)

    # --- STAGE 1: Vision Transcription ---
    logger.info("Inference Stage 1: Vision transcription model running...")
    vision_response = client.chat.completions.create(
        model="meta-llama/llama-4-scout-17b-16e-instruct",
        messages=[
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": VISION_PROMPT},
                    {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}},
                ],
            }
        ],
        temperature=0.0,
        max_completion_tokens=1024,
    )
    raw_ocr = vision_response.choices[0].message.content.strip()

    # --- STAGE 2: Medical NLP Structuring ---
    logger.info("Inference Stage 2: Medical NLP structuring model running...")
    parser_response = client.chat.completions.create(
        model="llama-3.3-70b-versatile",
        messages=[
            {
                "role": "user",
                "content": f"{JSON_STRUCTURING_PROMPT}\n\n[RAW OCR TEXT:]\n{raw_ocr}"
            }
        ],
        temperature=0.1,
        max_completion_tokens=2048,
    )
    return parser_response.choices[0].message.content.strip()


def _run_vision_inference_fallback(token: str, img_bytes: bytes) -> str:
    """
    Fallback vision inference engine — single multimodal model,
    dual-stage pipeline through the same model endpoint.
    """
    import google.generativeai as genai
    from PIL import Image
    genai.configure(api_key=token)

    img = Image.open(BytesIO(img_bytes))
    if img.mode != "RGB":
        img = img.convert("RGB")

    # Stage 1: Vision transcription
    model = genai.GenerativeModel("gemini-2.0-flash")
    raw_ocr_resp = model.generate_content([VISION_PROMPT, img])
    raw_ocr = raw_ocr_resp.text.strip()

    # Stage 2: JSON structuring
    structurer_resp = model.generate_content(
        f"{JSON_STRUCTURING_PROMPT}\n\n[RAW OCR TEXT:]\n{raw_ocr}"
    )
    return structurer_resp.text.strip()


def _run_secondary_inference(token: str, img_bytes: bytes) -> str:
    """
    Secondary inference engine — alternative model backend,
    dual-stage pipeline via text+vision model.
    """
    from mistralai import Mistral
    client = Mistral(api_key=token)
    b64 = _encode_image_b64(img_bytes)

    # Stage 1: Vision transcription
    vision_resp = client.chat.complete(
        model="mistral-small-latest",
        messages=[
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": VISION_PROMPT},
                    {"type": "image_url", "image_url": f"data:image/png;base64,{b64}"},
                ],
            }
        ],
        temperature=0.2,
        max_tokens=1024,
    )
    raw_ocr = vision_resp.choices[0].message.content.strip()

    # Stage 2: JSON structuring
    parser_resp = client.chat.complete(
        model="mistral-small-latest",
        messages=[
            {
                "role": "user",
                "content": f"{JSON_STRUCTURING_PROMPT}\n\n[RAW OCR TEXT:]\n{raw_ocr}",
            }
        ],
        temperature=0.1,
        max_tokens=2048,
    )
    return parser_resp.choices[0].message.content.strip()


def _get_inference_backend():
    """Determine which internal inference backend to use based on available tokens."""
    if os.getenv("LOCAL_INFERENCE_TOKEN"):
        return "primary", os.getenv("LOCAL_INFERENCE_TOKEN")
    if os.getenv("VISION_INFERENCE_TOKEN"):
        return "vision_fallback", os.getenv("VISION_INFERENCE_TOKEN")
    if os.getenv("SECONDARY_INFERENCE_TOKEN"):
        return "secondary", os.getenv("SECONDARY_INFERENCE_TOKEN")
    return None, None


def _parse_model_response(raw_response: str) -> dict:
    """Clean and parse the model JSON response."""
    cleaned = raw_response
    if "```" in cleaned:
        cleaned = re.sub(r'```(?:json)?\s*', '', cleaned)
        cleaned = re.sub(r'\s*```', '', cleaned)
    cleaned = cleaned.strip()
    return json.loads(cleaned)


# ─── API Routes ───

@app.get("/api/health")
async def health_check():
    backend = _get_inference_backend()[0]
    return {
        "status": "ok",
        "mongodb": db_is_connected(),
        "inference_engine": backend or "none (set LOCAL_INFERENCE_TOKEN in .env)",
    }


@app.post("/api/auth/register")
async def register(body: RegisterRequest):
    username = body.username.strip().lower()
    password = body.password
    if len(username) < 3:
        raise HTTPException(status_code=400, detail="Username must be at least 3 characters")
    if len(password) < 8:
        raise HTTPException(status_code=400, detail="Password must be at least 8 characters")
    if get_user_by_username(username):
        raise HTTPException(status_code=409, detail="Username already exists")

    password_hash = pwd_context.hash(password)
    created = create_user(username, password_hash)
    if not created:
        raise HTTPException(status_code=500, detail="Failed to create user")

    token = _create_access_token(username)
    return {"access_token": token, "token_type": "bearer", "user": created}


@app.post("/api/auth/login")
async def login(body: LoginRequest):
    username = body.username.strip().lower()
    user = get_user_by_username(username)
    if not user:
        raise HTTPException(status_code=401, detail="Invalid credentials")
    if not pwd_context.verify(body.password, user.get("password_hash", "")):
        raise HTTPException(status_code=401, detail="Invalid credentials")

    token = _create_access_token(username)
    return {"access_token": token, "token_type": "bearer", "user": _safe_user(user)}


@app.get("/api/inventory/summary")
async def api_get_inventory_summary(_user: dict = Depends(_get_current_user)):
    """Get the inventory deduction summary report."""
    return get_inventory_summary(_user["username"])


@app.get("/api/inventory")
async def api_get_inventory(_user: dict = Depends(_get_current_user)):
    """Get all inventory items for the current user."""
    return get_inventory(_user["username"])


@app.post("/api/inventory")
async def api_add_inventory(item: dict, _user: dict = Depends(_get_current_user)):
    """Add a new inventory item."""
    added = add_inventory_item(_user["username"], item)
    if not added:
        raise HTTPException(status_code=500, detail="Failed to add inventory item")
    return added


@app.put("/api/inventory/{item_id}")
async def api_update_inventory(item_id: str, updates: dict, _user: dict = Depends(_get_current_user)):
    """Update an inventory item."""
    success = update_inventory_item(_user["username"], item_id, updates)
    if not success:
        raise HTTPException(status_code=400, detail="Failed to update inventory item or item not found")
    return {"success": True}


@app.delete("/api/inventory/{item_id}")
async def api_delete_inventory(item_id: str, _user: dict = Depends(_get_current_user)):
    """Delete an inventory item."""
    success = delete_inventory_item(_user["username"], item_id)
    if not success:
        raise HTTPException(status_code=400, detail="Failed to delete inventory item or item not found")
    return {"success": True}


@app.get("/api/prescriptions")
async def api_list_prescriptions(_user: dict = Depends(_get_current_user)):
    """List recent prescription uploads."""
    results = db_list_prescriptions(_user["username"], limit=20)
    if results:
        return results
    # Fallback to in-memory
    return MEMORY_HISTORY


@app.get("/api/prescriptions/{doc_id}")
async def api_get_prescription(doc_id: str, _user: dict = Depends(_get_current_user)):
    """Get a single prescription by ID."""
    result = db_get_prescription(_user["username"], doc_id)
    if not result:
        raise HTTPException(status_code=404, detail="Prescription not found")
    return result


@app.post("/api/prescriptions/upload")
async def upload_prescription(
    file: UploadFile = File(...),
    preprocess: str = Form("false"),
    _user: dict = Depends(_get_current_user),
):
    """
    PHASE 1: OCR + NLP extraction only.
    Returns extracted medicines for pharmacist review/correction.
    Does NOT run validation, safety checks, or inventory.
    """
    backend, token = _get_inference_backend()
    if not token:
        raise HTTPException(
            status_code=500,
            detail="No inference token configured. Set LOCAL_INFERENCE_TOKEN in .env"
        )

    contents = await file.read()
    do_preprocess = preprocess.lower() in ("true", "1", "yes")

    try:
        # ── Step 1: Image Preprocessing ──
        preprocessing_applied = []
        if do_preprocess:
            contents, preprocessing_applied = preprocess_image(contents)
            logger.info("Preprocessing applied: %s", preprocessing_applied)

        # ── Step 2: Internal Model Extraction ──
        logger.info("Running inference via %s backend...", backend)
        if backend == "primary":
            raw_response = _run_primary_inference(token, contents)
        elif backend == "vision_fallback":
            raw_response = _run_vision_inference_fallback(token, contents)
        else:
            raw_response = _run_secondary_inference(token, contents)

        data = _parse_model_response(raw_response)

        medicines = data.get("medicines", [])
        raw_text = data.get("raw_text", "")
        if isinstance(raw_text, list):
            raw_text = "\n".join([str(x) for x in raw_text])
        elif not isinstance(raw_text, str):
            raw_text = str(raw_text or "")

        # ── Step 3: NLP Post-Processing (spaCy + regex) ──
        logger.info("Running NLP post-processing on %d medicines...", len(medicines))
        medicines = enrich_medicines_with_nlp(medicines, raw_text)

        # ── Step 4: Auto-correct via correction dictionary ──
        from pipeline.database import lookup_correction
        from pipeline.validate import fuzzy_match_drug
        for i, med in enumerate(medicines):
            raw_name = med.get("name_raw", "")
            
            # First try correction dictionary (pharmacist learned corrections)
            dict_correction = lookup_correction(raw_name)
            if dict_correction:
                logger.info(f"Dictionary auto-correction: '{raw_name}' -> '{dict_correction}'")
                medicines[i]["name_raw"] = dict_correction
                medicines[i]["name_ocr_original"] = raw_name
                medicines[i]["correction_source"] = "dictionary"
                continue
            
            # Then try fuzzy brand matching
            fuzzy_brand = fuzzy_match_drug(raw_name)
            if fuzzy_brand and fuzzy_brand.lower() != raw_name.lower():
                logger.info(f"Fuzzy brand correction: '{raw_name}' -> '{fuzzy_brand}'")
                medicines[i]["name_raw"] = fuzzy_brand
                medicines[i]["name_ocr_original"] = raw_name
                medicines[i]["correction_source"] = "fuzzy"

        # Return Phase 1 result — medicines for pharmacist review
        return {
            "phase": 1,
            "raw_text": raw_text,
            "medicines": medicines,
            "preprocessing_applied": preprocessing_applied or data.get("preprocessing_applied", []),
            "extraction_note": "Extracted with Internal Vision + Medical NLP Engine (Dual-Stage)",
        }

    except json.JSONDecodeError:
        raise HTTPException(
            status_code=500,
            detail=f"Model returned invalid JSON. Raw response: {raw_response[:500]}"
        )
    except Exception as e:
        logger.exception("Pipeline error")
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/prescriptions/confirm")
async def confirm_prescription(body: dict, _user: dict = Depends(_get_current_user)):
    """
    PHASE 2: Pharmacist has reviewed/corrected medicine names.
    Now runs: Validation → Safety → Inventory lookup (NO auto-deduct).
    Saves pharmacist corrections to the correction dictionary.
    """
    medicines = body.get("medicines", [])
    raw_text = body.get("raw_text", "")

    if not medicines:
        raise HTTPException(status_code=400, detail="No medicines provided.")

    try:
        # ── Save pharmacist corrections to dictionary ──
        from pipeline.database import save_correction
        for med in medicines:
            ocr_original = med.get("name_ocr_original")
            current_name = med.get("name_raw", "")
            pharmacist_edited = med.get("pharmacist_edited", False)
            
            if pharmacist_edited and current_name:
                # Pharmacist manually corrected this name
                ocr_key = ocr_original or current_name
                # Skip saving if the correction is identical (no actual change)
                if ocr_key.strip().lower() == current_name.strip().lower():
                    continue
                save_correction(ocr_key, current_name)
                logger.info(f"Pharmacist correction saved: '{ocr_key}' -> '{current_name}'")

        # ── Step 4: Drug Validation + fuzzy matching ──
        logger.info("Validating medicines against drug database...")
        validation = await validate_medicines(medicines)

        # ── Step 5: Safety Checks (interaction + dosage + duplicates) ──
        logger.info("Running safety checks...")
        from pipeline.safety import check_safety
        safety_alerts = await check_safety(medicines, validation)

        # ── Step 6: Inventory Lookup Agent (NO auto-deduct) ──
        logger.info("Running Pharmacy Inventory Agent...")
        from pipeline.inventory import check_inventory
        inventory_matches = check_inventory(_user["username"], medicines, validation)

        # ── Build full result ──
        result = {
            "phase": 2,
            "raw_text": raw_text,
            "medicines": medicines,
            "validation": validation,
            "safety_alerts": safety_alerts,
            "inventory": inventory_matches,
            "preprocessing_applied": body.get("preprocessing_applied", []),
            "extraction_note": body.get("extraction_note", ""),
        }

        # ── Save to MongoDB ──
        saved = save_prescription(
            username=_user["username"],
            filename=body.get("filename", "upload.png"),
            raw_text=raw_text,
            result=result,
        )
        MEMORY_HISTORY.insert(0, saved)
        if len(MEMORY_HISTORY) > 50:
            MEMORY_HISTORY.pop()

        logger.info(
            "Phase 2 complete: %d medicines, %d safety alerts",
            len(medicines), len(safety_alerts)
        )

        return result

    except Exception as e:
        logger.exception("Phase 2 pipeline error")
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/prescriptions/dispense")
async def dispense_medicines(body: dict, _user: dict = Depends(_get_current_user)):
    """
    PHASE 3: Pharmacist confirms which medicines to dispense.
    Deducts stock from MongoDB for each confirmed item.
    """
    items = body.get("items", [])
    if not items:
        raise HTTPException(status_code=400, detail="No items to dispense.")

    from pipeline.database import deduct_inventory
    results = []

    for item in items:
        brand = item.get("brand", "")
        quantity = int(item.get("quantity", 0))

        if not brand or quantity <= 0:
            results.append({"brand": brand, "success": False, "message": "Invalid brand or quantity."})
            continue

        success = deduct_inventory(_user["username"], brand, quantity)
        results.append({
            "brand": brand,
            "quantity": quantity,
            "success": success,
            "message": f"Dispensed {quantity} units of {brand}." if success else f"Failed to dispense {brand} — insufficient stock."
        })

    return {"dispensed": results}


# ─── Static files — serve React frontend build ───

FRONTEND_DIST = os.path.join(os.path.dirname(__file__), "frontend", "dist")

if os.path.isdir(FRONTEND_DIST):
    # Serve /assets/ directly
    assets_dir = os.path.join(FRONTEND_DIST, "assets")
    if os.path.isdir(assets_dir):
        app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")

    @app.get("/{full_path:path}")
    async def serve_frontend(full_path: str):
        """SPA fallback — serve index.html for unknown routes."""
        file_path = os.path.join(FRONTEND_DIST, full_path)
        if os.path.isfile(file_path):
            return FileResponse(file_path)
        return FileResponse(os.path.join(FRONTEND_DIST, "index.html"))


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)
