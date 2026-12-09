import { useEffect, useState } from 'react'

// small helper for calling the backend
async function api(path, options) {
  const response = await fetch('/api' + path, options)
  if (!response.ok) throw new Error(`${response.status}: ${await response.text()}`)
  if (response.status === 204) return null  // nothing to read
  return response.json()
}

// nicer names for the database fields
const LABELS = {
  invoice_number: 'Invoice number', invoice_date: 'Date', supplier_name: 'Supplier', customer_name: 'Customer',
  subtotal: 'Subtotal', tax: 'Tax', total: 'Total', currency: 'Currency',
}

// 1234.5 -> "1,234.50"
function money(value) {
  if (value == null) return null
  return Number(value).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })
}

// "needs_review" -> "needs review"
function StatusPill({ status }) {
  return <span className={'pill ' + status}>{status.replaceAll('_', ' ')}</span>
}

// which method read the invoice: rules / gemini / spreadsheet
function MethodPill({ method }) {
  let kind = 'sheet'
  if (method.includes('gemini')) kind = 'gemini'
  else if (method === 'rules') kind = 'rules'
  return <span className={'pill ' + kind}>{method}</span>
}

export default function App() {
  const [tab, setTab] = useState('documents')
  const [aiMode, setAiMode] = useState('')

  useEffect(() => {
    api('/health').then(health => setAiMode(health.ai))
  }, [])  // only once

  const tabs = { documents: 'Documents', review: 'Review', search: 'Search', cross: 'Cross-check', dashboard: 'Dashboard' }

  return (
    <>
      <div className="topbar">
        <div className="topbar-inner">
          <div className="brand">
            <div className="logo">✓</div>
            <div>
              <h1>JachAI One</h1>
              <p>Reads invoices, checks them, flags what needs a human</p>
            </div>
            <span className="ai-badge">AI: {aiMode}</span>
          </div>
          <nav>
            {Object.entries(tabs).map(([key, label]) => (
              <button key={key} className={tab === key ? 'active' : ''} onClick={() => setTab(key)}>
                {label}
              </button>
            ))}
          </nav>
        </div>
      </div>

      <div className="page">
        {tab === 'documents' && <Documents />}
        {tab === 'review' && <Review />}
        {tab === 'search' && <Search />}
        {tab === 'cross' && <CrossCheck />}
        {tab === 'dashboard' && <Dashboard />}
      </div>
    </>
  )
}

