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

// plain words for each status
const STATUS_TEXT = {
  queued: 'Waiting', processing: 'Reading…', completed: 'All good', needs_review: 'Needs a check', failed: 'Could not read',
}

// plain words for each problem the checks can find
const ISSUE_TEXT = {
  MISSING_FIELD: 'Missing information',
  TOTAL_MISMATCH: "Numbers don't add up",
  LINE_ITEM_MISMATCH: 'A line item is wrong',
  LINE_ITEMS_SUM_MISMATCH: "Line items don't add up to the subtotal",
  INVALID_DATE: 'Date looks wrong',
  FUTURE_DATE: 'Date is in the future',
  NEGATIVE_AMOUNT: 'Negative amount',
  DUPLICATE_INVOICE: 'Already received before',
}

// 1234.5 -> "1,234.50"
function money(value) {
  if (value == null) return null
  return Number(value).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })
}

function StatusPill({ status }) {
  return <span className={'pill ' + status}>{STATUS_TEXT[status] ?? status}</span>
}

// which method read the invoice: rules / gemini / spreadsheet
function MethodPill({ method }) {
  let kind = 'sheet'
  let text = 'from spreadsheet'
  if (method.includes('spreadsheet') && method.includes('gemini')) { kind = 'gemini'; text = 'spreadsheet · columns matched by AI' }
  else if (method.includes('gemini')) { kind = 'gemini'; text = 'read with AI (Gemini)' }
  else if (method === 'rules') { kind = 'rules'; text = 'read by rules' }
  return <span className={'pill ' + kind} title={method}>{text}</span>
}

// the tabs: name + one line saying what the page is for
const TABS = {
  documents: { label: 'Documents', help: 'Upload files and see what was read from each one.' },
  review: { label: 'Review', help: 'Invoices the checks were unsure about. Fix them here.' },
  search: { label: 'Search', help: 'Find any word or topic in all uploaded files.' },
  cross: { label: 'Cross-check', help: 'The same invoice in two files (e.g. PDF and Excel): do they agree?' },
  dashboard: { label: 'Dashboard', help: 'Totals at a glance.' },
}

export default function App() {
  const [tab, setTab] = useState('documents')
  const [aiMode, setAiMode] = useState('')
  const [toReview, setToReview] = useState(0)  // number shown on the Review tab

  useEffect(() => {
    api('/health').then(health => setAiMode(health.ai))
  }, [])  // only once

  // keep the Review count fresh
  useEffect(() => {
    function loadCount() { api('/stats').then(stats => setToReview(stats.needs_review)) }
    loadCount()
    const timer = setInterval(loadCount, 5000)
    return () => clearInterval(timer)
  }, [])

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
            <span className="ai-badge" title="How invoices are read">AI: {aiMode}</span>
          </div>
          <nav>
            {Object.entries(TABS).map(([key, { label }]) => (
              <button key={key} className={tab === key ? 'active' : ''} onClick={() => setTab(key)}>
                {label}
                {key === 'review' && toReview > 0 && <span className="count">{toReview}</span>}
              </button>
            ))}
          </nav>
        </div>
      </div>

      <div className="page">
        <p className="tab-help">{TABS[tab].help}</p>
        {tab === 'documents' && <Documents />}
        {tab === 'review' && <Review />}
        {tab === 'search' && <Search />}
        {tab === 'cross' && <CrossCheck />}
        {tab === 'dashboard' && <Dashboard onOpen={setTab} />}
      </div>
    </>
  )
}

// ----- documents tab -----
const FILTERS = { all: 'All', needs_review: 'Needs a check', failed: 'Could not read', completed: 'All good' }

