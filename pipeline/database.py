"""
MongoDB persistence layer.
Stores prescriptions and extraction results in a local MongoDB instance.
"""

import logging
import os
from datetime import datetime, timezone
from typing import Optional
from pymongo import MongoClient, DESCENDING
from pymongo.errors import ConnectionFailure

logger = logging.getLogger(__name__)

_client: Optional[MongoClient] = None
_db = None


def get_db():
    """
    Get or create the MongoDB connection.
    Uses MONGODB_URI from environment, defaults to localhost.
    """
    global _client, _db
    if _db is not None:
        return _db

    uri = os.getenv("MONGODB_URI", "mongodb://localhost:27017")
    db_name = os.getenv("MONGODB_DB", "prescription_reader")

    try:
        _client = MongoClient(uri, serverSelectionTimeoutMS=5000)
        # Verify connection
        _client.admin.command("ping")
        _db = _client[db_name]
        logger.info("Connected to MongoDB at %s, database: %s", uri, db_name)

        # Create indexes
        _db.prescriptions.create_index([("created_at", DESCENDING)])
        _db.prescriptions.create_index("filename")
        _db.users.create_index("username", unique=True)

        return _db
    except ConnectionFailure as e:
        logger.error("Failed to connect to MongoDB: %s", e)
        _db = None
        return None


def is_connected() -> bool:
    """Check if MongoDB is available."""
    db = get_db()
    return db is not None


def save_prescription(username: str, filename: str, raw_text: str, result: dict) -> dict:
    """
    Save a prescription result to MongoDB.
    Returns the saved document with its _id converted to string id.
    """
    db = get_db()
    if db is None:
        return _fallback_doc(username, filename, raw_text, result)

    doc = {
        "username": username,
        "filename": filename,
        "raw_text": raw_text,
        "result": result,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }

    inserted = db.prescriptions.insert_one(doc)

    return {
        "id": str(inserted.inserted_id),
        "username": username,
        "filename": filename,
        "raw_text": raw_text,
        "result": result,
        "created_at": doc["created_at"],
    }


def list_prescriptions(username: str, limit: int = 20) -> list[dict]:
    """
    Retrieve recent prescriptions from MongoDB.
    """
    db = get_db()
    if db is None:
        return []

    cursor = db.prescriptions.find(
        {"username": username},
        {"_id": 1, "filename": 1, "raw_text": 1, "result": 1, "created_at": 1}
    ).sort("created_at", DESCENDING).limit(limit)

    results = []
    for doc in cursor:
        results.append({
            "id": str(doc["_id"]),
            "filename": doc.get("filename", ""),
            "raw_text": doc.get("raw_text", ""),
            "result": doc.get("result", {}),
            "created_at": doc.get("created_at", ""),
        })

    return results


def lookup_indian_drug(drug_name: str) -> Optional[str]:
    """
    Search the local MongoDB 'indian_drugs' collection for a brand.
    Returns the generic name if found, else None.
    """
    db = get_db()
    if db is None:
        return None

    try:
        # Exact match first (case-insensitive)
        doc = db.indian_drugs.find_one({"brand_lower": drug_name.lower().strip()})
        if doc and "generic" in doc:
            return doc["generic"]

        # Try text search if exact match fails
        doc = db.indian_drugs.find_one(
            {"$text": {"$search": f'"{drug_name}"'}},
            {"score": {"$meta": "textScore"}}
        )
        if doc and "generic" in doc:
            return doc["generic"]
    except Exception as e:
        logger.error(f"Error querying local Indian DB: {e}")

    return None


def get_prescription(username: str, doc_id: str) -> Optional[dict]:
    """
    Get a single prescription by its MongoDB ObjectId string.
    """
    from bson import ObjectId
    db = get_db()
    if db is None:
        return None

    try:
        doc = db.prescriptions.find_one({"_id": ObjectId(doc_id), "username": username})
    except Exception:
        return None

    if not doc:
        return None

    return {
        "id": str(doc["_id"]),
        "filename": doc.get("filename", ""),
        "raw_text": doc.get("raw_text", ""),
        "result": doc.get("result", {}),
        "created_at": doc.get("created_at", ""),
    }


def _fallback_doc(username: str, filename: str, raw_text: str, result: dict) -> dict:
    """Create a document when MongoDB is unavailable."""
    import time
    return {
        "id": str(int(time.time())),
        "username": username,
        "filename": filename,
        "raw_text": raw_text,
        "result": result,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }


# ─── Correction Dictionary (Pharmacist Feedback Loop) ───

def lookup_correction(ocr_text: str) -> Optional[str]:
    """
    Check if the OCR text has been previously corrected by a pharmacist.
    Returns the corrected name, or None if no correction exists.
    """
    db = get_db()
    if db is None or not ocr_text:
        return None

    try:
        doc = db.correction_dictionary.find_one({"ocr_text": ocr_text.strip().lower()})
        if doc:
            return doc.get("corrected_to")
    except Exception as e:
        logger.error(f"Error looking up correction: {e}")

    return None


def save_correction(ocr_text: str, corrected_to: str) -> bool:
    """
    Save a pharmacist's name correction to the dictionary.
    If the correction already exists, increment its usage count.
    """
    db = get_db()
    if db is None or not ocr_text or not corrected_to:
        return False

    try:
        db.correction_dictionary.update_one(
            {"ocr_text": ocr_text.strip().lower()},
            {
                "$set": {
                    "corrected_to": corrected_to.strip(),
                    "last_used": datetime.now(timezone.utc).isoformat(),
                },
                "$inc": {"count": 1},
            },
            upsert=True,
        )
        logger.info(f"Saved correction: '{ocr_text}' -> '{corrected_to}'")
        return True
    except Exception as e:
        logger.error(f"Error saving correction: {e}")
        return False


