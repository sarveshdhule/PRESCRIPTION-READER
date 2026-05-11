import type {
  PrescriptionListItem,
  ProcessResult,
  Phase1Result,
  Medicine,
  DispenseItem,
  DispenseResult,
  AuthResponse,
  InventoryItem,
  InventorySummary,
} from './types'

const base = import.meta.env.VITE_API_URL ?? '/api'
const TOKEN_KEY = 'medisys_jwt_token'

function token(): string | null {
  return localStorage.getItem(TOKEN_KEY)
}

function withAuthHeaders(init?: HeadersInit): Headers {
  const h = new Headers(init ?? {})
  const t = token()
  if (t) h.set('Authorization', `Bearer ${t}`)
  return h
}

export function setAuthToken(jwtToken: string) {
  localStorage.setItem(TOKEN_KEY, jwtToken)
}

export function clearAuthToken() {
  localStorage.removeItem(TOKEN_KEY)
}

export async function registerUser(username: string, password: string): Promise<AuthResponse> {
  const r = await fetch(`${base}/auth/register`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ username, password }),
  })
  if (!r.ok) throw new Error(await r.text())
  return r.json() as Promise<AuthResponse>
}

export async function loginUser(username: string, password: string): Promise<AuthResponse> {
  const r = await fetch(`${base}/auth/login`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ username, password }),
  })
  if (!r.ok) throw new Error(await r.text())
  return r.json() as Promise<AuthResponse>
}

/** Phase 1: Upload image → OCR + NLP extraction only */
export async function uploadPrescription(file: File, preprocess: boolean): Promise<Phase1Result> {
  const fd = new FormData()
  fd.append('file', file)
  fd.append('preprocess', preprocess ? 'true' : 'false')
  const r = await fetch(`${base}/prescriptions/upload`, {
    method: 'POST',
    headers: withAuthHeaders(),
    body: fd,
  })
  if (!r.ok) {
    const t = await r.text()
    throw new Error(t || r.statusText)
  }
  return r.json() as Promise<Phase1Result>
}

/** Phase 2: Confirm corrected medicines → Validation + Safety + Inventory */
export async function confirmPrescription(
  medicines: Medicine[],
  raw_text: string,
  meta: { preprocessing_applied?: string[]; extraction_note?: string; filename?: string }
): Promise<ProcessResult> {
  const r = await fetch(`${base}/prescriptions/confirm`, {
    method: 'POST',
    headers: withAuthHeaders({ 'Content-Type': 'application/json' }),
    body: JSON.stringify({
      medicines,
      raw_text,
      ...meta,
    }),
  })
  if (!r.ok) {
    const t = await r.text()
    throw new Error(t || r.statusText)
  }
  return r.json() as Promise<ProcessResult>
}

/** Phase 3: Dispense selected items → Deduct from inventory */
export async function dispenseMedicines(items: DispenseItem[]): Promise<{ dispensed: DispenseResult[] }> {
  const r = await fetch(`${base}/prescriptions/dispense`, {
    method: 'POST',
    headers: withAuthHeaders({ 'Content-Type': 'application/json' }),
    body: JSON.stringify({ items }),
  })
  if (!r.ok) {
    const t = await r.text()
    throw new Error(t || r.statusText)
  }
  return r.json() as Promise<{ dispensed: DispenseResult[] }>
}

export async function listPrescriptions(): Promise<PrescriptionListItem[]> {
  const r = await fetch(`${base}/prescriptions`, { headers: withAuthHeaders() })
  if (!r.ok) throw new Error(await r.text())
  return r.json() as Promise<PrescriptionListItem[]>
}

export async function healthCheck(): Promise<{ status: string }> {
  const r = await fetch(`${base}/health`)
  if (!r.ok) throw new Error('API unavailable')
  return r.json() as Promise<{ status: string }>
}

export async function getInventory(): Promise<InventoryItem[]> {
  const r = await fetch(`${base}/inventory`, { headers: withAuthHeaders() })
  if (!r.ok) throw new Error(await r.text())
  return r.json() as Promise<InventoryItem[]>
}

export async function getInventorySummary(): Promise<InventorySummary> {
  const r = await fetch(`${base}/inventory/summary`, { headers: withAuthHeaders() })
  if (!r.ok) throw new Error(await r.text())
  return r.json() as Promise<InventorySummary>
}

export async function addInventoryItem(item: InventoryItem): Promise<InventoryItem> {
  const r = await fetch(`${base}/inventory`, {
    method: 'POST',
    headers: withAuthHeaders({ 'Content-Type': 'application/json' }),
    body: JSON.stringify(item),
  })
  if (!r.ok) throw new Error(await r.text())
  return r.json() as Promise<InventoryItem>
}

export async function updateInventoryItem(id: string, updates: Partial<InventoryItem>): Promise<{ success: boolean }> {
  const r = await fetch(`${base}/inventory/${id}`, {
    method: 'PUT',
    headers: withAuthHeaders({ 'Content-Type': 'application/json' }),
    body: JSON.stringify(updates),
  })
  if (!r.ok) throw new Error(await r.text())
  return r.json() as Promise<{ success: boolean }>
}

export async function deleteInventoryItem(id: string): Promise<{ success: boolean }> {
  const r = await fetch(`${base}/inventory/${id}`, {
    method: 'DELETE',
    headers: withAuthHeaders(),
  })
  if (!r.ok) throw new Error(await r.text())
  return r.json() as Promise<{ success: boolean }>
}