function Documents() {
  const [documents, setDocuments] = useState([])
  const [message, setMessage] = useState(null)  // { text, bad }
  const [openId, setOpenId] = useState(null)  // opened document
  const [dragging, setDragging] = useState(false)  // a file is being dragged over the box
  const [filter, setFilter] = useState('all')
  const [nameSearch, setNameSearch] = useState('')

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
    setMessage({ text: 'Uploading…' })
    try {
      const result = await api('/documents', { method: 'POST', body: form })
      const rejected = result.documents.filter(d => !d.accepted)
      let text = `✓ ${result.documents.length - rejected.length} file(s) uploaded. They are being read now; the status updates by itself.`
      for (const r of rejected) text += ` ✗ ${r.filename}: ${r.error}.`
      setMessage({ text, bad: rejected.length > 0 })
    } catch (error) {
      setMessage({ text: 'Upload failed: ' + error.message, bad: true })
    }
    loadDocuments()
  }

  if (openId) {
    return <DocumentDetail id={openId} onClose={() => { setOpenId(null); loadDocuments() }} />
  }

  // how many files have each status (for the filter buttons)
  const counts = { all: documents.length }
  for (const doc of documents) counts[doc.status] = (counts[doc.status] ?? 0) + 1

  const shown = documents.filter(doc =>
    (filter === 'all' || doc.status === filter) &&
    doc.filename.toLowerCase().includes(nameSearch.toLowerCase()))

  return (
    <section>
      <label className={'dropzone' + (dragging ? ' dragging' : '')}
             onDragOver={e => { e.preventDefault(); setDragging(true) }}
             onDragLeave={() => setDragging(false)}
             onDrop={e => { e.preventDefault(); setDragging(false); upload(e.dataTransfer.files) }}>
        <span className="icon">⇪</span>
        <b>Drop invoices here</b> or click to choose files
        <br />PDF, photo or scan (JPG, PNG, TIFF), Excel or CSV · up to 50 MB each · many at once is fine
        <input type="file" multiple hidden onChange={e => upload(e.target.files)} />
      </label>
      {message && <p className={'message' + (message.bad ? ' bad' : '')}>{message.text}</p>}

      {documents.length === 0 ? (
        <p className="empty">No documents yet. Upload a few invoices to start.</p>
      ) : (
        <>
          <div className="toolbar filters">
            {Object.entries(FILTERS).map(([key, label]) => (
              <button key={key} className={'chip' + (filter === key ? ' active' : '')} onClick={() => setFilter(key)}>
                {label} <span>{counts[key] ?? 0}</span>
              </button>
            ))}
            <span className="spacer" />
            <input className="small-input" value={nameSearch} onChange={e => setNameSearch(e.target.value)}
                   placeholder="Find a file by name…" />
          </div>
          <table>
            <thead>
              <tr><th>File</th><th>Status</th><th className="num">Invoices</th><th className="num">Pages / rows</th>
                  <th className="num">Time</th><th>Note</th></tr>
            </thead>
            <tbody>
              {shown.map(doc => (
                <tr key={doc.id} className="clickable" onClick={() => setOpenId(doc.id)} title="Click to open">
                  <td className="filename">{doc.filename}</td>
                  <td><StatusPill status={doc.status} /></td>
                  <td className="num">{doc.invoice_count}</td>
                  <td className="num">{doc.page_count ?? ''}</td>
                  <td className="num">{doc.processing_ms != null ? (doc.processing_ms / 1000).toFixed(1) + ' s' : ''}</td>
                  <td className="note">{doc.error ?? ''}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {shown.length === 0 && <p className="empty">No files match.</p>}
          <p className="hint" style={{ marginTop: 10 }}>Click a file to see what was read from it.</p>
        </>
      )}
    </section>
  )
}

function DocumentDetail({ id, onClose }) {
  const [doc, setDoc] = useState(null)

  // load it, and keep reloading while it is still being read
  useEffect(() => {
    function load() { api('/documents/' + id).then(setDoc) }
    load()
    const timer = setInterval(load, 2000)
    return () => clearInterval(timer)
  }, [id])

  async function reprocess() {
    await api(`/documents/${id}/reprocess`, { method: 'POST' })
    setDoc({ ...doc, status: 'queued' })
  }

  async function remove() {
    if (!confirm('Delete this file and everything read from it?')) return
    await api('/documents/' + id, { method: 'DELETE' })
    onClose()
  }

  if (!doc) return <section><p className="empty">Loading…</p></section>

  const busy = doc.status === 'queued' || doc.status === 'processing'
  const isSheet = doc.pages[0]?.method === 'table'

  return (
    <section>
      <div className="toolbar">
        <button onClick={onClose}>← All files</button>
        <h2>{doc.filename}</h2>
        <StatusPill status={doc.status} />
        <span className="spacer" />
        <a className="button" href={`/api/documents/${id}/file`} target="_blank">Open original</a>
        <button onClick={reprocess} disabled={busy} title="Read the file again from scratch">Read again</button>
        <button className="danger" onClick={remove}>Delete</button>
      </div>

      {busy && <p className="message">Reading this file… scans and AI can take up to a minute. This page updates by itself.</p>}
      {/* failed = red; otherwise it's a note, e.g. "no invoices found" */}
      {doc.error && <p className={doc.status === 'failed' ? 'notice bad' : 'notice'}>{doc.error}</p>}

      {!busy && (
        <>
          <h3>Invoices found ({doc.invoices.length})</h3>
          {doc.invoices.length === 0 && doc.status !== 'failed' && (
            <p className="hint">No invoices were found in this file.</p>
          )}
          {doc.invoices.map(invoice => <InvoiceCard key={invoice.id} invoice={invoice} />)}
        </>
      )}

      {doc.pages.length > 0 && (
        <details className="more">
          <summary>
            Show the text the app read ({doc.pages.length} {isSheet ? 'rows' : 'pages'})
          </summary>
          {doc.pages.map(page => (
            <div key={page.page}>
              <p className="where">{isSheet ? `Row ${page.page}` : `Page ${page.page} · read by ${page.method === 'ocr' ? 'OCR (scan)' : 'text layer'}`}</p>
              <pre>{page.text}</pre>
            </div>
          ))}
        </details>
      )}

      <details className="more">
        <summary>Show processing history ({doc.history.length} steps)</summary>
        <ul className="history">
          {doc.history.map((step, i) => (
            <li key={i}>
              <time>{step.created_at.replace('T', ' ').slice(0, 19)}</time>
              <b>{STATUS_TEXT[step.event] ?? step.event}</b> {step.details}
            </li>
          ))}
        </ul>
      </details>
    </section>
  )
}

// one value with its label; empty values are shown in red, never guessed
function Field({ label, value, big }) {
  return (
    <div className={'field' + (big ? ' big' : '')}>
      <span>{label}</span>
      {value == null || value === '' ? <b className="missing">not found</b> : <b>{value}</b>}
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
          <thead><tr><th>Item</th><th className="num">Qty</th><th className="num">Unit price</th><th className="num">Amount</th></tr></thead>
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
        <li key={i} className={issue.severity}>
          <b>{ISSUE_TEXT[issue.code] ?? issue.code}:</b> {issue.message}
        </li>
      ))}
    </ul>
  )
}

