import { useEffect, useRef, useState } from 'react'
import cytoscape from 'cytoscape'
import { AlertTriangle, BarChart3, Building2, Download, ExternalLink, Globe, Layers, PanelRightOpen, RefreshCw, Search, Settings2, ShieldCheck, Upload, X } from 'lucide-react'

const DEFAULT_API = import.meta.env.VITE_API_URL || 'https://api.kmucha.pl'

export default function App() {
  const [apiBase, setApiBase] = useState(() => localStorage.getItem('rotten_api_url') || DEFAULT_API)
  const [apiMenuOpen, setApiMenuOpen] = useState(false)
  const [drawerOpen, setDrawerOpen] = useState(false)
  const [krsInput, setKrsInput] = useState('0000548620')
  const [searchResults, setSearchResults] = useState(null)
  const [company, setCompany] = useState(null)
  const [recentCompanies, setRecentCompanies] = useState([])
  const [graphData, setGraphData] = useState(null)
  const [graphQuery, setGraphQuery] = useState('')
  const [graphMatchCount, setGraphMatchCount] = useState(null)
  const [selectedNode, setSelectedNode] = useState(null)
  const [personCompanies, setPersonCompanies] = useState([])
  const [loadingPersonCompanies, setLoadingPersonCompanies] = useState(false)
  const [depth, setDepth] = useState(2)
  const [includeHistory, setIncludeHistory] = useState(true)
  const [alerts, setAlerts] = useState([])
  const [financials, setFinancials] = useState([])
  const [uploadingXml, setUploadingXml] = useState(false)
  const [batchOpen, setBatchOpen] = useState(false)
  const [batchText, setBatchText] = useState('')
  const [batchLoading, setBatchLoading] = useState(false)
  const [seoUrl, setSeoUrl] = useState('')
  const [seoResult, setSeoResult] = useState(null)
  const [loadingCompany, setLoadingCompany] = useState(false)
  const [loadingSeo, setLoadingSeo] = useState(false)
  const [error, setError] = useState('')
  const [apiStatus, setApiStatus] = useState('unknown')

  const graphContainerRef = useRef(null)
  const cyRef = useRef(null)

  const cleanApiBase = apiBase.replace(/\/+$/, '')

  useEffect(() => {
    localStorage.setItem('rotten_api_url', cleanApiBase)
  }, [cleanApiBase])

  useEffect(() => {
    checkHealth()
    loadRecent()
  }, [cleanApiBase])

  async function checkHealth() {
    try {
      const res = await fetch(`${cleanApiBase}/health`)
      const data = await res.json()
      if (res.ok && data?.status === 'ok') {
        setApiStatus('ok')
      } else {
        setApiStatus('error')
      }
    } catch {
      setApiStatus('error')
    }
  }

  async function loadRecent() {
    try {
      const res = await fetch(`${cleanApiBase}/companies?limit=10`)
      if (res.ok) {
        const rows = await res.json()
        setRecentCompanies(rows)
      }
    } catch {
      // ignore if API not reachable yet
    }
  }

  async function fetchCompany(krs, refresh = false) {
    setError('')
    setSearchResults(null)
    setGraphQuery('')
    setLoadingCompany(true)
    setSeoResult(null)
    setSelectedNode(null)
    setPersonCompanies([])
    setAlerts([])
    try {
      const url = `${cleanApiBase}/company/${encodeURIComponent(krs.trim())}${refresh ? '?refresh=true' : ''}`
      const res = await fetch(url)
      const data = await res.json()
      if (!res.ok) {
        throw new Error(data.detail || `Błąd HTTP ${res.status}`)
      }
      setCompany(data)
      setSeoUrl(data.website_url || '')
      await Promise.all([
        fetchGraph(data.id, depth, includeHistory),
        fetchAlerts(data.id),
        fetchFinancials(data.id),
        loadRecent(),
      ])
    } catch (err) {
      setError(err.message || 'Nie udało się pobrać danych spółki.')
    } finally {
      setLoadingCompany(false)
    }
  }

  async function fetchCompanyByNip(nip) {
    setError('')
    setSearchResults(null)
    setGraphQuery('')
    setLoadingCompany(true)
    setSeoResult(null)
    setSelectedNode(null)
    setPersonCompanies([])
    setAlerts([])
    try {
      const res = await fetch(`${cleanApiBase}/company/by-nip/${encodeURIComponent(nip)}`)
      const data = await res.json()
      if (!res.ok) {
        throw new Error(data.detail || `Błąd HTTP ${res.status}`)
      }
      setCompany(data)
      setKrsInput(data.krs)
      setSeoUrl(data.website_url || '')
      setFinancials([])
      await Promise.all([
        fetchGraph(data.id, depth, includeHistory),
        fetchAlerts(data.id),
        fetchFinancials(data.id),
        loadRecent(),
      ])
    } catch (err) {
      setError(err.message || 'Nie znaleziono spółki dla podanego NIP.')
    } finally {
      setLoadingCompany(false)
    }
  }

  async function fetchAlerts(companyId) {
    try {
      const res = await fetch(`${cleanApiBase}/company/${companyId}/alerts`)
      if (res.ok) {
        const data = await res.json()
        setAlerts(data.alerts || [])
      }
    } catch {
      // ignore
    }
  }

  async function fetchFinancials(companyId) {
    try {
      const res = await fetch(`${cleanApiBase}/company/${companyId}/financials`)
      if (res.ok) {
        const data = await res.json()
        setFinancials(data.financials || [])
      }
    } catch {
      // ignore
    }
  }

  async function handleXmlUpload(e) {
    const file = e.target.files?.[0]
    if (!file || !company) return
    setUploadingXml(true)
    setError('')
    try {
      const form = new FormData()
      form.append('file', file)
      const res = await fetch(`${cleanApiBase}/company/${company.id}/financials/upload`, {
        method: 'POST',
        body: form,
      })
      const data = await res.json()
      if (!res.ok) {
        throw new Error(data.detail || 'Błąd importu pliku XML')
      }
      setFinancials(data.financials || [])
    } catch (err) {
      setError(err.message || 'Błąd parsowania XML.')
    } finally {
      setUploadingXml(false)
      e.target.value = ''
    }
  }

  function exportGraphPng() {
    const cy = cyRef.current
    if (!cy || !company) return
    const png = cy.png({ full: true, bg: '#09090b', scale: 2 })
    const a = document.createElement('a')
    a.href = png
    a.download = `graf-${company.krs}.png`
    a.click()
  }

  function exportCompanyReport() {
    if (!company) return
    const report = {
      generated_at: new Date().toISOString(),
      company,
      alerts,
      financials,
      seo: seoResult,
      graph: graphData,
    }
    const blob = new Blob([JSON.stringify(report, null, 2)], { type: 'application/json' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `raport-${company.krs}.json`
    a.click()
    URL.revokeObjectURL(url)
  }

  async function handleBatchImport(e) {
    e.preventDefault()
    const list = batchText
      .split(/[\s,;]+/)
      .map((s) => s.trim())
      .filter(Boolean)
    if (!list.length) return
    setBatchLoading(true)
    setError('')
    try {
      const res = await fetch(`${cleanApiBase}/companies/batch`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ krs_list: list }),
      })
      const data = await res.json()
      if (!res.ok) {
        throw new Error(data.detail || 'Błąd importu grupy KRS')
      }
      setBatchOpen(false)
      setBatchText('')
      await loadRecent()
      if (data.loaded?.length > 0) {
        const first = data.loaded[0]
        setKrsInput(first.krs)
        await fetchCompany(first.krs, false)
      }
    } catch (err) {
      setError(err.message || 'Błąd importu KRS.')
    } finally {
      setBatchLoading(false)
    }
  }

  async function handleCommandSubmit(e) {
    e.preventDefault()
    const raw = krsInput.trim()
    if (!raw) return
    if (/^nip[:\s]/i.test(raw)) {
      await fetchCompanyByNip(raw.replace(/^nip[:\s]+/i, ''))
      return
    }
    const digitsOnly = raw.replace(/\D/g, '')
    if (digitsOnly.length > 0 && digitsOnly.length <= 10 && /^[\d\s-]+$/.test(raw)) {
      if (digitsOnly.length === 10 && !digitsOnly.startsWith('000')) {
        await fetchCompanyByNip(digitsOnly)
      } else {
        await fetchCompany(digitsOnly, false)
      }
      return
    }
    if (raw.length < 2) {
      setError('Wpisz numer KRS lub co najmniej 2 znaki nazwy spółki / osoby.')
      return
    }
    setError('')
    setLoadingCompany(true)
    try {
      const res = await fetch(`${cleanApiBase}/search?q=${encodeURIComponent(raw)}`)
      const data = await res.json()
      if (!res.ok) {
        throw new Error(data.detail || `Błąd HTTP ${res.status}`)
      }
      setSearchResults(data)
    } catch (err) {
      setError(err.message || 'Błąd wyszukiwania.')
    } finally {
      setLoadingCompany(false)
    }
  }

  async function fetchGraph(companyId, targetDepth, withHistory = includeHistory) {
    try {
      const res = await fetch(
        `${cleanApiBase}/graph/${companyId}?depth=${targetDepth}&include_history=${withHistory ? 'true' : 'false'}`
      )
      if (res.ok) {
        const data = await res.json()
        setGraphData(data)
      }
    } catch {
      // ignore
    }
  }

  async function loadPersonCompanies(personId) {
    setLoadingPersonCompanies(true)
    setPersonCompanies([])
    try {
      const res = await fetch(`${cleanApiBase}/person/${personId}/companies`)
      if (res.ok) {
        const data = await res.json()
        setPersonCompanies(data.companies || [])
      }
    } catch {
      // ignore
    } finally {
      setLoadingPersonCompanies(false)
    }
  }

  async function handleSeoCheck(e) {
    e.preventDefault()
    if (!company || !seoUrl.trim()) return
    setError('')
    setLoadingSeo(true)
    try {
      const res = await fetch(`${cleanApiBase}/seo-check/${company.id}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ url: seoUrl.trim() }),
      })
      const data = await res.json()
      if (!res.ok) {
        throw new Error(data.detail || `Błąd HTTP ${res.status}`)
      }
      setSeoResult(data)
    } catch (err) {
      setError(err.message || 'Błąd audytu SEO.')
    } finally {
      setLoadingSeo(false)
    }
  }

  useEffect(() => {
    if (!graphContainerRef.current || !graphData) return

    if (cyRef.current) {
      cyRef.current.destroy()
      cyRef.current = null
    }

    const elements = [
      ...(graphData.nodes || []),
      ...(graphData.edges || []),
    ]

    const cy = cytoscape({
      container: graphContainerRef.current,
      elements,
      style: [
        {
          selector: 'node[type="company"]',
          style: {
            'background-color': '#2563eb',
            'border-color': '#60a5fa',
            'border-width': 1.5,
            shape: 'round-rectangle',
            width: 'label',
            height: 36,
            padding: '12px',
            label: 'data(label)',
            color: '#fafafa',
            'font-size': 11,
            'font-weight': 600,
            'text-valign': 'center',
            'text-halign': 'center',
            'text-wrap': 'wrap',
            'text-max-width': 150,
          },
        },
        {
          selector: 'node[type="person"]',
          style: {
            'background-color': '#16a34a',
            'border-color': '#4ade80',
            'border-width': 1.5,
            shape: 'ellipse',
            width: 32,
            height: 32,
            label: 'data(label)',
            color: '#e4e4e7',
            'font-size': 10,
            'text-valign': 'bottom',
            'text-margin-y': 6,
          },
        },
        {
          selector: 'edge',
          style: {
            width: 1.5,
            'line-color': '#3f3f46',
            'target-arrow-color': '#52525b',
            'target-arrow-shape': 'triangle',
            'curve-style': 'bezier',
            label: 'data(label)',
            'font-size': 8,
            color: '#a1a1aa',
            'text-rotation': 'autorotate',
          },
        },
        {
          selector: 'edge[is_active = 0]',
          style: {
            'line-style': 'dashed',
            'line-color': '#f59e0b',
            'target-arrow-color': '#f59e0b',
            color: '#fbbf24',
          },
        },
      ],
      layout: {
        name: 'cose',
        animate: false,
        nodeRepulsion: 9000,
        idealEdgeLength: 130,
      },
    })

    cy.on('tap', 'node', (evt) => {
      const data = evt.target.data()
      setSelectedNode(data)
      if (data.type === 'person' && typeof data.id === 'string' && data.id.startsWith('person_')) {
        loadPersonCompanies(data.id.replace('person_', ''))
      } else {
        setPersonCompanies([])
      }
    })

    cy.on('dbltap', 'node[type="company"]', (evt) => {
      const krs = evt.target.data('krs')
      if (krs && krs !== company?.krs) {
        setKrsInput(krs)
        fetchCompany(krs, false)
      }
    })

    cyRef.current = cy

    return () => {
      cy.destroy()
      cyRef.current = null
    }
  }, [graphData])

  useEffect(() => {
    const cy = cyRef.current
    if (!cy) return

    const q = graphQuery.trim().toLowerCase()
    cy.batch(() => {
      if (!q) {
        cy.elements().style({ opacity: 1 })
        cy.nodes().style({ 'border-width': 1.5 })
        setGraphMatchCount(null)
        return
      }

      const matchedNodes = cy.nodes().filter((node) => {
        const label = String(node.data('label') || '').toLowerCase()
        const krs = String(node.data('krs') || '').toLowerCase()
        const edgeMatch = node.connectedEdges().some((edge) =>
          String(edge.data('label') || '').toLowerCase().includes(q)
        )
        return label.includes(q) || krs.includes(q) || edgeMatch
      })

      cy.elements().style({ opacity: 0.16 })
      matchedNodes.connectedEdges().style({ opacity: 0.85 })
      matchedNodes.connectedEdges().connectedNodes().style({ opacity: 0.75 })
      matchedNodes.style({ opacity: 1, 'border-width': 3 })
      setGraphMatchCount(matchedNodes.length)
    })
  }, [graphQuery, graphData])

  function focusGraphMatches() {
    const cy = cyRef.current
    if (!cy) return
    if (!graphQuery.trim()) {
      cy.fit(undefined, 40)
      return
    }
    const matched = cy.nodes().filter((n) => Number(n.style('opacity')) > 0.9)
    if (matched.length > 0) {
      cy.fit(matched, 70)
    }
  }

  return (
    <>
      <header className="navbar">
        <div className="navbar-inner">
          <div className="brand">
            <img className="brand-logo" src="/rotten/logo.svg" alt="ROTTEN" />
            <span className="brand-name">Rotten</span>
          </div>

          <form className="nav-search" onSubmit={handleCommandSubmit}>
            <div className="command-input-wrap">
              <Search className="command-icon" size={14} />
              <input
                className="input command-input"
                type="text"
                placeholder="KRS, NIP lub nazwa spółki / osoby"
                value={krsInput}
                onChange={(e) => setKrsInput(e.target.value)}
              />
            </div>
            <button className="btn" type="submit" disabled={loadingCompany}>
              {loadingCompany ? 'Szukanie...' : 'Szukaj'}
            </button>
            <button
              className="btn btn-secondary"
              type="button"
              disabled={loadingCompany}
              onClick={() => fetchCompany(krsInput, true)}
              title="Wymuś odświeżenie z Open API KRS"
            >
              <RefreshCw size={14} />
            </button>
          </form>

          <div className="nav-actions">
            <div className="api-menu">
              <button
                type="button"
                className="status-pill"
                onClick={() => setApiMenuOpen((v) => !v)}
                aria-expanded={apiMenuOpen}
              >
                <span className={`status-dot ${apiStatus === 'ok' ? 'ok' : 'error'}`} />
                <span>{apiStatus === 'ok' ? 'API' : 'Offline'}</span>
                <Settings2 size={12} />
              </button>

              <div className={`popover ${apiMenuOpen ? 'open' : ''}`} aria-hidden={!apiMenuOpen}>
                <label className="popover-label" htmlFor="api-base-input">
                  Endpoint backendu FastAPI
                </label>
                <div className="popover-row">
                  <input
                    id="api-base-input"
                    className="input"
                    type="text"
                    value={apiBase}
                    onChange={(e) => setApiBase(e.target.value)}
                  />
                  <button className="btn btn-secondary btn-sm" type="button" onClick={checkHealth}>
                    Test
                  </button>
                </div>
              </div>
            </div>
          </div>
        </div>
      </header>

      <main className="stage">
        {error && <div className="error-toast">{error}</div>}

        {searchResults && (
          <div className="search-dropdown">
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
              <strong style={{ fontSize: '0.86rem' }}>Wyniki wyszukiwania w bazie</strong>
              <button type="button" className="btn btn-secondary btn-sm" onClick={() => setSearchResults(null)}>
                <X size={13} />
              </button>
            </div>
            {searchResults.companies?.length > 0 && (
              <>
                <div className="search-results-group">Spółki</div>
                <div className="chip-list">
                  {searchResults.companies.map((c) => (
                    <button
                      key={c.id}
                      type="button"
                      className="chip"
                      onClick={() => {
                        setKrsInput(c.krs)
                        fetchCompany(c.krs, false)
                      }}
                    >
                      {c.name} · KRS {c.krs}
                    </button>
                  ))}
                </div>
              </>
            )}
            {searchResults.persons?.length > 0 && (
              <>
                <div className="search-results-group">Osoby</div>
                <div className="chip-list">
                  {searchResults.persons.map((p, idx) => (
                    <button
                      key={`${p.person_id}-${p.company_id}-${idx}`}
                      type="button"
                      className="chip"
                      onClick={() => {
                        setKrsInput(p.krs)
                        fetchCompany(p.krs, false)
                      }}
                    >
                      {p.first_name} {p.last_name} → {p.company_name} ({p.role_label || p.role_type})
                    </button>
                  ))}
                </div>
              </>
            )}
            {!searchResults.companies?.length && !searchResults.persons?.length && (
              <div className="muted" style={{ marginTop: '0.5rem' }}>
                Brak wyników w bazie. Wpisz 10-cyfrowy numer KRS, aby pobrać nowy podmiot z KRS.
              </div>
            )}
          </div>
        )}

        {batchOpen && (
          <div className="search-dropdown">
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '0.5rem' }}>
              <strong style={{ fontSize: '0.86rem' }}>Dodaj grupę spółek (wiele numerów KRS)</strong>
              <button type="button" className="btn btn-secondary btn-sm" onClick={() => setBatchOpen(false)}>
                <X size={13} />
              </button>
            </div>
            <form onSubmit={handleBatchImport} style={{ display: 'flex', flexDirection: 'column', gap: '0.5rem' }}>
              <textarea
                className="input"
                rows={3}
                placeholder="Wklej numery KRS oddzielone przecinkiem lub nową linią (maks. 15)..."
                value={batchText}
                onChange={(e) => setBatchText(e.target.value)}
              />
              <button className="btn btn-sm" type="submit" disabled={batchLoading}>
                {batchLoading ? 'Pobieranie z KRS...' : 'Pobierz i połącz na grafie'}
              </button>
            </form>
          </div>
        )}

        {company ? (
          <>
            <div className="hud-top">
              <div className="hud-card" style={{ minWidth: 260 }}>
                <Search size={14} color="#71717a" />
                <input
                  className="input"
                  style={{ border: 'none', background: 'transparent', padding: '0.2rem 0', width: 210 }}
                  type="text"
                  placeholder="Szukaj na grafie (spółka / osoba)..."
                  value={graphQuery}
                  onChange={(e) => setGraphQuery(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter') {
                      e.preventDefault()
                      focusGraphMatches()
                    }
                  }}
                />
                {graphMatchCount !== null && <span className="muted">{graphMatchCount}</span>}
                <button type="button" className="btn btn-secondary btn-sm" onClick={focusGraphMatches}>
                  Dopasuj
                </button>
              </div>

              <div className="hud-card">
                <span className="muted">Głębokość:</span>
                <div className="segmented" role="group" aria-label="Głębokość grafu">
                  {[1, 2, 3].map((d) => (
                    <button
                      key={d}
                      type="button"
                      className={`seg-btn ${depth === d ? 'active' : ''}`}
                      onClick={() => {
                        setDepth(d)
                        fetchGraph(company.id, d, includeHistory)
                      }}
                    >
                      {d}°
                    </button>
                  ))}
                </div>
                <button
                  type="button"
                  className={`chip ${includeHistory ? 'active' : ''}`}
                  onClick={() => {
                    const next = !includeHistory
                    setIncludeHistory(next)
                    fetchGraph(company.id, depth, next)
                  }}
                  title="Pokaż historyczne wpisy z OdpisPelny (linia przerywana)"
                >
                  Historia
                </button>
                <button
                  type="button"
                  className="chip"
                  onClick={() => setBatchOpen((v) => !v)}
                  title="Wklej kilka numerów KRS naraz"
                >
                  <Layers size={12} /> + Grupa KRS
                </button>
                <button
                  type="button"
                  className="chip"
                  onClick={exportGraphPng}
                  title="Pobierz obraz grafu (PNG)"
                >
                  <Download size={12} /> PNG
                </button>
              </div>

              {recentCompanies.length > 0 && (
                <div className="hud-card" style={{ maxWidth: '52vw', overflowX: 'auto' }}>
                  <div className="chip-list" style={{ flexWrap: 'nowrap' }}>
                    {recentCompanies.slice(0, 6).map((item) => (
                      <button
                        key={item.id}
                        type="button"
                        className={`chip ${company.krs === item.krs ? 'active' : ''}`}
                        style={{ whiteSpace: 'nowrap' }}
                        onClick={() => {
                          setKrsInput(item.krs)
                          fetchCompany(item.krs, false)
                        }}
                      >
                        {item.name}
                      </button>
                    ))}
                  </div>
                </div>
              )}
            </div>

            <div className="graph-canvas" ref={graphContainerRef} />

            {!drawerOpen && (
              <button
                type="button"
                className="graph-side-tab"
                onClick={() => setDrawerOpen(true)}
                title="Otwórz dane rejestrowe i audyt SEO"
              >
                <PanelRightOpen size={14} />
                Dane rejestrowe
              </button>
            )}

            {selectedNode && (
              <div className="hud-bottom">
                <div className="node-inspector">
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '0.75rem', flexWrap: 'wrap' }}>
                    <div>
                      <strong>{selectedNode.label}</strong> · {selectedNode.type === 'company' ? 'Spółka' : 'Osoba'}
                      {selectedNode.krs ? ` · KRS ${selectedNode.krs}` : ''}
                    </div>
                    {selectedNode.type === 'company' && selectedNode.krs && selectedNode.krs !== company.krs && (
                      <button
                        type="button"
                        className="btn btn-secondary btn-sm"
                        onClick={() => {
                          setKrsInput(selectedNode.krs)
                          fetchCompany(selectedNode.krs, false)
                        }}
                      >
                        Otwórz spółkę
                      </button>
                    )}
                  </div>

                  {selectedNode.type === 'person' && (
                    <div style={{ marginTop: '0.55rem' }}>
                      {loadingPersonCompanies ? (
                        <span className="muted">Ładowanie powiązanych spółek...</span>
                      ) : personCompanies.length > 0 ? (
                        <div className="chip-list">
                          {personCompanies.map((pc, idx) => (
                            <button
                              key={`${pc.company_id}-${pc.role_type}-${idx}`}
                              type="button"
                              className={`chip ${pc.krs === company.krs ? 'active' : ''}`}
                              onClick={() => {
                                if (pc.krs !== company.krs) {
                                  setKrsInput(pc.krs)
                                  fetchCompany(pc.krs, false)
                                }
                              }}
                            >
                              {pc.name} · {pc.role_label || pc.role_type}
                              {pc.shares_percent != null ? ` (${pc.shares_percent}%)` : ''}
                            </button>
                          ))}
                        </div>
                      ) : null}
                    </div>
                  )}
                </div>
              </div>
            )}
          </>
        ) : (
          <div className="empty-overlay">
            <div className="empty-overlay-card">
              <img className="empty-logo" src="/rotten/logo.svg" alt="ROTTEN" />
              <div style={{ fontWeight: 600, fontSize: '1.05rem', marginBottom: '0.4rem' }}>
                Graf powiązań KRS &amp; Wywiad SEO
              </div>
              <div className="muted" style={{ marginBottom: '1.1rem' }}>
                Wpisz numer KRS w górnym pasku (np. 0000548620), aby otworzyć pełnoekranowy graf powiązań, albo wybierz ostatnią spółkę:
              </div>
              {recentCompanies.length > 0 && (
                <div className="chip-list" style={{ justifyContent: 'center' }}>
                  {recentCompanies.slice(0, 6).map((item) => (
                    <button
                      key={item.id}
                      type="button"
                      className="chip"
                      onClick={() => {
                        setKrsInput(item.krs)
                        fetchCompany(item.krs, false)
                      }}
                    >
                      {item.name} · {item.krs}
                    </button>
                  ))}
                </div>
              )}
            </div>
          </div>
        )}
      </main>

      {company && (
        <aside className={`drawer ${drawerOpen ? 'open' : ''}`} aria-hidden={!drawerOpen}>
          <div className="drawer-header">
            <div>
              <h2 className="company-title">{company.name}</h2>
              <div className="company-sub">
                {company.legal_form || 'Podmiot'} · KRS {company.krs}
              </div>
            </div>
            <div style={{ display: 'flex', gap: '0.4rem', alignItems: 'center' }}>
              <span className={`badge ${company.status === 'AKTYWNY' ? 'badge-ok' : 'badge-warn'}`}>
                {company.status}
              </span>
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={exportCompanyReport}
                title="Eksportuj raport spółki (JSON)"
              >
                <Download size={13} />
              </button>
              <button type="button" className="btn btn-secondary btn-sm" onClick={() => setDrawerOpen(false)}>
                <X size={14} />
              </button>
            </div>
          </div>

          <div className="kpi-grid">
            <div className="kpi-card">
              <div className="kpi-label">NIP</div>
              <div className="kpi-value">{company.nip || '—'}</div>
            </div>
            <div className="kpi-card">
              <div className="kpi-label">REGON</div>
              <div className="kpi-value">{company.regon || '—'}</div>
            </div>
            <div className="kpi-card">
              <div className="kpi-label">Kapitał</div>
              <div className="kpi-value">
                {company.share_capital != null
                  ? `${company.share_capital.toLocaleString('pl-PL')} ${company.currency}`
                  : '—'}
              </div>
            </div>
            <div className="kpi-card">
              <div className="kpi-label">Status VAT</div>
              <div className="kpi-value">
                <span className={`badge ${company.vat_status === 'Czynny' ? 'badge-ok' : 'badge-warn'}`}>
                  {company.vat_status || 'Brak danych'}
                </span>
              </div>
            </div>
          </div>

          {alerts.length > 0 && (
            <div className="drawer-section" style={{ marginTop: 0, paddingTop: 0, borderTop: 'none', marginBottom: '1rem' }}>
              <h3 className="section-title">
                <AlertTriangle size={15} color="#f59e0b" />
                Sygnały ryzyka (Red Flags)
              </h3>
              <div className="alert-list">
                {alerts.map((a, i) => (
                  <div key={i} className="alert-item">
                    <span className={`badge ${a.level === 'danger' ? 'badge-danger' : a.level === 'warn' ? 'badge-warn' : 'badge-info'}`}>
                      {a.level === 'danger' ? 'RYZYKO' : a.level === 'warn' ? 'UWAGA' : 'INFO'}
                    </span>
                    <span>{a.text}</span>
                  </div>
                ))}
              </div>
            </div>
          )}

          <div className="drawer-section">
            <h3 className="section-title">
              <Building2 size={15} color="#3b82f6" />
              Dane rejestrowe
            </h3>
            <div className="kv-row">
              <div className="kv-label">Data rejestracji</div>
              <div className="kv-value">{company.registration_date || '—'}</div>
            </div>
            <div className="kv-row">
              <div className="kv-label">Główne PKD</div>
              <div className="kv-value">{company.main_pkd || '—'}</div>
            </div>
            <div className="kv-row">
              <div className="kv-label">Adres</div>
              <div className="kv-value">
                {[company.address?.street, company.address?.postal, company.address?.city]
                  .filter(Boolean)
                  .join(', ') || '—'}
              </div>
            </div>
            <div className="kv-row">
              <div className="kv-label">Rachunki VAT</div>
              <div className="kv-value">
                {company.bank_accounts?.length ? (
                  <ul className="bank-list">
                    {company.bank_accounts.slice(0, 5).map((acc) => (
                      <li key={acc}>{acc}</li>
                    ))}
                  </ul>
                ) : (
                  '—'
                )}
              </div>
            </div>
            <div className="kv-row">
              <div className="kv-label">Synchronizacja</div>
              <div className="kv-value muted">
                {company.from_cache ? 'Cache' : 'Świeże'} · {company.last_krs_sync || '—'}
              </div>
            </div>
          </div>

          {alerts.length > 0 && (
            <div className="drawer-section" style={{ marginTop: 0, paddingTop: 0, borderTop: 'none', marginBottom: '1rem' }}>
              <h3 className="section-title">
                <AlertTriangle size={15} color="#f59e0b" />
                Sygnały ryzyka (Red Flags)
              </h3>
              <div className="alert-list">
                {alerts.map((a, i) => (
                  <div key={i} className="alert-item">
                    <span className={`badge ${a.level === 'danger' ? 'badge-danger' : a.level === 'warn' ? 'badge-warn' : 'badge-info'}`}>
                      {a.level === 'danger' ? 'RYZYKO' : a.level === 'warn' ? 'UWAGA' : 'INFO'}
                    </span>
                    <span>{a.text}</span>
                  </div>
                ))}
              </div>
            </div>
          )}

          <div className="drawer-section">
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '0.55rem' }}>
              <h3 className="section-title" style={{ margin: 0 }}>
                <BarChart3 size={15} color="#3b82f6" />
                Finanse (e-KRS XML)
              </h3>
              <a
                href="https://rdf-przegladarka.ms.gov.pl"
                target="_blank"
                rel="noreferrer"
                className="muted"
                style={{ display: 'inline-flex', alignItems: 'center', gap: '0.25rem', textDecoration: 'none' }}
              >
                RDF <ExternalLink size={11} />
              </a>
            </div>

            <label className="btn btn-secondary btn-sm" style={{ width: '100%' }}>
              <Upload size={13} />
              {uploadingXml ? 'Parsowanie XML...' : 'Wgraj sprawozdanie XML'}
              <input
                type="file"
                accept=".xml,text/xml,application/xml"
                onChange={handleXmlUpload}
                disabled={uploadingXml}
                style={{ display: 'none' }}
              />
            </label>

            {financials.length > 0 ? (
              <table className="fin-table">
                <thead>
                  <tr>
                    <th>Rok</th>
                    <th>Przychód</th>
                    <th>Zysk netto</th>
                    <th>Aktywa</th>
                  </tr>
                </thead>
                <tbody>
                  {financials.map((f) => (
                    <tr key={f.fiscal_year}>
                      <td>{f.fiscal_year}</td>
                      <td>{f.revenue != null ? Math.round(f.revenue).toLocaleString('pl-PL') : '—'}</td>
                      <td>{f.net_profit != null ? Math.round(f.net_profit).toLocaleString('pl-PL') : '—'}</td>
                      <td>{f.total_assets != null ? Math.round(f.total_assets).toLocaleString('pl-PL') : '—'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            ) : (
              <div className="muted" style={{ marginTop: '0.5rem' }}>
                Brak zapisanych sprawozdań. Pobierz XML z RDF i wgraj powyżej.
              </div>
            )}
          </div>

          <div className="drawer-section">
            <h3 className="section-title">
              <Globe size={15} color="#3b82f6" />
              Audyt widoczności WWW
            </h3>
            <form style={{ display: 'flex', gap: '0.45rem' }} onSubmit={handleSeoCheck}>
              <input
                className="input"
                type="text"
                placeholder="https://twoja-firma.pl"
                value={seoUrl}
                onChange={(e) => setSeoUrl(e.target.value)}
              />
              <button className="btn btn-sm" type="submit" disabled={loadingSeo || !seoUrl.trim()}>
                <ShieldCheck size={14} />
                {loadingSeo ? '...' : 'Skanuj'}
              </button>
            </form>

            {seoResult && (
              <div style={{ marginTop: '0.75rem' }}>
                <div className="kv-row">
                  <div className="kv-label">URL / Status</div>
                  <div className="kv-value">
                    {seoResult.checked_url} (HTTP {seoResult.http_status})
                  </div>
                </div>
                <div className="kv-row">
                  <div className="kv-label">Tytuł</div>
                  <div className="kv-value">{seoResult.page_title || '—'}</div>
                </div>
                <div className="kv-row">
                  <div className="kv-label">NIP na stronie</div>
                  <div className="kv-value">
                    <span className={`badge ${seoResult.has_nip_on_site ? 'badge-ok' : 'badge-warn'}`}>
                      {seoResult.has_nip_on_site ? 'ZWERYFIKOWANO' : 'NIE ZNALEZIONO'}
                    </span>
                  </div>
                </div>
                <div className="kv-row">
                  <div className="kv-label">Analityka</div>
                  <div className="kv-value">
                    {seoResult.has_ga_or_gtm
                      ? `Tak (${[...(seoResult.ga4_ids || []), ...(seoResult.gtm_ids || [])].join(', ') || 'skrypt'})`
                      : 'Nie wykryto'}
                  </div>
                </div>
              </div>
            )}
          </div>
        </aside>
      )}
    </>
  )
}
