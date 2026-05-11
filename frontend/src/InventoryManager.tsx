import { useState, useEffect } from 'react'
import {
  getInventory,
  addInventoryItem,
  updateInventoryItem,
  deleteInventoryItem,
  getInventorySummary,
} from './api'
import type { InventoryItem, InventorySummary } from './types'

const FORM_DEFAULTS: Partial<InventoryItem> = {
  brand: '',
  generic: '',
  strength_mg: '',
  form: 'Tablet',
  stock_count: 0,
  location: '',
}

// ─── Styles ──────────────────────────────────────────────────────────────────
const card: React.CSSProperties = {
  flex: 1,
  minWidth: '180px',
  background: 'rgba(255,255,255,0.04)',
  border: '1px solid rgba(255,255,255,0.1)',
  borderRadius: '12px',
  padding: '18px 20px',
}

const labelSt: React.CSSProperties = {
  display: 'flex',
  flexDirection: 'column',
  gap: '6px',
  fontSize: '0.85rem',
  color: '#cbd5e1',
}

const inputSt: React.CSSProperties = {
  padding: '8px 10px',
  borderRadius: '7px',
  border: '1px solid rgba(255,255,255,0.14)',
  background: 'rgba(0,0,0,0.35)',
  color: '#e2e8f0',
  fontSize: '0.9rem',
  outline: 'none',
}

const btnPrimary: React.CSSProperties = {
  padding: '9px 20px',
  borderRadius: '8px',
  border: 'none',
  background: 'linear-gradient(135deg,#14b8a6,#0d9488)',
  color: '#fff',
  fontWeight: 700,
  cursor: 'pointer',
  fontSize: '0.9rem',
}

const btnDanger: React.CSSProperties = {
  padding: '9px 20px',
  borderRadius: '8px',
  border: '1px solid rgba(239,68,68,0.45)',
  background: 'rgba(239,68,68,0.14)',
  color: '#fecaca',
  fontWeight: 700,
  cursor: 'pointer',
  fontSize: '0.9rem',
}

const btnSecondary: React.CSSProperties = {
  padding: '9px 20px',
  borderRadius: '8px',
  border: '1px solid rgba(255,255,255,0.14)',
  background: 'rgba(255,255,255,0.06)',
  color: '#cbd5e1',
  fontWeight: 600,
  cursor: 'pointer',
  fontSize: '0.9rem',
}

const overlay: React.CSSProperties = {
  position: 'fixed',
  inset: 0,
  zIndex: 1000,
  background: 'rgba(0,0,0,0.65)',
  display: 'flex',
  alignItems: 'center',
  justifyContent: 'center',
  backdropFilter: 'blur(4px)',
}

const modal: React.CSSProperties = {
  background: 'linear-gradient(160deg,#0f1a2e,#162237)',
  border: '1px solid rgba(255,255,255,0.12)',
  borderRadius: '18px',
  padding: '32px 36px',
  width: '100%',
  maxWidth: '580px',
  boxShadow: '0 24px 60px rgba(0,0,0,0.7)',
}

