import { useCallback, useEffect, useState } from 'react'
import {
  healthCheck,
  listPrescriptions,
  uploadPrescription,
  confirmPrescription,
  dispenseMedicines,
  loginUser,
  registerUser,
  setAuthToken,
  clearAuthToken,
} from './api'
import type { PrescriptionListItem, ProcessResult, Phase1Result, Medicine, DispenseResult, UserProfile } from './types'
import InventoryManager from './InventoryManager'
import './App.css'

function severityClass(s: string): string {
  if (s === 'high') return 'alert-high'
  if (s === 'medium') return 'alert-medium'
  return 'alert-low'
}

function downloadJson(data: object, filename: string) {
  const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' })
  const a = document.createElement('a')
  a.href = URL.createObjectURL(blob)
  a.download = filename
  a.click()
  URL.revokeObjectURL(a.href)
}

function downloadCsv(rows: Record<string, string>[]) {
  if (!rows.length) return
  const keys = Object.keys(rows[0])
  const esc = (v: string) => `"${String(v).replace(/"/g, '""')}"`
  const lines = [keys.join(','), ...rows.map((r) => keys.map((k) => esc(r[k] ?? '')).join(','))]
  const blob = new Blob([lines.join('\n')], { type: 'text/csv;charset=utf-8' })
  const a = document.createElement('a')
  a.href = URL.createObjectURL(blob)
  a.download = 'prescription_medicines.csv'
  a.click()
  URL.revokeObjectURL(a.href)
}

const EMPTY_MED: Medicine = {
  name_raw: '',
  line: '',
  dosages: [],
  frequency_text: [],
  schedule_1_0_1: null,
  ingredients: [],
  instructions: [],
  confidence: 'low',
  pharmacist_edited: true,
}