// ----- documents tab -----
function Documents() {
  const [documents, setDocuments] = useState([])
  const [message, setMessage] = useState('')
  const [openId, setOpenId] = useState(null)  // opened document
  const [dragging, setDragging] = useState(false)  // a file is being dragged over the box

  function loadDocuments() {
    api('/documents').then(setDocuments)
  }

  // refresh every 2s so the status updates by itself
  useEffect(() => {
    loadDocuments()
    const timer = setInterval(loadDocuments, 2000)
    return () => clearInterval(timer)  // stop when leaving the tab
  }, [])

  async function upload(fileList) {
    const form = new FormData()
    for (const file of fileList) form.append('files', file)
    setMessage('Uploading...')
    const result = await api('/documents', { method: 'POST', body: form })
    const rejected = result.documents.filter(d => !d.accepted)
    let text = `${result.documents.length - rejected.length} file(s) queued.`
    for (const r of rejected) text += ` Rejected ${r.filename}: ${r.error}.`
    setMessage(text)
    loadDocuments()
  }

  if (openId) {
    return <DocumentDetail id={openId} onClose={() => { setOpenId(null); loadDocuments() }} />
  }

  return (
    <section>
      <label className={'dropzone' + (dragging ? ' dragging' : '')}
             onDragOver={e => { e.preventDefault(); setDragging(true) }}
             onDragLeave={() => setDragging(false)}
             onDrop={e => { e.preventDefault(); setDragging(false); upload(e.dataTransfer.files) }}>
        <span className="icon">⇪</span>
        <b>Drop invoices here</b> or click to choose files
        <br />PDF, JPG, PNG, TIFF, XLSX, XLS, CSV · up to 50 MB each
        <input type="file" multiple hidden onChange={e => upload(e.target.files)} />
      </label>
      {message && <p className="message">{message}</p>}

      {documents.length === 0 ? (
        <p className="empty">No documents yet. Upload a few invoices to start.</p>
      ) : (
        <table>
          <thead>
            <tr><th>File</th><th>Status</th><th className="num">Pages</th><th className="num">Invoices</th>
                <th className="num">Time</th><th>Problem</th></tr>
          </thead>
          <tbody>
            {documents.map(doc => (
              <tr key={doc.id} className="clickable" onClick={() => setOpenId(doc.id)}>
                <td className="filename">{doc.filename}</td>
                <td><StatusPill status={doc.status} /></td>
                <td className="num">{doc.page_count ?? ''}</td>
                <td className="num">{doc.invoice_count}</td>
                <td className="num">{doc.processing_ms != null ? (doc.processing_ms / 1000).toFixed(1) + ' s' : ''}</td>
                <td className="error">{doc.error ?? ''}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  )
}

function DocumentDetail({ id, onClose }) {
  const [doc, setDoc] = useState(null)

  useEffect(() => { api('/documents/' + id).then(setDoc) }, [id])

  async function reprocess() {
    await api(`/documents/${id}/reprocess`, { method: 'POST' })
    onClose()
  }

  async function remove() {
    if (!confirm('Delete this document and everything extracted from it?')) return
    await api('/documents/' + id, { method: 'DELETE' })
    onClose()
  }

  if (!doc) return <section><p className="empty">Loading...</p></section>

  return (
    <section>
      <div className="toolbar">
        <button onClick={onClose}>← Back</button>
        <h2>{doc.filename}</h2>
        <StatusPill status={doc.status} />
        <span className="spacer" />
        <a className="button" href={`/api/documents/${id}/file`} target="_blank">Original file</a>
        <button onClick={reprocess}>Reprocess</button>
        <button className="danger" onClick={remove}>Delete</button>
      </div>
      {/* failed = red; otherwise it's a note, e.g. "no invoices found" */}
      {doc.error && <p className={doc.status === 'failed' ? 'notice bad' : 'notice'}>{doc.error}</p>}

      <h3>Extracted invoices ({doc.invoices.length})</h3>
      {doc.invoices.length === 0 && ['completed', 'needs_review'].includes(doc.status) && (
        <p className="hint">No invoices were extracted from this file.</p>
      )}
      {doc.invoices.map(invoice => <InvoiceCard key={invoice.id} invoice={invoice} />)}

      {/* spreadsheets have rows, not pages */}
      <h3>{doc.pages[0]?.method === 'table' ? 'Rows read from the spreadsheet' : 'Text read from the file'}</h3>
      {doc.pages.map(page => (
        <details key={page.page}>
          <summary>
            {page.method === 'table' ? `Row ${page.page}` : `Page ${page.page} (read by ${page.method})`}
          </summary>
          <pre>{page.text}</pre>
        </details>
      ))}

      <h3>Processing history</h3>
      <ul className="history">
        {doc.history.map((step, i) => (
          <li key={i}>
            <time>{step.created_at.replace('T', ' ').slice(0, 19)}</time>
            <b>{step.event}</b> {step.details}
          </li>
        ))}
      </ul>
    </section>
  )
}

// one value with its label; empty values are shown in red, never guessed
function Field({ label, value, big }) {
  return (
    <div className={'field' + (big ? ' big' : '')}>
      <span>{label}</span>
      {value == null || value === '' ? <b className="missing">missing</b> : <b>{value}</b>}
    </div>
  )
}

// one invoice (read only)
function InvoiceCard({ invoice }) {
  return (
    <div className={'card ' + (invoice.needs_review ? 'warn' : 'good')}>
      <div className="card-head">
        <b>{invoice.invoice_number ?? '(no invoice number)'}</b>
        <span className="where">{invoice.source}</span>
        <MethodPill method={invoice.method} />
      </div>
      <div className="fields">
        <Field label="Supplier" value={invoice.supplier_name} />
        <Field label="Customer" value={invoice.customer_name} />
        <Field label="Date" value={invoice.invoice_date} />
        <Field label="Currency" value={invoice.currency} />
        <Field label="Subtotal" value={money(invoice.subtotal)} />
        <Field label="Tax" value={money(invoice.tax)} />
        <Field label="Total" value={money(invoice.total)} big />
      </div>
      {invoice.line_items.length > 0 && (
        <table className="small">
          <thead><tr><th>Description</th><th className="num">Qty</th><th className="num">Unit price</th><th className="num">Amount</th></tr></thead>
          <tbody>
            {invoice.line_items.map((item, i) => (
              <tr key={i}>
                <td>{item.description}</td><td className="num">{item.quantity}</td>
                <td className="num">{money(item.unit_price)}</td><td className="num">{money(item.amount)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <Issues issues={invoice.issues} />
    </div>
  )
}

function Issues({ issues }) {
  if (issues.length === 0) return <p className="ok">✓ All checks passed</p>
  return (
    <ul className="issues">
      {issues.map((issue, i) => (
        <li key={i} className={issue.severity}><code>{issue.code}</code>{issue.message}</li>
      ))}
    </ul>
  )
}

// ----- review tab -----
function Review() {
  const [invoices, setInvoices] = useState([])

  function load() {
    api('/invoices?needs_review=true').then(setInvoices)
  }
  useEffect(load, [])

  return (
    <section>
      <h2>Review queue</h2>
      <p className="hint">
        {invoices.length} invoice(s) need a human. Fix the fields and press Save: the checks run again,
        and the change is written to the file's history.
      </p>
      {invoices.length === 0 && <p className="empty">✓ Nothing to review.</p>}
      {invoices.map(invoice => <ReviewForm key={invoice.id} invoice={invoice} onSaved={load} />)}
    </section>
  )
}

function ReviewForm({ invoice, onSaved }) {
  const fields = Object.keys(LABELS)
  const numberFields = ['subtotal', 'tax', 'total']

  const [values, setValues] = useState(() => {
    const start = {}
    for (const f of fields) start[f] = invoice[f] ?? ''
    return start
  })

  async function save() {
    // only send what changed
    const changes = {}
    for (const f of fields) {
      if (String(values[f]) !== String(invoice[f] ?? '')) {
        if (values[f] === '') changes[f] = null
        else changes[f] = numberFields.includes(f) ? Number(values[f]) : values[f]
      }
    }
    await api('/invoices/' + invoice.id, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(changes),
    })
    onSaved()
  }

  return (
    <div className="card warn">
      <div className="card-head">
        <b>{invoice.invoice_number ?? '(no invoice number)'}</b>
        <span className="where">{invoice.filename} · {invoice.source}</span>
        <MethodPill method={invoice.method} />
      </div>
      <Issues issues={invoice.issues} />
      <div className="fields">
        {fields.map(f => (
          <label key={f}>
            {LABELS[f]}
            <input value={values[f]} onChange={e => setValues({ ...values, [f]: e.target.value })} />
          </label>
        ))}
      </div>
      <button className="primary" onClick={save}>Save correction</button>
    </div>
  )
}

// ----- search tab -----
function Search() {
  const [query, setQuery] = useState('')
  const [mode, setMode] = useState('hybrid')
  const [results, setResults] = useState(null)

  async function runSearch(event) {
    event.preventDefault()  // no page reload
    if (!query.trim()) return
    setResults(await api(`/search?q=${encodeURIComponent(query)}&mode=${mode}`))
  }

  return (
    <section>
      <h2>Search documents</h2>
      <p className="hint">Keyword finds exact words. Semantic finds similar meaning (e.g. "medical equipment" finds "wheelchair").</p>
      <form onSubmit={runSearch} className="toolbar">
        <input value={query} onChange={e => setQuery(e.target.value)} placeholder="e.g. wheelchair, or: medical equipment for patients" />
        <select value={mode} onChange={e => setMode(e.target.value)}>
          <option value="hybrid">Hybrid</option>
          <option value="keyword">Keyword</option>
          <option value="semantic">Semantic (meaning)</option>
        </select>
        <button className="primary">Search</button>
      </form>

      {results && <p className="hint" style={{ marginTop: 14 }}>{results.length} result(s)</p>}
      {results && results.length === 0 && <p className="empty">Nothing found.</p>}
      {results && results.map((r, i) => (
        <div key={i} className="card">
          <div className="card-head">
            <b>{r.filename}</b>
            <span className="where">page {r.page} · found by {r.found_by}</span>
            {r.score != null && <span className="pill rules">similarity {r.score}</span>}
          </div>
          <pre>{r.snippet}</pre>
        </div>
      ))}
    </section>
  )
}

// ----- cross-check tab -----
function CrossCheck() {
  const [report, setReport] = useState([])
  useEffect(() => { api('/cross-verify').then(setReport) }, [])

  const disagreeing = report.filter(entry => !entry.consistent).length

  return (
    <section>
      <h2>Cross-check</h2>
      <p className="hint">
        {report.length} invoice number(s) appear in more than one file (e.g. a PDF and an Excel ledger);
        {' '}{disagreeing} of them disagree.
      </p>
      {report.length === 0 && <p className="empty">No invoice appears in two files yet.</p>}
      {report.map(entry => (
        <div key={entry.invoice_number} className={'card ' + (entry.consistent ? 'good' : 'warn')}>
          <div className="card-head">
            <b>{entry.invoice_number}</b>
            {entry.consistent
              ? <span className="pill completed">files agree</span>
              : <span className="pill failed">differs in: {entry.differences.join(', ')}</span>}
          </div>
          <table className="small">
            <thead><tr><th>File</th><th>Where</th><th>Supplier</th><th>Date</th>
                       <th className="num">Subtotal</th><th className="num">Tax</th><th className="num">Total</th></tr></thead>
            <tbody>
              {entry.copies.map((copy, i) => (
                <tr key={i}>
                  <td>{copy.filename}</td><td>{copy.source}</td><td>{copy.supplier_name}</td><td>{copy.invoice_date}</td>
                  <td className="num">{money(copy.subtotal)}</td><td className="num">{money(copy.tax)}</td>
                  <td className="num">{money(copy.total)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ))}
    </section>
  )
}

// ----- dashboard tab -----
// a list of "name: count" shown as bars
function Bars({ counts, red }) {
  const entries = Object.entries(counts)
  if (entries.length === 0) return <p className="hint">None.</p>
  const biggest = Math.max(...entries.map(([, n]) => n))
  return (
    <div className="bars">
      {entries.map(([name, n]) => (
        <div key={name} className="bar-row">
          <span>{name.replaceAll('_', ' ')}</span>
          <div className={'bar' + (red ? ' red' : '')}><div style={{ width: (n / biggest) * 100 + '%' }} /></div>
          <b>{n}</b>
        </div>
      ))}
    </div>
  )
}

function Dashboard() {
  const [stats, setStats] = useState(null)
  useEffect(() => { api('/stats').then(setStats) }, [])
  if (!stats) return <section><p className="empty">Loading...</p></section>

  return (
    <>
      <div className="tiles">
        <div className="tile"><b>{stats.documents}</b>documents</div>
        <div className="tile"><b>{stats.invoices}</b>invoices</div>
        <div className="tile warn"><b>{stats.needs_review}</b>need review</div>
        <div className="tile"><b>{((stats.avg_processing_ms ?? 0) / 1000).toFixed(2)} s</b>avg. per file</div>
      </div>
      <section style={{ marginTop: 16 }}>
        <h3 style={{ marginTop: 0 }}>Documents by status</h3>
        <Bars counts={stats.by_status} />
        <h3>Problems found, by type</h3>
        <Bars counts={stats.errors_by_code} red />
      </section>
    </>
  )
}