// ----- review tab -----
function Review() {
  const [invoices, setInvoices] = useState(null)
  const [saved, setSaved] = useState('')  // "Saved INV-1" message

  function load() {
    api('/invoices?needs_review=true').then(setInvoices)
  }
  useEffect(load, [])

  if (invoices === null) return <section><p className="empty">Loading…</p></section>

  return (
    <section>
      <h2>Review queue · {invoices.length} left</h2>
      <p className="hint">
        Fields with a problem are outlined in red. Open the original to compare, fix the values, then press
        Save. The checks run again, and if everything adds up the invoice leaves this list.
      </p>
      {saved && <p className="message">{saved}</p>}
      {invoices.length === 0 && <p className="empty">✓ Nothing to review. Everything passed the checks.</p>}
      {invoices.map(invoice => (
        <ReviewForm key={invoice.id} invoice={invoice}
                    onSaved={text => { setSaved(text); load() }} />
      ))}
    </section>
  )
}

// which fields an issue is about, so they can be outlined
function fieldsWithProblems(issues) {
  const bad = new Set()
  for (const issue of issues) {
    if (issue.code === 'TOTAL_MISMATCH') { bad.add('subtotal'); bad.add('tax'); bad.add('total') }
    if (issue.code === 'LINE_ITEMS_SUM_MISMATCH') bad.add('subtotal')
    if (issue.code === 'INVALID_DATE' || issue.code === 'FUTURE_DATE') bad.add('invoice_date')
    if (issue.code === 'DUPLICATE_INVOICE') bad.add('invoice_number')
    if (issue.code === 'MISSING_FIELD') {
      for (const field of Object.keys(LABELS)) {
        if (issue.message.includes(`'${field}'`)) bad.add(field)
      }
    }
  }
  return bad
}