function App() {
  const [authTab, setAuthTab] = useState<'login' | 'register'>('login')
  const [mainTab, setMainTab] = useState<'scanner' | 'inventory'>('scanner')
  const [authUser, setAuthUser] = useState<UserProfile | null>(null)
  const [authLoading, setAuthLoading] = useState(false)
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')

  const [apiOk, setApiOk] = useState<boolean | null>(null)
  const [loading, setLoading] = useState(false)
  const [confirming, setConfirming] = useState(false)
  const [error, setError] = useState<string | null>(null)

  // Phase 1 state
  const [phase1, setPhase1] = useState<Phase1Result | null>(null)
  const [editedMeds, setEditedMeds] = useState<Medicine[]>([])

  // Phase 2 state
  const [result, setResult] = useState<ProcessResult | null>(null)

  // Phase 3 state
  const [dispensed, setDispensed] = useState<Record<number, DispenseResult>>({})
  const [dispensing, setDispensing] = useState<Record<number, boolean>>({})
  const [dispensingAll, setDispensingAll] = useState(false)

  const [preprocess, setPreprocess] = useState(true)
  const [history, setHistory] = useState<PrescriptionListItem[]>([])

  const refreshHistory = useCallback(() => {
    listPrescriptions()
      .then(setHistory)
      .catch(() => setHistory([]))
  }, [])

  // Restore auth session from stored JWT on page load
  useEffect(() => {
    healthCheck()
      .then(() => setApiOk(true))
      .catch(() => setApiOk(false))

    const storedToken = localStorage.getItem('medisys_jwt_token')
    if (storedToken) {
      try {
        // Decode JWT payload (base64) to get username
        const payload = JSON.parse(atob(storedToken.split('.')[1]))
        const exp = payload.exp as number
        if (exp && Date.now() / 1000 < exp) {
          setAuthUser({ username: payload.sub })
          refreshHistory()
        } else {
          // Token expired — clear it
          localStorage.removeItem('medisys_jwt_token')
        }
      } catch {
        localStorage.removeItem('medisys_jwt_token')
      }
    }
  }, [refreshHistory])

  const onAuthSubmit = async () => {
    setError(null)
    if (!username.trim() || !password.trim()) {
      setError('Please enter username and password.')
      return
    }
    setAuthLoading(true)
    try {
      const res = authTab === 'login'
        ? await loginUser(username.trim(), password)
        : await registerUser(username.trim(), password)
      setAuthToken(res.access_token)
      setAuthUser(res.user)
      setPassword('')
      refreshHistory()
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Authentication failed')
    } finally {
      setAuthLoading(false)
    }
  }

  const onLogout = () => {
    clearAuthToken()
    setAuthUser(null)
    setHistory([])
    setPhase1(null)
    setResult(null)
    setEditedMeds([])
    setDispensed({})
    setDispensing({})
  }

  // Reset everything for a new scan
  const resetAll = () => {
    setError(null)
    setLoading(false)
    setConfirming(false)
    setResult(null)
    setPhase1(null)
    setEditedMeds([])
    setDispensed({})
    setDispensing({})
  }

  // Phase 1: Upload
  const onFile = async (file: File | null) => {
    if (!file) return
    resetAll()
    setLoading(true)
    try {
      const data = await uploadPrescription(file, preprocess)
      setPhase1(data)
      setEditedMeds(data.medicines.map(m => ({ ...m })))
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Upload failed')
    } finally {
      setLoading(false)
    }
  }

  // Phase 2: Confirm names
  const onConfirm = async () => {
    if (!phase1) return
    // Filter out empty medicine rows
    const nonEmpty = editedMeds.filter(m => m.name_raw.trim().length > 0)
    if (nonEmpty.length === 0) {
      setError('No medicines to process. Add at least one medicine name.')
      return
    }
    setError(null)
    setConfirming(true)
    setDispensed({})
    try {
      const data = await confirmPrescription(nonEmpty, phase1.raw_text, {
        preprocessing_applied: phase1.preprocessing_applied,
        extraction_note: phase1.extraction_note,
      })
      setResult(data)
      refreshHistory()
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Confirmation failed')
    } finally {
      setConfirming(false)
    }
  }

  // Phase 3: Dispense single item
  const onDispense = async (index: number, brand: string, quantity: number) => {
    setDispensing(prev => ({ ...prev, [index]: true }))
    try {
      const res = await dispenseMedicines([{ brand, quantity }])
      if (res.dispensed.length > 0) {
        setDispensed(prev => ({ ...prev, [index]: res.dispensed[0] }))
      }
    } catch (e) {
      setDispensed(prev => ({ ...prev, [index]: { brand, quantity, success: false, message: 'Dispense request failed.' } }))
    } finally {
      setDispensing(prev => ({ ...prev, [index]: false }))
    }
  }

  // Phase 3: Dispense ALL available items in one go
  const onDispenseAll = async () => {
    if (!result?.inventory) return
    setDispensingAll(true)

    const items: { index: number; brand: string; quantity: number }[] = []
    result.inventory.forEach((inv, i) => {
      if (inv.status === 'alternative_found' && inv.inventory_match && inv.dispense_quantity && !dispensed[i]) {
        items.push({ index: i, brand: inv.inventory_match, quantity: inv.dispense_quantity })
      }
    })

    if (items.length === 0) {
      setDispensingAll(false)
      return
    }

    try {
      const res = await dispenseMedicines(items.map(it => ({ brand: it.brand, quantity: it.quantity })))
      const newDispensed: Record<number, DispenseResult> = { ...dispensed }
      res.dispensed.forEach((d, idx) => {
        if (items[idx]) {
          newDispensed[items[idx].index] = d
        }
      })
      setDispensed(newDispensed)
    } catch {
      // Mark all attempted as failed
      const newDispensed: Record<number, DispenseResult> = { ...dispensed }
      items.forEach(it => {
        newDispensed[it.index] = { brand: it.brand, quantity: it.quantity, success: false, message: 'Batch dispense failed.' }
      })
      setDispensed(newDispensed)
    } finally {
      setDispensingAll(false)
    }
  }

  // Update medicine name inline
  const updateMedName = (index: number, newName: string) => {
    setEditedMeds(prev => {
      const copy = [...prev]
      copy[index] = {
        ...copy[index],
        name_raw: newName,
        pharmacist_edited: true,
      }
      return copy
    })
  }

  // Add a new empty medicine row
  const addMedicineRow = () => {
    setEditedMeds(prev => [...prev, { ...EMPTY_MED }])
  }

  // Delete a medicine row
  const deleteMedicineRow = (index: number) => {
    setEditedMeds(prev => prev.filter((_, i) => i !== index))
  }

  // Count dispensable items that haven't been dispensed yet
  const dispensableCount = result?.inventory?.filter(
    (inv, i) => inv.status === 'alternative_found' && inv.inventory_match && inv.dispense_quantity && !dispensed[i]
  ).length ?? 0

  const medRows =
    result?.medicines.map((m) => ({
      name: m.name_raw,
      line: m.line,
      ingredients: (m.ingredients ?? []).map((i) => i.name_raw).join('; '),
      dosages: (m.dosages ?? []).map((d) => `${d.value} ${d.unit}`).join('; '),
      frequency: (m.frequency_text ?? []).join('; '),
      schedule: m.schedule_1_0_1
        ? `${m.schedule_1_0_1.morning}-${m.schedule_1_0_1.noon}-${m.schedule_1_0_1.night}`
        : '',
      instructions: (m.instructions ?? []).join(' | '),
    })) ?? []

  return (
    <div className="app">
      <header className="header">
        <div className="brand">
          <span className="logo" aria-hidden />
          <div>
            <h1>MediSys</h1>
            <p className="tagline">Prescription reader &amp; drug safety checks</p>
          </div>
        </div>
        <div className={`status ${apiOk ? 'ok' : apiOk === false ? 'bad' : ''}`}>
          {apiOk === null && 'Checking API…'}
          {apiOk === true && '● API connected'}
          {apiOk === false && '✕ API offline — start backend on port 8000'}
        </div>
        {authUser && (
          <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
            {mainTab === 'scanner' ? (
              <button
                onClick={() => setMainTab('inventory')}
                style={{
                  padding: '9px 18px',
                  borderRadius: '8px',
                  border: '1.5px solid rgba(20,184,166,0.6)',
                  background: 'linear-gradient(135deg,rgba(20,184,166,0.22),rgba(13,148,136,0.18))',
                  color: '#5eead4',
                  fontWeight: 700,
                  cursor: 'pointer',
                  fontSize: '0.9rem',
                  letterSpacing: '0.01em',
                  boxShadow: '0 0 12px rgba(20,184,166,0.2)',
                  whiteSpace: 'nowrap',
                }}
              >
                📦 Inventory &rarr;
              </button>
            ) : (
              <button
                onClick={() => setMainTab('scanner')}
                style={{
                  padding: '9px 18px',
                  borderRadius: '8px',
                  border: '1.5px solid rgba(255,255,255,0.15)',
                  background: 'rgba(255,255,255,0.07)',
                  color: '#cbd5e1',
                  fontWeight: 700,
                  cursor: 'pointer',
                  fontSize: '0.9rem',
                  whiteSpace: 'nowrap',
                }}
              >
                &larr; Scanner
              </button>
            )}
          </div>
        )}
      </header>

      <main className="main">
        {!authUser && (
          <section className="panel auth-panel">
            <h2>{authTab === 'login' ? 'Sign in to MediSys' : 'Create your MediSys account'}</h2>
            <p className="hint">
              Use your account to access protected prescription endpoints.
            </p>
            <div className="auth-tabs">
              <button
                type="button"
                className={authTab === 'login' ? 'auth-tab active' : 'auth-tab'}
                onClick={() => setAuthTab('login')}
              >
                Login
              </button>
              <button
                type="button"
                className={authTab === 'register' ? 'auth-tab active' : 'auth-tab'}
                onClick={() => setAuthTab('register')}
              >
                Register
              </button>
            </div>
            <div className="auth-form">
              <label>
                Username
                <input
                  type="text"
                  value={username}
                  onChange={(e) => setUsername(e.target.value)}
                  placeholder="Enter username"
                />
              </label>
              <label>
                Password
                <input
                  type="password"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  placeholder="Minimum 8 characters"
                />
              </label>
              <button
                type="button"
                className="auth-submit"
                disabled={authLoading}
                onClick={onAuthSubmit}
              >
                {authLoading ? 'Please wait...' : authTab === 'login' ? 'Login' : 'Register'}
              </button>
            </div>
            {error && <div className="error-banner">{error}</div>}
          </section>
        )}



        {authUser && (
          <section className="panel user-panel">
            {/* Top row: welcome + logout */}
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '20px' }}>
              <div>
                <h2 style={{ margin: 0, fontSize: '1.1rem' }}>
                  👋 Welcome back, <span style={{ color: '#5eead4' }}>{authUser.username}</span>
                </h2>
                <p style={{ margin: '4px 0 0', color: '#64748b', fontSize: '0.82rem' }}>MediSys Pharmacy Platform</p>
              </div>
              <button type="button" className="logout-btn" onClick={onLogout}>
                Logout
              </button>
            </div>

            {/* Navigation cards */}
            <div style={{ display: 'flex', gap: '14px', flexWrap: 'wrap' }}>
              <button
                onClick={() => setMainTab('scanner')}
                style={{
                  flex: 1,
                  minWidth: '200px',
                  padding: '20px 24px',
                  borderRadius: '12px',
                  border: mainTab === 'scanner'
                    ? '2px solid rgba(94,234,212,0.7)'
                    : '1.5px solid rgba(255,255,255,0.1)',
                  background: mainTab === 'scanner'
                    ? 'linear-gradient(135deg,rgba(20,184,166,0.28),rgba(13,148,136,0.18))'
                    : 'rgba(255,255,255,0.04)',
                  color: mainTab === 'scanner' ? '#5eead4' : '#94a3b8',
                  fontWeight: 700,
                  cursor: 'pointer',
                  fontSize: '1rem',
                  textAlign: 'left',
                  transition: 'all 0.2s',
                  boxShadow: mainTab === 'scanner' ? '0 0 20px rgba(20,184,166,0.15)' : 'none',
                }}
              >
                <div style={{ fontSize: '1.6rem', marginBottom: '8px' }}>🔍</div>
                <div style={{ fontSize: '1rem', fontWeight: 700 }}>Prescription Scanner</div>
                <div style={{ fontSize: '0.78rem', marginTop: '4px', color: mainTab === 'scanner' ? 'rgba(94,234,212,0.75)' : '#475569' }}>
                  Upload, analyze &amp; dispense prescriptions
                </div>
              </button>

              <button
                onClick={() => setMainTab('inventory')}
                style={{
                  flex: 1,
                  minWidth: '200px',
                  padding: '20px 24px',
                  borderRadius: '12px',
                  border: mainTab === 'inventory'
                    ? '2px solid rgba(165,180,252,0.7)'
                    : '1.5px solid rgba(255,255,255,0.1)',
                  background: mainTab === 'inventory'
                    ? 'linear-gradient(135deg,rgba(99,102,241,0.28),rgba(79,70,229,0.18))'
                    : 'rgba(255,255,255,0.04)',
                  color: mainTab === 'inventory' ? '#a5b4fc' : '#94a3b8',
                  fontWeight: 700,
                  cursor: 'pointer',
                  fontSize: '1rem',
                  textAlign: 'left',
                  transition: 'all 0.2s',
                  boxShadow: mainTab === 'inventory' ? '0 0 20px rgba(99,102,241,0.15)' : 'none',
                }}
              >
                <div style={{ fontSize: '1.6rem', marginBottom: '8px' }}>📦</div>
                <div style={{ fontSize: '1rem', fontWeight: 700 }}>Inventory Manager</div>
                <div style={{ fontSize: '0.78rem', marginTop: '4px', color: mainTab === 'inventory' ? 'rgba(165,180,252,0.75)' : '#475569' }}>
                  Add, edit, delete &amp; track medicine stock
                </div>
              </button>
            </div>
          </section>
        )}

        {authUser && mainTab === 'inventory' && (
          <InventoryManager />
        )}

        {authUser && mainTab === 'scanner' && (
          <>
        <section className="panel upload-panel">
          <h2>Analyze prescription image</h2>
          <p className="hint">
            Upload a clear photo or scan. AI Vision extracts medicines for your review before processing.
          </p>
          <label className="preprocess">
            <input
              type="checkbox"
              checked={preprocess}
              onChange={(e) => setPreprocess(e.target.checked)}
            />
            Preprocess image (denoise, threshold, deskew)
          </label>
          <label className="dropzone">
            <input
              type="file"
              accept="image/*"
              disabled={loading}
              onChange={(e) => onFile(e.target.files?.[0] ?? null)}
            />
            {loading ? <span>Processing…</span> : <span>Drop an image here or click to browse</span>}
          </label>
          {error && <div className="error-banner">{error}</div>}
        </section>

        {/* ═══════════ PHASE 1: Review & Correct Names ═══════════ */}
        {phase1 && !result && (
          <section className="panel results">
            <div className="results-head">
              <h2>📋 Step 1: Review Extracted Medicines</h2>
            </div>
            {phase1.extraction_note && (
              <p className="info-note">{phase1.extraction_note}</p>
            )}
            <p className="hint" style={{ marginBottom: '12px' }}>
              Review the AI-extracted medicine names below. <strong>Click on any name to correct it</strong> if the OCR misread it.
              You can also <strong>add missed medicines</strong> or <strong>remove wrong entries</strong>.
              Once all names are correct, click <strong>"✅ Confirm & Process"</strong>.
            </p>

            <table className="med-table">
              <thead>
                <tr>
                  <th>Medicine Name (editable)</th>
                  <th>OCR Original</th>
                  <th>Correction Source</th>
                  <th>Dosages</th>
                  <th>Frequency</th>
                  <th>Confidence</th>
                  <th style={{ width: '40px' }}></th>
                </tr>
              </thead>
              <tbody>
                {editedMeds.map((m, i) => (
                  <tr key={i}>
                    <td>
                      <input
                        type="text"
                        value={m.name_raw}
                        onChange={(e) => updateMedName(i, e.target.value)}
                        placeholder="Enter medicine name..."
                        className="med-name-input"
                        style={{
                          width: '100%',
                          padding: '6px 10px',
                          border: m.pharmacist_edited ? '2px solid #f59e0b' : '1px solid #d1d5db',
                          borderRadius: '6px',
                          fontSize: '0.95em',
                          fontWeight: 600,
                          backgroundColor: m.pharmacist_edited ? '#fef3c7' : '#fff',
                          color: '#1f2937',
                        }}
                      />
                      {m.pharmacist_edited && (
                        <div style={{ fontSize: '0.75em', color: '#b45309', marginTop: '2px' }}>✏️ Edited by pharmacist</div>
                      )}
                    </td>
                    <td style={{ color: '#6b7280', fontSize: '0.9em' }}>
                      {m.name_ocr_original || m.name_raw}
                    </td>
                    <td>
                      {m.correction_source === 'dictionary' ? (
                        <span style={{ color: '#059669', fontSize: '0.85em' }}>🧠 Auto-learned</span>
                      ) : m.correction_source === 'fuzzy' ? (
                        <span style={{ color: '#2563eb', fontSize: '0.85em' }}>🔍 Fuzzy match</span>
                      ) : !m.name_ocr_original ? (
                        <span style={{ color: '#6b7280', fontSize: '0.85em' }}>— Direct OCR</span>
                      ) : (
                        <span style={{ color: '#8b5cf6', fontSize: '0.85em' }}>➕ Manual</span>
                      )}
                    </td>
                    <td>{(m.dosages ?? []).map((d) => `${d.value} ${d.unit}`).join(', ') || '—'}</td>
                    <td>{(m.frequency_text ?? []).join(', ') || '—'}</td>
                    <td>
                      <span style={{
                        padding: '2px 8px',
                        borderRadius: '12px',
                        fontSize: '0.8em',
                        fontWeight: 600,
                        backgroundColor: m.confidence === 'high' ? '#dcfce7' : m.confidence === 'medium' ? '#fef3c7' : '#fee2e2',
                        color: m.confidence === 'high' ? '#166534' : m.confidence === 'medium' ? '#92400e' : '#991b1b',
                      }}>
                        {m.confidence || 'unknown'}
                      </span>
                    </td>
                    <td>
                      <button
                        type="button"
                        onClick={() => deleteMedicineRow(i)}
                        title="Remove this medicine"
                        style={{
                          background: 'none',
                          border: 'none',
                          cursor: 'pointer',
                          fontSize: '1.1em',
                          padding: '4px',
                          opacity: 0.6,
                          color: '#ef4444',
                        }}
                      >
                        ❌
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>

            <div style={{ marginTop: '12px', display: 'flex', gap: '12px', alignItems: 'center', flexWrap: 'wrap' }}>
              <button
                type="button"
                onClick={addMedicineRow}
                style={{
                  padding: '8px 16px',
                  fontSize: '0.9em',
                  fontWeight: 600,
                  backgroundColor: 'rgba(99, 102, 241, 0.15)',
                  color: '#a5b4fc',
                  border: '1px solid rgba(99, 102, 241, 0.3)',
                  borderRadius: '8px',
                  cursor: 'pointer',
                }}
              >
                ➕ Add Medicine
              </button>
              <button
                type="button"
                onClick={onConfirm}
                disabled={confirming || editedMeds.length === 0}
                style={{
                  padding: '10px 24px',
                  fontSize: '1em',
                  fontWeight: 700,
                  backgroundColor: '#059669',
                  color: '#fff',
                  border: 'none',
                  borderRadius: '8px',
                  cursor: confirming ? 'wait' : 'pointer',
                  opacity: confirming || editedMeds.length === 0 ? 0.7 : 1,
                }}
              >
                {confirming ? '⏳ Processing...' : '✅ Confirm & Process'}
              </button>
              <span style={{ color: '#6b7280', fontSize: '0.85em' }}>
                This will run validation, safety checks, and inventory lookup.
              </span>
            </div>

            <h3 style={{ marginTop: '20px' }}>Raw OCR text</h3>
            <pre className="ocr-text">{phase1.raw_text || '(empty)'}</pre>
          </section>
        )}

        {/* ═══════════ PHASE 2+3: Full Results + Dispense ═══════════ */}
        {result && (
          <section className="panel results">
            {result.extraction_note && (
              <p className="info-note">{result.extraction_note}</p>
            )}
            <div className="results-head">
              <h2>📊 Step 2: Results & Inventory</h2>
              <div className="actions">
                <button type="button" onClick={resetAll} style={{ backgroundColor: 'rgba(139, 92, 246, 0.15)', color: '#c4b5fd', borderColor: 'rgba(139, 92, 246, 0.3)' }}>
                  📷 Scan Another
                </button>
                <button type="button" onClick={() => downloadJson(result, 'prescription_result.json')}>
                  Download JSON
                </button>
                <button type="button" onClick={() => downloadCsv(medRows)} disabled={!medRows.length}>
                  Download CSV
                </button>
              </div>
            </div>

            {result.validation?.openfda_note && (
              <p className="fda-note">
                {result.validation.openfda_note}
              </p>
            )}

            {result.safety_alerts.length > 0 && (
              <div className="alerts" role="alert">
                <h3>Safety alerts</h3>
                <ul>
                  {result.safety_alerts.map((a, i) => (
                    <li key={i} className={severityClass(a.severity)}>
                      <strong>{a.type}</strong> — {a.detail}
                    </li>
                  ))}
                </ul>
              </div>
            )}

            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: '8px' }}>
              <h3 style={{ margin: 0 }}>Medicines (prescription items only)</h3>
              {dispensableCount > 0 && (
                <button
                  type="button"
                  onClick={onDispenseAll}
                  disabled={dispensingAll}
                  style={{
                    padding: '8px 18px',
                    fontSize: '0.85em',
                    fontWeight: 700,
                    backgroundColor: '#7c3aed',
                    color: '#fff',
                    border: 'none',
                    borderRadius: '6px',
                    cursor: dispensingAll ? 'wait' : 'pointer',
                    opacity: dispensingAll ? 0.6 : 1,
                  }}
                >
                  {dispensingAll ? '⏳ Dispensing...' : `💊 Dispense All (${dispensableCount})`}
                </button>
              )}
            </div>
            {result.medicines.length === 0 ? (
              <p className="muted">
                No numbered prescription items found.
              </p>
            ) : (
              <table className="med-table">
                <thead>
                  <tr>
                    <th>Product & Validation</th>
                    <th>Ingredients</th>
                    <th>Dosages</th>
                    <th>Frequency</th>
                    <th>Pharmacy Inventory</th>
                    <th>Dispense</th>
                  </tr>
                </thead>
                <tbody>
                  {result.medicines.map((m, i) => {
                    const v = result.validation?.drugs?.find(d => d.input === m.name_raw);
                    const inv = result.inventory?.find(d => d.input === m.name_raw);
                    const disp = dispensed[i];
                    const isDispensing = dispensing[i];
                    return (
                      <tr key={i}>
                        <td>
                          <strong>{m.name_raw}</strong>
                          {m.name_ocr_original && m.name_ocr_original !== m.name_raw && (
                            <div style={{ fontSize: '0.75em', color: '#9ca3af' }}>OCR raw: {m.name_ocr_original}</div>
                          )}
                          {v && (
                            <div className={`status-badge ${v.status}`} style={{ fontSize: '0.85em', marginTop: '4px' }}>
                              {v.status === 'verified_candidate' ? '✅ Verified' :
                                v.status === 'unverified' ? '⚠️ Unverified' : '➖ Skipped'}
                              {v.openfda?.generic_name && (
                                <div className="generic-name" style={{ color: '#666' }}>({v.openfda.generic_name})</div>
                              )}
                            </div>
                          )}
                        </td>
                        <td>
                          {(m.ingredients ?? []).length
                            ? (m.ingredients ?? []).map((ing) => ing.name_raw).join(', ')
                            : '—'}
                        </td>
                        <td>{(m.dosages ?? []).map((d) => `${d.value} ${d.unit}`).join(', ') || '—'}</td>
                        <td>
                          {(m.frequency_text ?? []).join(', ') || '—'}
                          <div style={{ fontSize: '0.8em', color: '#666', marginTop: '4px' }}>
                            {m.schedule_1_0_1
                              ? `(${m.schedule_1_0_1.morning}-${m.schedule_1_0_1.noon}-${m.schedule_1_0_1.night})`
                              : ''}
                          </div>
                        </td>

                        {/* INVENTORY SECTION — BUG 3 FIX: handles no_inventory_data */}
                        <td className="cell-instructions">
                          {inv ? (
                            <div style={{ backgroundColor: '#f0f9ff', padding: '8px', borderRadius: '4px', border: '1px solid #bae6fd' }}>
                              {inv.status === 'alternative_found' ? (
                                <div>
                                  <div style={{ color: '#0369a1', fontWeight: 600 }}>📦 {inv.inventory_match}</div>
                                  <div style={{ fontSize: '0.9em', marginTop: '4px' }}>📝 <i>{inv.dispensing_instruction}</i></div>
                                  <div style={{ fontSize: '0.85em', color: '#0c4a6e', marginTop: '4px' }}>📍 {inv.location}</div>
                                  <div style={{ fontSize: '0.85em', color: '#6b7280', marginTop: '2px' }}>Qty: {inv.dispense_quantity} units</div>
                                </div>
                              ) : inv.status === 'alternative_suggested' ? (
                                <div>
                                  <div style={{ color: '#b45309', fontWeight: 600 }}>⚠️ Out of Stock — Alternatives</div>
                                  <div style={{ fontSize: '0.85em', color: '#92400e', marginTop: '2px' }}>{inv.message}</div>
                                  {inv.alternatives?.map((alt, ai) => (
                                    <div key={ai} style={{ backgroundColor: '#fef3c7', padding: '6px', borderRadius: '4px', marginTop: '6px', border: '1px solid #fcd34d' }}>
                                      <div style={{ fontWeight: 600, color: '#92400e' }}>💊 {alt.generic_name}</div>
                                      <div style={{ fontSize: '0.85em', color: '#78350f', marginTop: '2px' }}>💡 {alt.reason}</div>
                                      {alt.available_brands?.map((b, bi) => (
                                        <div key={bi} style={{ fontSize: '0.85em', marginTop: '4px', paddingLeft: '8px', borderLeft: '2px solid #f59e0b' }}>
                                          📦 {b.brand} ({b.strength_mg}mg {b.form}) — Stock: {b.stock_count}
                                          <br />📍 {b.location}
                                        </div>
                                      ))}
                                    </div>
                                  ))}
                                </div>
                              ) : inv.status === 'out_of_stock' ? (
                                <div style={{ color: '#b91c1c', fontWeight: 600 }}>❌ Out of Stock — No Alternatives</div>
                              ) : inv.status === 'no_inventory_data' ? (
                                <div>
                                  <div style={{ color: '#64748b', fontWeight: 600 }}>⚠️ No Inventory Data</div>
                                  {inv.message && <div style={{ fontSize: '0.82em', color: '#94a3b8', marginTop: '2px' }}>{inv.message}</div>}
                                </div>
                              ) : inv.status === 'error' ? (
                                <div style={{ color: '#dc2626', fontWeight: 600 }}>⚠️ Lookup Error</div>
                              ) : (
                                <div style={{ color: '#64748b' }}>➖ Unknown Status</div>
                              )}
                            </div>
                          ) : '—'}
                        </td>

                        {/* DISPENSE BUTTON */}
                        <td>
                          {inv && inv.status === 'alternative_found' && inv.inventory_match && inv.dispense_quantity ? (
                            disp ? (
                              <div style={{
                                padding: '6px 10px',
                                borderRadius: '6px',
                                fontSize: '0.85em',
                                fontWeight: 600,
                                backgroundColor: disp.success ? '#dcfce7' : '#fee2e2',
                                color: disp.success ? '#166534' : '#991b1b',
                              }}>
                                {disp.success ? `✅ Dispensed ${disp.quantity}` : `❌ ${disp.message}`}
                              </div>
                            ) : (
                              <button
                                type="button"
                                disabled={isDispensing}
                                onClick={() => onDispense(i, inv.inventory_match!, inv.dispense_quantity!)}
                                style={{
                                  padding: '8px 16px',
                                  fontSize: '0.85em',
                                  fontWeight: 700,
                                  backgroundColor: '#2563eb',
                                  color: '#fff',
                                  border: 'none',
                                  borderRadius: '6px',
                                  cursor: isDispensing ? 'wait' : 'pointer',
                                  opacity: isDispensing ? 0.6 : 1,
                                }}
                              >
                                {isDispensing ? '⏳...' : `💊 Dispense ${inv.dispense_quantity}`}
                              </button>
                            )
                          ) : (
                            <span style={{ color: '#9ca3af', fontSize: '0.85em' }}>—</span>
                          )}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            )}

            <h3>Raw OCR text</h3>
            <p className="muted small">
              Full text from the image.
            </p>
            <pre className="ocr-text">{result.raw_text || '(empty)'}</pre>

            <details className="json-details">
              <summary>Full structured JSON</summary>
              <pre>{JSON.stringify(result, null, 2)}</pre>
            </details>

            {result.preprocessing_applied.length > 0 && (
              <p className="muted small">Preprocessing: {result.preprocessing_applied.join(', ')}</p>
            )}
          </section>
        )}

        <section className="panel history">
          <h2>Recent uploads</h2>
          {history.length === 0 ? (
            <p className="muted">No saved runs yet.</p>
          ) : (
            <ul className="history-list">
              {history.map((h) => (
                <li key={h.id}>
                  <button
                    type="button"
                    className="linkish"
                    onClick={() => setResult(h.result)}
                  >
                    #{h.id} — {h.filename}
                  </button>
                  <span className="muted small">{new Date(h.created_at).toLocaleString()}</span>
                </li>
              ))}
            </ul>
          )}
        </section>
          </>
        )}
      </main>

      <footer className="footer">
        <span>MediSys@2026</span>
      </footer>
    </div>
  )
}

export default App
