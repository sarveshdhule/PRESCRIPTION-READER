import type { PrescriptionListItem, ProcessResult, Phase1Result, Medicine, DispenseItem, DispenseResult } from './types'

const base = import.meta.env.VITE_API_URL ?? '/api'

/** Phase 1: Upload image → OCR + NLP extraction only */
export async function uploadPrescription(file: File, preprocess: boolean): Promise<Phase1Result> {
  const fd = new FormData()
  fd.append('file', file)
  fd.append('preprocess', preprocess ? 'true' : 'false')
  const r = await fetch(`${base}/prescriptions/upload`, {
    method: 'POST',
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
    headers: { 'Content-Type': 'application/json' },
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
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ items }),
  })
  if (!r.ok) {
    const t = await r.text()
    throw new Error(t || r.statusText)
  }
  return r.json() as Promise<{ dispensed: DispenseResult[] }>
}

export async function listPrescriptions(): Promise<PrescriptionListItem[]> {
  const r = await fetch(`${base}/prescriptions`)
  if (!r.ok) throw new Error(await r.text())
  return r.json() as Promise<PrescriptionListItem[]>
}

export async function healthCheck(): Promise<{ status: string }> {
  const r = await fetch(`${base}/health`)
  if (!r.ok) throw new Error('API unavailable')
  return r.json() as Promise<{ status: string }>
}