function ReviewForm({ invoice, onSaved }) {
  const fields = Object.keys(LABELS)
  const numberFields = ['subtotal', 'tax', 'total']
  const bad = fieldsWithProblems(invoice.issues)
  const [error, setError] = useState('')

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
        else if (numberFields.includes(f)) {
          const number = Number(String(values[f]).replaceAll(',', ''))
          if (Number.isNaN(number)) { setError(`${LABELS[f]} must be a number, like 1250.00`); return }
          changes[f] = number
        }
        else changes[f] = values[f]
      }
    }
    if (Object.keys(changes).length === 0) { setError('Nothing changed yet.'); return }
    await api('/invoices/' + invoice.id, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(changes),
    })
    onSaved(`✓ Saved ${invoice.invoice_number ?? 'the invoice'} and checked it again.`)
  }

  return (
    <div className="card warn">
      <div className="card-head">
        <b>{invoice.invoice_number ?? '(no invoice number)'}</b>
        <span className="where">{invoice.filename} · {invoice.source}</span>
        <MethodPill method={invoice.method} />
        <span className="spacer" />
        <a className="button" href={`/api/documents/${invoice.document_id}/file`} target="_blank">Open original</a>
      </div>
      <Issues issues={invoice.issues} />
      <div className="fields">
        {fields.map(f => (
          <label key={f} className={bad.has(f) ? 'problem' : ''}>
            {LABELS[f]}
            <input value={values[f]} placeholder="empty"
                   onChange={e => { setError(''); setValues({ ...values, [f]: e.target.value }) }} />
          </label>
        ))}
      </div>
      {error && <p className="error">{error}</p>}
      <button className="primary" onClick={save}>Save and check again</button>
    </div>
  )
}

// ----- search tab -----
const EXAMPLES = ['wheelchair', 'medical equipment for patients', 'Globex Logistics', 'INV-2025-01004']

function Search() {
  const [query, setQuery] = useState('')
  const [mode, setMode] = useState('hybrid')
  const [results, setResults] = useState(null)

  async function runSearch(text) {
    if (!text.trim()) return
    setQuery(text)
    setResults(await api(`/search?q=${encodeURIComponent(text)}&mode=${mode}`))
  }

  return (
    <section>
      <form onSubmit={event => { event.preventDefault(); runSearch(query) }} className="toolbar">
        <input value={query} onChange={e => setQuery(e.target.value)} placeholder="Type a word, a name or what you're looking for…" />
        <select value={mode} onChange={e => setMode(e.target.value)} title="How to search">
          <option value="hybrid">Best of both</option>
          <option value="keyword">Exact words</option>
          <option value="semantic">Similar meaning</option>
        </select>
        <button className="primary">Search</button>
      </form>
      <p className="hint" style={{ marginTop: 10 }}>
        Try: {EXAMPLES.map(example => (
          <button key={example} className="chip" type="button" onClick={() => runSearch(example)}>{example}</button>
        ))}
      </p>

      {results && <p className="hint" style={{ marginTop: 14 }}>{results.length} result(s)</p>}
      {results && results.length === 0 && <p className="empty">Nothing found. Try other words, or "Similar meaning".</p>}
      {results && results.map((r, i) => (
        <div key={i} className="card">
          <div className="card-head">
            <b>{r.filename}</b>
            <span className="where">{r.page_label ?? `page ${r.page}`} · found by {r.found_by}</span>
            {r.score != null && <span className="pill rules" title="1.0 = same meaning">match {Math.round(r.score * 100)}%</span>}
          </div>
          <pre>{r.snippet}</pre>
        </div>
      ))}
    </section>
  )
}

