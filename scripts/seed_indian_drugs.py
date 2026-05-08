"""
Seed script to ingest customized Indian drug datset (CSV) into MongoDB.
Allows the prescription reader to resolve local brand names to generics,
which bridges compatibility with openFDA and RxNorm.
"""

import os
import csv
import sys
from pymongo import MongoClient, ASCENDING, TEXT

def seed_database():
    uri = os.getenv("MONGODB_URI", "mongodb://localhost:27017")
    db_name = os.getenv("MONGODB_DB", "prescription_reader")
    csv_file = os.path.join(os.path.dirname(__file__), "..", "data", "indian_drugs_sample.csv")

    print(f"Connecting to MongoDB at {uri} (Database: {db_name})...")
    
    try:
        client = MongoClient(uri, serverSelectionTimeoutMS=3000)
        client.admin.command("ping")
        db = client[db_name]
    except Exception as e:
        print(f"Failed to connect to MongoDB: {e}")
        print("Please ensure MongoDB is running to host the local drug database.")
        sys.exit(1)

    print(f"Reading CSV dataset from {csv_file}...")
    
    if not os.path.exists(csv_file):
        print(f"Error: Could not find dataset at {csv_file}")
        sys.exit(1)

    collection = db.indian_drugs
    # Create indexes for exact matches and text searches
    collection.create_index([("brand_lower", ASCENDING)], unique=True)
    collection.create_index([("brand", TEXT), ("generic", TEXT)])

    batch = []
    count = 0
    with open(csv_file, "r", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            brand = row.get("brand", "").strip()
            generic = row.get("generic", "").strip()

            if not brand or not generic:
                continue
                
            doc = {
                "brand": brand,
                "brand_lower": brand.lower(),
                "generic": generic,
            }
            batch.append(doc)
            
            # Upsert into MongoDB
            collection.update_one(
                {"brand_lower": brand.lower()},
                {"$set": doc},
                upsert=True
            )
            count += 1

    print(f"Successfully seeded {count} Indian drugs into MongoDB.")

if __name__ == "__main__":
    from dotenv import load_dotenv
    load_dotenv(os.path.join(os.path.dirname(__file__), "..", ".env"))
    seed_database()
