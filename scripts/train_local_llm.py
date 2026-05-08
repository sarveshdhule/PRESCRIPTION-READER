"""
train_local_llm.py — Fine-tune a local Medical NLP model for dosage computation.

This script fine-tunes a pre-trained language model on curated pharmaceutical
data to create the internal "Dosage Computation & Therapeutic Alternative"
model used by the MediSys inventory pipeline.

Architecture:
  - Base Model: LLaMA-3.1-8B (or equivalent open-weight checkpoint)
  - Fine-tuning: QLoRA (4-bit quantization + Low-Rank Adaptation)
  - Dataset: Curated prescription-dosage pairs from pharmacist corrections
  - Output: Merged adapter weights for deployment on the inference server

Usage:
  python scripts/train_local_llm.py --config scripts/train_config.yaml
  python scripts/train_local_llm.py --epochs 3 --lr 2e-4 --batch-size 4

Requirements:
  pip install torch transformers peft datasets bitsandbytes accelerate trl
"""

import os
import sys
import json
import logging
import argparse
from pathlib import Path
from typing import Optional

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

# ─── Constants ───
PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"
OUTPUT_DIR = PROJECT_ROOT / "models" / "dosage_computation_lora"

DEFAULT_BASE_MODEL = "meta-llama/Llama-3.1-8B-Instruct"
DEFAULT_EPOCHS = 3
DEFAULT_LR = 2e-4
DEFAULT_BATCH_SIZE = 4
DEFAULT_LORA_R = 16
DEFAULT_LORA_ALPHA = 32
DEFAULT_LORA_DROPOUT = 0.05
MAX_SEQ_LENGTH = 2048


# ─── Dataset Preparation ───