// ----- cross-check tab -----
function CrossCheck() {
  const [report, setReport] = useState(null)
  const [onlyProblems, setOnlyProblems] = useState(true)
  useEffect(() => { api('/cross-verify').then(setReport) }, [])

  if (report === null) return <section><p className="empty">Loading…</p></section>

  const disagreeing = report.filter(entry => !entry.consistent)
  const shown = onlyProblems ? disagreeing : report

  return (
    <section>
      <div className="tiles small-tiles">
        <div className="tile"><b>{report.length}</b>invoices found in 2+ files</div>
        <div className="tile warn"><b>{disagreeing.length}</b>where the files disagree</div>
        <div className="tile"><b>{report.length - disagreeing.length}</b>where they agree</div>
      </div>
      <div className="toolbar filters">
        <button className={'chip' + (onlyProblems ? ' active' : '')} onClick={() => setOnlyProblems(true)}>
          Only disagreements <span>{disagreeing.length}</span>
        </button>
        <button className={'chip' + (!onlyProblems ? ' active' : '')} onClick={() => setOnlyProblems(false)}>
          All <span>{report.length}</span>
        </button>
      </div>
      {shown.length === 0 && (
        <p className="empty">{report.length === 0
          ? 'No invoice appears in two files yet. Upload e.g. a PDF invoice and the Excel ledger that lists it.'
          : '✓ All copies agree.'}</p>
      )}
      {shown.map(entry => (
        <div key={entry.invoice_number} className={'card ' + (entry.consistent ? 'good' : 'warn')}>
          <div className="card-head">
            <b>{entry.invoice_number}</b>
            {entry.consistent
              ? <span className="pill completed">files agree</span>
              : <span className="pill failed">different {entry.differences.map(d => LABELS[d]?.toLowerCase() ?? d).join(', ')}</span>}
          </div>
          <table className="small">
            <thead><tr><th>File</th><th>Where</th><th>Supplier</th><th>Date</th>
                       <th className="num">Subtotal</th><th className="num">Tax</th><th className="num">Total</th></tr></thead>
            <tbody>
              {entry.copies.map((copy, i) => {
                // red cell = this value is not the same in every copy
                const cell = field => entry.differences.includes(field) ? 'differs' : ''
                return (
                  <tr key={i}>
                    <td>{copy.filename}</td><td>{copy.source}</td>
                    <td className={cell('supplier_name')}>{copy.supplier_name}</td>
                    <td className={cell('invoice_date')}>{copy.invoice_date}</td>
                    <td className={'num ' + cell('subtotal')}>{money(copy.subtotal)}</td>
                    <td className={'num ' + cell('tax')}>{money(copy.tax)}</td>
                    <td className={'num ' + cell('total')}>{money(copy.total)}</td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      ))}
    </section>
  )
}

// ----- dashboard tab -----
// a list of "name: count" shown as bars
function Bars({ counts, names, red }) {
  const entries = Object.entries(counts)
  if (entries.length === 0) return <p className="hint">None.</p>
  const biggest = Math.max(...entries.map(([, n]) => n))
  return (
    <div className="bars">
      {entries.map(([name, n]) => (
        <div key={name} className="bar-row">
          <span>{names[name] ?? name}</span>
          <div className={'bar' + (red ? ' red' : '')}><div style={{ width: (n / biggest) * 100 + '%' }} /></div>
          <b>{n}</b>
        </div>
      ))}
    </div>
  )
}

function Dashboard({ onOpen }) {
  const [stats, setStats] = useState(null)
  useEffect(() => { api('/stats').then(setStats) }, [])
  if (!stats) return <section><p className="empty">Loading…</p></section>

  return (
    <>
      <div className="tiles">
        <button className="tile" onClick={() => onOpen('documents')}><b>{stats.documents}</b>files uploaded</button>
        <div className="tile"><b>{stats.invoices}</b>invoices found</div>
        <button className="tile warn" onClick={() => onOpen('review')}><b>{stats.needs_review}</b>need a check →</button>
        <div className="tile"><b>{((stats.avg_processing_ms ?? 0) / 1000).toFixed(2)} s</b>average time per file</div>
      </div>
      <section style={{ marginTop: 16 }}>
        <h3 style={{ marginTop: 0 }}>Files by status</h3>
        <Bars counts={stats.by_status} names={STATUS_TEXT} />
        <h3>Problems found, by type</h3>
        <Bars counts={stats.errors_by_code} names={ISSUE_TEXT} red />
      </section>
    </>
  )
}