// ─── Component ────────────────────────────────────────────────────────────────
export default function InventoryManager() {
  const [inventory, setInventory] = useState<InventoryItem[]>([])
  const [summary, setSummary] = useState<InventorySummary | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)

  // Modal state
  const [modalOpen, setModalOpen] = useState(false)
  const [isAdding, setIsAdding] = useState(false)
  const [editingId, setEditingId] = useState<string | null>(null)
  const [form, setForm] = useState<Partial<InventoryItem>>({ ...FORM_DEFAULTS })
  const [formError, setFormError] = useState<string | null>(null)

  // ─── Data fetch ─────────────────────────────────────────────────────────────
  const reload = async () => {
    try {
      setLoading(true)
      const [inv, sum] = await Promise.all([getInventory(), getInventorySummary()])
      setInventory(inv)
      setSummary(sum)
      setError(null)
    } catch (e: any) {
      setError(e.message ?? 'Failed to load inventory')
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => { reload() }, [])

  // ─── Modal helpers ──────────────────────────────────────────────────────────
  const openAdd = () => {
    setForm({ ...FORM_DEFAULTS })
    setIsAdding(true)
    setEditingId(null)
    setFormError(null)
    setModalOpen(true)
  }

  const openEdit = (item: InventoryItem) => {
    setForm({ ...item })
    setIsAdding(false)
    setEditingId(item.id!)
    setFormError(null)
    setModalOpen(true)
  }

  const closeModal = () => {
    setModalOpen(false)
    setFormError(null)
  }

  const setField = (field: keyof InventoryItem, value: string | number) =>
    setForm(prev => ({ ...prev, [field]: value }))

  // ─── Save ───────────────────────────────────────────────────────────────────
  const handleSave = async () => {
    if (!form.brand?.trim()) { setFormError('Brand name is required.'); return }
    if (!form.generic?.trim()) { setFormError('Generic name is required.'); return }
    setSaving(true)
    setFormError(null)
    try {
      if (isAdding) {
        await addInventoryItem(form as InventoryItem)
      } else if (editingId) {
        await updateInventoryItem(editingId, form)
      }
      closeModal()
      await reload()
    } catch (e: any) {
      setFormError(e.message ?? 'Save failed')
    } finally {
      setSaving(false)
    }
  }

  // ─── Delete ─────────────────────────────────────────────────────────────────
  const handleDelete = async (item: InventoryItem) => {
    if (!window.confirm(`Delete "${item.brand}" from inventory?`)) return
    try {
      await deleteInventoryItem(item.id!)
      await reload()
    } catch (e: any) {
      alert(e.message ?? 'Delete failed')
    }
  }

  // ─── Render ─────────────────────────────────────────────────────────────────
  return (
    <div className="panel inventory-manager" style={{ maxWidth: '100%' }}>
      {/* ── Header ── */}
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '24px', flexWrap: 'wrap', gap: '12px' }}>
        <div>
          <h2 style={{ margin: 0, fontSize: '1.3rem', fontWeight: 700 }}>📦 Pharmacy Inventory</h2>
          <p style={{ margin: '4px 0 0', color: '#94a3b8', fontSize: '0.85rem' }}>Manage your personal stock — CRUD operations are per-user.</p>
        </div>
        <button onClick={openAdd} style={btnPrimary}>
          ＋ Add New Item
        </button>
      </div>

      {/* ── Summary Report ── */}
      {summary && (
        <div style={{ marginBottom: '28px' }}>
          <h3 style={{ margin: '0 0 12px', fontSize: '0.92rem', color: '#94a3b8', textTransform: 'uppercase', letterSpacing: '0.06em', fontWeight: 600 }}>
            📊 Most Dispensed Medicine
          </h3>
          <div style={{ display: 'flex', gap: '14px', flexWrap: 'wrap' }}>
            {/* Week */}
            <div style={{ ...card, borderTop: '3px solid #14b8a6' }}>
              <div style={{ fontSize: '0.78rem', color: '#64748b', fontWeight: 600, textTransform: 'uppercase', letterSpacing: '0.06em', marginBottom: '10px' }}>
                This Week
              </div>
              {summary.week ? (
                <>
                  <div style={{ fontWeight: 700, fontSize: '1.05rem', color: '#e2e8f0' }}>{summary.week.brand}</div>
                  <div style={{ marginTop: '6px', display: 'inline-block', padding: '3px 10px', borderRadius: '999px', background: 'rgba(20,184,166,0.18)', color: '#5eead4', fontSize: '0.82rem', fontWeight: 700 }}>
                    {summary.week.quantity} units
                  </div>
                </>
              ) : (
                <div style={{ color: '#475569', fontSize: '0.88rem', marginTop: '8px' }}>No dispenses yet</div>
              )}
            </div>

            {/* Month */}
            <div style={{ ...card, borderTop: '3px solid #818cf8' }}>
              <div style={{ fontSize: '0.78rem', color: '#64748b', fontWeight: 600, textTransform: 'uppercase', letterSpacing: '0.06em', marginBottom: '10px' }}>
                This Month
              </div>
              {summary.month ? (
                <>
                  <div style={{ fontWeight: 700, fontSize: '1.05rem', color: '#e2e8f0' }}>{summary.month.brand}</div>
                  <div style={{ marginTop: '6px', display: 'inline-block', padding: '3px 10px', borderRadius: '999px', background: 'rgba(129,140,248,0.18)', color: '#a5b4fc', fontSize: '0.82rem', fontWeight: 700 }}>
                    {summary.month.quantity} units
                  </div>
                </>
              ) : (
                <div style={{ color: '#475569', fontSize: '0.88rem', marginTop: '8px' }}>No dispenses yet</div>
              )}
            </div>

            {/* Year */}
            <div style={{ ...card, borderTop: '3px solid #fb923c' }}>
              <div style={{ fontSize: '0.78rem', color: '#64748b', fontWeight: 600, textTransform: 'uppercase', letterSpacing: '0.06em', marginBottom: '10px' }}>
                This Year
              </div>
              {summary.year ? (
                <>
                  <div style={{ fontWeight: 700, fontSize: '1.05rem', color: '#e2e8f0' }}>{summary.year.brand}</div>
                  <div style={{ marginTop: '6px', display: 'inline-block', padding: '3px 10px', borderRadius: '999px', background: 'rgba(251,146,60,0.18)', color: '#fdba74', fontSize: '0.82rem', fontWeight: 700 }}>
                    {summary.year.quantity} units
                  </div>
                </>
              ) : (
                <div style={{ color: '#475569', fontSize: '0.88rem', marginTop: '8px' }}>No dispenses yet</div>
              )}
            </div>
          </div>
        </div>
      )}

      {/* ── Loading / Error ── */}
      {loading && <div style={{ color: '#94a3b8', padding: '24px 0', textAlign: 'center' }}>Loading inventory…</div>}
      {error && <div className="error-banner">{error}</div>}

      {/* ── Table ── */}
      {!loading && inventory.length === 0 && (
        <div style={{ textAlign: 'center', padding: '48px 0', color: '#475569' }}>
          <div style={{ fontSize: '2rem', marginBottom: '12px' }}>💊</div>
          <div style={{ fontWeight: 600 }}>Your inventory is empty</div>
          <div style={{ fontSize: '0.85rem', marginTop: '6px' }}>Click "Add New Item" to get started.</div>
        </div>
      )}

      {!loading && inventory.length > 0 && (
        <div style={{ overflowX: 'auto' }}>
          <table className="med-table" style={{ width: '100%', minWidth: '640px' }}>
            <thead>
              <tr style={{ borderBottom: '1px solid rgba(255,255,255,0.1)' }}>
                <th style={{ padding: '10px 12px', color: '#94a3b8', fontWeight: 600, fontSize: '0.8rem', textTransform: 'uppercase', letterSpacing: '0.05em' }}>Brand</th>
                <th style={{ padding: '10px 12px', color: '#94a3b8', fontWeight: 600, fontSize: '0.8rem', textTransform: 'uppercase', letterSpacing: '0.05em' }}>Generic</th>
                <th style={{ padding: '10px 12px', color: '#94a3b8', fontWeight: 600, fontSize: '0.8rem', textTransform: 'uppercase', letterSpacing: '0.05em' }}>Strength</th>
                <th style={{ padding: '10px 12px', color: '#94a3b8', fontWeight: 600, fontSize: '0.8rem', textTransform: 'uppercase', letterSpacing: '0.05em' }}>Form</th>
                <th style={{ padding: '10px 12px', color: '#94a3b8', fontWeight: 600, fontSize: '0.8rem', textTransform: 'uppercase', letterSpacing: '0.05em' }}>Stock</th>
                <th style={{ padding: '10px 12px', color: '#94a3b8', fontWeight: 600, fontSize: '0.8rem', textTransform: 'uppercase', letterSpacing: '0.05em' }}>Location</th>
                <th style={{ padding: '10px 12px', color: '#94a3b8', fontWeight: 600, fontSize: '0.8rem', textTransform: 'uppercase', letterSpacing: '0.05em' }}>Actions</th>
              </tr>
            </thead>
            <tbody>
              {inventory.map(item => (
                <tr
                  key={item.id}
                  style={{ borderBottom: '1px solid rgba(255,255,255,0.05)', transition: 'background 0.15s' }}
                  onMouseEnter={e => (e.currentTarget.style.background = 'rgba(255,255,255,0.03)')}
                  onMouseLeave={e => (e.currentTarget.style.background = 'transparent')}
                >
                  <td style={{ padding: '13px 12px', fontWeight: 700, color: '#e2e8f0' }}>{item.brand}</td>
                  <td style={{ padding: '13px 12px', color: '#94a3b8' }}>{item.generic}</td>
                  <td style={{ padding: '13px 12px', color: '#cbd5e1' }}>{item.strength_mg} mg</td>
                  <td style={{ padding: '13px 12px', color: '#cbd5e1' }}>{item.form}</td>
                  <td style={{ padding: '13px 12px' }}>
                    <span style={{
                      padding: '4px 12px',
                      borderRadius: '999px',
                      fontWeight: 700,
                      fontSize: '0.82rem',
                      background: item.stock_count > 0 ? 'rgba(20,184,166,0.18)' : 'rgba(239,68,68,0.18)',
                      color: item.stock_count > 0 ? '#5eead4' : '#fca5a5',
                    }}>
                      {item.stock_count}
                    </span>
                  </td>
                  <td style={{ padding: '13px 12px', color: '#64748b', fontSize: '0.88rem' }}>{item.location}</td>
                  <td style={{ padding: '13px 12px' }}>
                    <div style={{ display: 'flex', gap: '8px' }}>
                      <button
                        onClick={() => openEdit(item)}
                        style={{
                          padding: '6px 14px',
                          borderRadius: '6px',
                          border: '1px solid rgba(99,102,241,0.45)',
                          background: 'rgba(99,102,241,0.14)',
                          color: '#a5b4fc',
                          fontWeight: 600,
                          cursor: 'pointer',
                          fontSize: '0.82rem',
                        }}
                      >
                        ✏️ Edit
                      </button>
                      <button
                        onClick={() => handleDelete(item)}
                        style={{
                          padding: '6px 14px',
                          borderRadius: '6px',
                          border: '1px solid rgba(239,68,68,0.35)',
                          background: 'rgba(239,68,68,0.1)',
                          color: '#fca5a5',
                          fontWeight: 600,
                          cursor: 'pointer',
                          fontSize: '0.82rem',
                        }}
                      >
                        🗑 Delete
                      </button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {/* ── Add / Edit Modal ── */}
      {modalOpen && (
        <div style={overlay} onClick={e => { if (e.target === e.currentTarget) closeModal() }}>
          <div style={modal}>
            <h3 style={{ margin: '0 0 6px', fontSize: '1.15rem', fontWeight: 700, color: '#e2e8f0' }}>
              {isAdding ? '➕ Add Inventory Item' : '✏️ Edit Inventory Item'}
            </h3>
            <p style={{ margin: '0 0 24px', fontSize: '0.85rem', color: '#64748b' }}>
              {isAdding ? 'Fill in the details for the new stock item.' : 'Update the fields and save.'}
            </p>

            <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '14px', marginBottom: '20px' }}>
              <label style={labelSt}>
                Brand Name *
                <input style={inputSt} value={form.brand ?? ''} onChange={e => setField('brand', e.target.value)} placeholder="e.g. Crocin" />
              </label>
              <label style={labelSt}>
                Generic Name *
                <input style={inputSt} value={form.generic ?? ''} onChange={e => setField('generic', e.target.value)} placeholder="e.g. Paracetamol" />
              </label>
              <label style={labelSt}>
                Strength
                <input style={inputSt} value={form.strength_mg ?? ''} onChange={e => setField('strength_mg', e.target.value)} placeholder="e.g. 500" />
              </label>
              <label style={labelSt}>
                Form
                <select
                  style={{ ...inputSt, cursor: 'pointer' }}
                  value={form.form ?? 'Tablet'}
                  onChange={e => setField('form', e.target.value)}
                >
                  {['Tablet', 'Capsule', 'Syrup', 'Injection', 'Cream', 'Drops', 'Inhaler', 'Patch', 'Other'].map(f => (
                    <option key={f} value={f} style={{ background: '#1e293b' }}>{f}</option>
                  ))}
                </select>
              </label>
              <label style={labelSt}>
                Stock Count
                <input
                  style={inputSt}
                  type="number"
                  min={0}
                  value={form.stock_count ?? 0}
                  onChange={e => setField('stock_count', parseInt(e.target.value) || 0)}
                />
              </label>
              <label style={labelSt}>
                Location (Rack/Shelf)
                <input style={inputSt} value={form.location ?? ''} onChange={e => setField('location', e.target.value)} placeholder="e.g. Rack A-3" />
              </label>
            </div>

            {formError && (
              <div style={{ marginBottom: '16px', padding: '10px 14px', borderRadius: '8px', background: 'rgba(239,68,68,0.15)', border: '1px solid rgba(239,68,68,0.35)', color: '#fecaca', fontSize: '0.88rem' }}>
                {formError}
              </div>
            )}

            <div style={{ display: 'flex', gap: '10px', justifyContent: 'flex-end' }}>
              <button onClick={closeModal} style={btnSecondary} disabled={saving}>Cancel</button>
              <button onClick={handleSave} style={{ ...btnPrimary, opacity: saving ? 0.6 : 1, cursor: saving ? 'wait' : 'pointer' }} disabled={saving}>
                {saving ? '⏳ Saving…' : '✅ Save'}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
