export interface Dosage {
  value: number
  unit: string
}

export interface Ingredient {
  name_raw: string
  dose_text?: string
  dosage?: { value: number; unit: string } | null
}

export interface Medicine {
  name_raw: string
  name_ocr_original?: string
  correction_source?: string
  pharmacist_edited?: boolean
  line: string
  dosages: Dosage[]
  frequency_text: string[]
  schedule_1_0_1: { morning: number; noon: number; night: number } | null
  ingredients?: Ingredient[]
  instructions?: string[]
  confidence?: string
  validate_in_openfda?: boolean
  /** Only these rows are sent to openFDA */
  source?: string
  parser_version?: string
}

export interface SafetyAlert {
  type: string
  severity: string
  detail: string
  pair?: string[]
}

export interface OpenFdaDrugStatus {
  input: string
  status: string
  reason?: string
  openfda?: {
    matched?: boolean
    skipped?: boolean
    generic_name?: string
    brand_name?: string
    substance_name?: string
  }
}

export interface ValidationResult {
  drugs?: OpenFdaDrugStatus[]
  openfda_note?: string
  [key: string]: unknown
}

export interface InventoryAlternative {
  generic_name: string
  reason: string
  available_brands: {
    brand: string
    strength_mg: number
    form: string
    stock_count: number
    location: string
  }[]
}

export interface InventoryStatus {
  input: string
  generic: string | null
  status: string
  message?: string
  inventory_match?: string
  dispensing_instruction?: string
  location?: string
  dispense_quantity?: number
  alternatives?: InventoryAlternative[]
}

export interface ProcessResult {
  phase?: number
  raw_text: string
  medicines: Medicine[]
  validation: ValidationResult
  safety_alerts: SafetyAlert[]
  inventory?: InventoryStatus[]
  preprocessing_applied: string[]
  extraction_note?: string | null
}

export interface Phase1Result {
  phase: 1
  raw_text: string
  medicines: Medicine[]
  preprocessing_applied: string[]
  extraction_note?: string
}

export interface DispenseItem {
  brand: string
  quantity: number
}

export interface DispenseResult {
  brand: string
  quantity: number
  success: boolean
  message: string
}

export interface PrescriptionListItem {
  id: string
  filename: string
  raw_text: string
  result: ProcessResult
  created_at: string
}

export interface UserProfile {
  id?: string
  username: string
  created_at?: string
}

export interface AuthResponse {
  access_token: string
  token_type: string
  user: UserProfile
}

export interface InventoryItem {
  id?: string
  brand: string
  generic: string
  strength_mg: number | string
  form: string
  stock_count: number
  location: string
}

export interface InventorySummary {
  week: { brand: string; quantity: number } | null
  month: { brand: string; quantity: number } | null
  year: { brand: string; quantity: number } | null
}
