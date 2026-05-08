"""
Seed script to ingest mock pharmacy inventory.
"""

import os
import json
import sys
from pymongo import MongoClient, ASCENDING, TEXT

def seed_inventory():
    uri = os.getenv("MONGODB_URI", "mongodb://localhost:27017")
    db_name = os.getenv("MONGODB_DB", "prescription_reader")
    json_file = os.path.join(os.path.dirname(__file__), "..", "data", "pharmacy_inventory_sample.json")

    print(f"Connecting to MongoDB at {uri} (Database: {db_name})...")
    
    try:
        client = MongoClient(uri, serverSelectionTimeoutMS=3000)
        client.admin.command("ping")
        db = client[db_name]
    except Exception as e:
        print(f"Failed to connect to MongoDB: {e}")
        sys.exit(1)

    with open(json_file, "r") as f:
        data = json.load(f)

    collection = db.inventory
    collection.create_index([("generic", ASCENDING)])
    collection.create_index([("brand", ASCENDING)])

    count = 0
    for doc in data:
        collection.update_one(
            {"brand": doc["brand"], "strength_mg": doc["strength_mg"]},
            {"$set": doc},
            upsert=True
        )
        count += 1

    print(f"Successfully seeded {count} inventory items into MongoDB.")

if __name__ == "__main__":
    from dotenv import load_dotenv
    load_dotenv(os.path.join(os.path.dirname(__file__), "..", ".env"))
    seed_inventory()