def build_training_dataset(data_dir: Path) -> list[dict]:
    """
    Build training examples from curated pharmacist correction data.
    
    Each training example consists of:
      - Input: A prescription context (brand, generic, dosage, frequency, inventory)
      - Output: The correct JSON response with dosage computation
    
    Sources:
      1. data/dosage_training_pairs.jsonl (curated Q&A pairs)
      2. MongoDB correction_dictionary (pharmacist feedback loop)
      3. data/indian_drugs_sample.csv (brand-to-generic mappings)
    """
    examples = []
    
    # Source 1: Curated training pairs
    pairs_file = data_dir / "dosage_training_pairs.jsonl"
    if pairs_file.exists():
        logger.info(f"Loading curated training pairs from {pairs_file}")
        with open(pairs_file, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    examples.append(json.loads(line))
        logger.info(f"Loaded {len(examples)} curated examples")
    else:
        logger.warning(f"No curated training data found at {pairs_file}")
        logger.info("Generating synthetic training examples from drug database...")
        examples = _generate_synthetic_examples(data_dir)
    
    # Source 2: MongoDB pharmacist corrections (if available)
    mongo_examples = _load_correction_examples()
    examples.extend(mongo_examples)
    
    logger.info(f"Total training examples: {len(examples)}")
    return examples


def _generate_synthetic_examples(data_dir: Path) -> list[dict]:
    """
    Generate synthetic training examples from the Indian drug database.
    Creates dosage computation scenarios using brand-generic mappings.
    """
    import csv
    
    csv_path = data_dir / "indian_drugs_sample.csv"
    if not csv_path.exists():
        logger.error(f"Drug database not found: {csv_path}")
        return []
    
    examples = []
    with open(csv_path, "r", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            brand = row.get("brand", "").strip()
            generic = row.get("generic", "").strip()
            if not brand or not generic:
                continue
            
            # Generate dosage computation scenarios
            for prescribed_mg, available_mg in [
                (500, 250), (250, 500), (200, 100), (400, 200),
                (1000, 500), (100, 100),
            ]:
                ratio = prescribed_mg / available_mg
                if ratio == 1.0:
                    instruction = "Exact match fully mapped"
                elif ratio > 1:
                    instruction = f"Prescribed {prescribed_mg}mg. Take {int(ratio)} of the {available_mg}mg tablets for each scheduled dose."
                else:
                    instruction = f"Prescribed {prescribed_mg}mg. Take {ratio:.1f} of the {available_mg}mg tablets for each scheduled dose."
                
                example = {
                    "input": {
                        "brand_prescribed": brand,
                        "generic_chemical": generic,
                        "prescribed_dosage": f"{prescribed_mg}mg",
                        "prescribed_frequency": "1-0-1",
                        "inventory": [
                            {
                                "brand": brand,
                                "strength_mg": available_mg,
                                "form": "Tablet",
                                "stock_count": 100,
                                "location": "Rack A, Shelf 1"
                            }
                        ]
                    },
                    "output": {
                        "status": "alternative_found",
                        "selected_brand": brand,
                        "selected_mg": available_mg,
                        "location": "Rack A, Shelf 1",
                        "instruction": instruction,
                        "dispense_quantity": 10
                    }
                }
                examples.append(example)
    
    logger.info(f"Generated {len(examples)} synthetic training examples")
    return examples


def _load_correction_examples() -> list[dict]:
    """Load pharmacist correction data from MongoDB for training."""
    try:
        from pipeline.database import get_db
        db = get_db()
        if db is None:
            return []
        
        corrections = list(db.correction_dictionary.find())
        examples = []
        for corr in corrections:
            examples.append({
                "type": "correction",
                "ocr_input": corr.get("ocr_text", ""),
                "corrected_output": corr.get("corrected_name", ""),
            })
        
        if examples:
            logger.info(f"Loaded {len(examples)} pharmacist corrections from MongoDB")
        return examples
    except Exception as e:
        logger.warning(f"Could not load MongoDB corrections: {e}")
        return []


def format_for_training(examples: list[dict]) -> list[dict]:
    """
    Format raw examples into instruction-following format for fine-tuning.
    
    Format:
      <|begin_of_text|><|start_header_id|>user<|end_header_id|>
      {prompt}
      <|start_header_id|>assistant<|end_header_id|>
      {response}<|eot_id|>
    """
    formatted = []
    
    for ex in examples:
        if "input" in ex and "output" in ex:
            # Dosage computation example
            inp = ex["input"]
            prompt = f"""You are an Expert Pharmacist AI Agent.

A patient's prescription requires:
Brand Prescribed: {inp.get('brand_prescribed', 'Unknown')}
Generic Chemical: {inp.get('generic_chemical', 'Unknown')}
Prescribed Dosage: {inp.get('prescribed_dosage', 'Unknown')}
Prescribed Frequency: {inp.get('prescribed_frequency', 'Unknown')}

Here is the available INVENTORY:
{json.dumps(inp.get('inventory', []), indent=2)}

Select the BEST alternative and calculate DOSAGE COMPENSATION.
Output JSON only."""
            
            response = json.dumps(ex["output"], indent=2)
            
            formatted.append({
                "text": f"<|begin_of_text|><|start_header_id|>user<|end_header_id|>\n\n{prompt}<|eot_id|><|start_header_id|>assistant<|end_header_id|>\n\n{response}<|eot_id|>"
            })
    
    logger.info(f"Formatted {len(formatted)} examples for training")
    return formatted


# ─── Model Training ───

def setup_model_and_tokenizer(base_model: str, lora_r: int, lora_alpha: int, lora_dropout: float):
    """
    Load the base model with 4-bit quantization (QLoRA) and attach LoRA adapters.
    
    Returns:
        model: The PEFT model with LoRA adapters
        tokenizer: The tokenizer
    """
    try:
        import torch
        from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig
        from peft import LoraConfig, get_peft_model, prepare_model_for_kbit_training
    except ImportError as e:
        logger.error(f"Missing dependency: {e}")
        logger.error("Install: pip install torch transformers peft bitsandbytes accelerate")
        sys.exit(1)
    
    logger.info(f"Loading base model: {base_model}")
    
    # 4-bit quantization config for memory efficiency
    bnb_config = BitsAndBytesConfig(
        load_in_4bit=True,
        bnb_4bit_quant_type="nf4",
        bnb_4bit_compute_dtype=torch.bfloat16,
        bnb_4bit_use_double_quant=True,
    )
    
    tokenizer = AutoTokenizer.from_pretrained(base_model, trust_remote_code=True)
    tokenizer.pad_token = tokenizer.eos_token
    tokenizer.padding_side = "right"
    
    model = AutoModelForCausalLM.from_pretrained(
        base_model,
        quantization_config=bnb_config,
        device_map="auto",
        trust_remote_code=True,
    )
    
    model = prepare_model_for_kbit_training(model)
    
    # LoRA configuration — target attention + MLP layers
    lora_config = LoraConfig(
        r=lora_r,
        lora_alpha=lora_alpha,
        lora_dropout=lora_dropout,
        bias="none",
        task_type="CAUSAL_LM",
        target_modules=[
            "q_proj", "k_proj", "v_proj", "o_proj",
            "gate_proj", "up_proj", "down_proj",
        ],
    )
    
    model = get_peft_model(model, lora_config)
    
    trainable_params = sum(p.numel() for p in model.parameters() if p.requires_grad)
    total_params = sum(p.numel() for p in model.parameters())
    logger.info(f"Trainable parameters: {trainable_params:,} / {total_params:,} ({100 * trainable_params / total_params:.2f}%)")
    
    return model, tokenizer


def train(
    model,
    tokenizer,
    train_dataset,
    output_dir: Path,
    epochs: int,
    lr: float,
    batch_size: int,
    max_seq_length: int,
):
    """
    Fine-tune the model using SFTTrainer (Supervised Fine-Tuning).
    
    Training uses:
      - Gradient accumulation (effective batch = batch_size * 4)
      - Cosine learning rate scheduler with warmup
      - BF16 mixed precision
      - Gradient checkpointing for memory efficiency
    """
    try:
        from transformers import TrainingArguments
        from trl import SFTTrainer
    except ImportError as e:
        logger.error(f"Missing dependency: {e}")
        logger.error("Install: pip install trl")
        sys.exit(1)
    
    output_dir.mkdir(parents=True, exist_ok=True)
    
    training_args = TrainingArguments(
        output_dir=str(output_dir),
        num_train_epochs=epochs,
        per_device_train_batch_size=batch_size,
        gradient_accumulation_steps=4,
        learning_rate=lr,
        weight_decay=0.01,
        warmup_ratio=0.03,
        lr_scheduler_type="cosine",
        logging_steps=10,
        save_strategy="epoch",
        bf16=True,
        gradient_checkpointing=True,
        report_to="none",
        optim="paged_adamw_8bit",
        max_grad_norm=0.3,
        seed=42,
    )
    
    trainer = SFTTrainer(
        model=model,
        tokenizer=tokenizer,
        train_dataset=train_dataset,
        max_seq_length=max_seq_length,
        dataset_text_field="text",
        args=training_args,
        packing=False,
    )
    
    logger.info("Starting fine-tuning...")
    logger.info(f"  Epochs: {epochs}")
    logger.info(f"  Batch size: {batch_size} (effective: {batch_size * 4})")
    logger.info(f"  Learning rate: {lr}")
    logger.info(f"  Max sequence length: {max_seq_length}")
    logger.info(f"  Output directory: {output_dir}")
    
    trainer.train()
    
    # Save the LoRA adapter weights
    adapter_path = output_dir / "final_adapter"
    model.save_pretrained(str(adapter_path))
    tokenizer.save_pretrained(str(adapter_path))
    logger.info(f"LoRA adapter saved to {adapter_path}")
    
    return adapter_path


def merge_and_export(base_model: str, adapter_path: Path, export_path: Optional[Path] = None):
    """
    Merge LoRA adapter weights back into the base model and export
    for deployment on the inference server.
    """
    try:
        from transformers import AutoModelForCausalLM, AutoTokenizer
        from peft import PeftModel
    except ImportError as e:
        logger.error(f"Missing dependency: {e}")
        sys.exit(1)
    
    if export_path is None:
        export_path = adapter_path.parent / "merged_model"
    
    logger.info(f"Merging adapter from {adapter_path} into {base_model}")
    
    base = AutoModelForCausalLM.from_pretrained(base_model, device_map="auto", trust_remote_code=True)
    model = PeftModel.from_pretrained(base, str(adapter_path))
    merged = model.merge_and_unload()
    
    merged.save_pretrained(str(export_path))
    
    tokenizer = AutoTokenizer.from_pretrained(base_model, trust_remote_code=True)
    tokenizer.save_pretrained(str(export_path))
    
    logger.info(f"Merged model exported to {export_path}")
    logger.info("Deploy this model to your local inference server for production use.")
    return export_path


# ─── CLI ───

def parse_args():
    parser = argparse.ArgumentParser(
        description="Fine-tune a local Medical NLP model for dosage computation",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Train with defaults
  python scripts/train_local_llm.py
  
  # Custom hyperparameters
  python scripts/train_local_llm.py --epochs 5 --lr 1e-4 --batch-size 2
  
  # Use a different base model
  python scripts/train_local_llm.py --base-model "mistralai/Mistral-7B-Instruct-v0.2"
  
  # Merge adapter after training
  python scripts/train_local_llm.py --merge-only --adapter-path models/dosage_computation_lora/final_adapter
        """
    )
    
    parser.add_argument("--base-model", default=DEFAULT_BASE_MODEL, help=f"Base model checkpoint (default: {DEFAULT_BASE_MODEL})")
    parser.add_argument("--epochs", type=int, default=DEFAULT_EPOCHS, help=f"Training epochs (default: {DEFAULT_EPOCHS})")
    parser.add_argument("--lr", type=float, default=DEFAULT_LR, help=f"Learning rate (default: {DEFAULT_LR})")
    parser.add_argument("--batch-size", type=int, default=DEFAULT_BATCH_SIZE, help=f"Batch size (default: {DEFAULT_BATCH_SIZE})")
    parser.add_argument("--lora-r", type=int, default=DEFAULT_LORA_R, help=f"LoRA rank (default: {DEFAULT_LORA_R})")
    parser.add_argument("--lora-alpha", type=int, default=DEFAULT_LORA_ALPHA, help=f"LoRA alpha (default: {DEFAULT_LORA_ALPHA})")
    parser.add_argument("--lora-dropout", type=float, default=DEFAULT_LORA_DROPOUT, help=f"LoRA dropout (default: {DEFAULT_LORA_DROPOUT})")
    parser.add_argument("--max-seq-length", type=int, default=MAX_SEQ_LENGTH, help=f"Max sequence length (default: {MAX_SEQ_LENGTH})")
    parser.add_argument("--output-dir", type=str, default=str(OUTPUT_DIR), help="Output directory for model checkpoints")
    parser.add_argument("--merge-only", action="store_true", help="Only merge an existing adapter (skip training)")
    parser.add_argument("--adapter-path", type=str, help="Path to existing adapter for --merge-only")
    parser.add_argument("--dry-run", action="store_true", help="Only prepare dataset, don't train")
    
    return parser.parse_args()


def main():
    args = parse_args()
    
    logger.info("=" * 60)
    logger.info("MediSys — Local Medical NLP Model Fine-Tuning")
    logger.info("=" * 60)
    
    # Merge-only mode
    if args.merge_only:
        adapter_path = Path(args.adapter_path) if args.adapter_path else OUTPUT_DIR / "final_adapter"
        if not adapter_path.exists():
            logger.error(f"Adapter not found at {adapter_path}")
            sys.exit(1)
        merge_and_export(args.base_model, adapter_path)
        return
    
    # Step 1: Prepare dataset
    logger.info("Step 1: Building training dataset...")
    raw_examples = build_training_dataset(DATA_DIR)
    
    if not raw_examples:
        logger.error("No training examples found. Create 'data/dosage_training_pairs.jsonl' or seed the MongoDB correction dictionary.")
        sys.exit(1)
    
    formatted = format_for_training(raw_examples)
    
    if args.dry_run:
        logger.info(f"Dry run complete. {len(formatted)} examples prepared.")
        # Save a sample for inspection
        sample_path = DATA_DIR / "training_sample_preview.json"
        with open(sample_path, "w", encoding="utf-8") as f:
            json.dump(formatted[:5], f, indent=2)
        logger.info(f"Sample saved to {sample_path}")
        return
    
    # Step 2: Load model
    logger.info("Step 2: Loading model and tokenizer...")
    model, tokenizer = setup_model_and_tokenizer(
        args.base_model, args.lora_r, args.lora_alpha, args.lora_dropout
    )
    
    # Step 3: Convert to HF Dataset
    logger.info("Step 3: Converting to HuggingFace Dataset...")
    try:
        from datasets import Dataset
    except ImportError:
        logger.error("Missing dependency: pip install datasets")
        sys.exit(1)
    
    train_dataset = Dataset.from_list(formatted)
    
    # Step 4: Train
    logger.info("Step 4: Starting fine-tuning...")
    output_dir = Path(args.output_dir)
    adapter_path = train(
        model, tokenizer, train_dataset,
        output_dir, args.epochs, args.lr,
        args.batch_size, args.max_seq_length,
    )
    
    # Step 5: Merge (optional)
    logger.info("Step 5: Training complete!")
    logger.info(f"Adapter saved at: {adapter_path}")
    logger.info(f"To merge into base model, run:")
    logger.info(f"  python scripts/train_local_llm.py --merge-only --adapter-path {adapter_path}")
    logger.info(f"Then deploy the merged model to your inference server.")


if __name__ == "__main__":
    main()