def deduct_inventory(username: str, brand: str, quantity: int) -> bool:
    """Deduct stock from inventory for a specific brand."""
    db = get_db()
    if db is None or quantity <= 0:
        return False

    try:
        result = db.inventory.update_one(
            {"username": username, "brand": brand, "stock_count": {"$gte": quantity}},
            {"$inc": {"stock_count": -quantity}},
        )
        if result.modified_count > 0:
            logger.info(f"Deducted {quantity} units of {brand} from inventory.")
            db.dispense_history.insert_one({
                "username": username,
                "brand": brand,
                "quantity": quantity,
                "timestamp": datetime.now(timezone.utc).isoformat()
            })
            return True
        else:
            logger.warning(f"Could not deduct {quantity} of {brand} — insufficient stock.")
            return False
    except Exception as e:
        logger.error(f"Error deducting inventory: {e}")
        return False


def get_inventory_summary(username: str) -> dict:
    """Get the most asked medicine for week, month, and year."""
    from datetime import datetime, timedelta, timezone
    db = get_db()
    if db is None:
        return {"week": None, "month": None, "year": None}

    now = datetime.now(timezone.utc)
    week_ago = (now - timedelta(days=7)).isoformat()
    month_ago = (now - timedelta(days=30)).isoformat()
    year_ago = (now - timedelta(days=365)).isoformat()

    def get_top_brand(since_iso: str) -> Optional[dict]:
        pipeline = [
            {"$match": {"username": username, "timestamp": {"$gte": since_iso}}},
            {"$group": {"_id": "$brand", "total_quantity": {"$sum": "$quantity"}}},
            {"$sort": {"total_quantity": -1}},
            {"$limit": 1}
        ]
        res = list(db.dispense_history.aggregate(pipeline))
        if res:
            return {"brand": res[0]["_id"], "quantity": res[0]["total_quantity"]}
        return None

    return {
        "week": get_top_brand(week_ago),
        "month": get_top_brand(month_ago),
        "year": get_top_brand(year_ago),
    }

def get_inventory(username: str) -> list[dict]:
    """Retrieve all inventory items for a specific user."""
    db = get_db()
    if db is None:
        return []
    
    cursor = db.inventory.find({"username": username}).sort("brand", 1)
    results = []
    for doc in cursor:
        results.append({
            "id": str(doc["_id"]),
            "brand": doc.get("brand", ""),
            "generic": doc.get("generic", ""),
            "strength_mg": doc.get("strength_mg", ""),
            "form": doc.get("form", ""),
            "location": doc.get("location", ""),
            "stock_count": doc.get("stock_count", 0),
        })
    return results


def add_inventory_item(username: str, item: dict) -> Optional[dict]:
    """Add a new inventory item."""
    db = get_db()
    if db is None:
        return None
    
    doc = {
        "username": username,
        "brand": item.get("brand", "").strip(),
        "generic": item.get("generic", "").strip(),
        "strength_mg": item.get("strength_mg", "").strip(),
        "form": item.get("form", "").strip(),
        "location": item.get("location", "").strip(),
        "stock_count": int(item.get("stock_count", 0)),
    }
    
    try:
        inserted = db.inventory.insert_one(doc)
        doc["id"] = str(inserted.inserted_id)
        del doc["_id"]
        return doc
    except Exception as e:
        logger.error(f"Error adding inventory: {e}")
        return None


def update_inventory_item(username: str, item_id: str, updates: dict) -> bool:
    """Update an existing inventory item."""
    from bson import ObjectId
    db = get_db()
    if db is None:
        return False
    
    allowed_fields = {"brand", "generic", "strength_mg", "form", "location", "stock_count"}
    update_doc = {k: v for k, v in updates.items() if k in allowed_fields}
    if "stock_count" in update_doc:
        update_doc["stock_count"] = int(update_doc["stock_count"])
    
    if not update_doc:
        return False
        
    try:
        result = db.inventory.update_one(
            {"_id": ObjectId(item_id), "username": username},
            {"$set": update_doc}
        )
        return result.modified_count > 0 or result.matched_count > 0
    except Exception as e:
        logger.error(f"Error updating inventory: {e}")
        return False


def delete_inventory_item(username: str, item_id: str) -> bool:
    """Delete an inventory item."""
    from bson import ObjectId
    db = get_db()
    if db is None:
        return False
        
    try:
        result = db.inventory.delete_one({"_id": ObjectId(item_id), "username": username})
        return result.deleted_count > 0
    except Exception as e:
        logger.error(f"Error deleting inventory: {e}")
        return False


def get_user_by_username(username: str) -> Optional[dict]:
    """Fetch a single user by normalized username."""
    db = get_db()
    if db is None:
        return None
    return db.users.find_one({"username": username.strip().lower()})


def create_user(username: str, password_hash: str) -> Optional[dict]:
    """Create a user in users collection and return safe payload."""
    db = get_db()
    if db is None:
        return None
    uname = username.strip().lower()
    doc = {
        "username": uname,
        "password_hash": password_hash,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    try:
        inserted = db.users.insert_one(doc)
        return {
            "id": str(inserted.inserted_id),
            "username": uname,
            "created_at": doc["created_at"],
        }
    except Exception as e:
        logger.error("Error creating user: %s", e)
        return None
