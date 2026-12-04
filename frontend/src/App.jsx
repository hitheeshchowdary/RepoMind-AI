import { useEffect, useRef, useState } from 'react'
import './App.css'
import './Product.css'
import ProductIcon from './components/ProductIcon'
import LandingPage from './components/LandingPage'
import AuthPage from './components/AuthPage'
import RepositoryWorkspace from './components/RepositoryWorkspace'
import { readWorkspaceRoute, workspacePath, clearWorkspaceLocation } from './services/workspaceNavigation'
import { invalidateApiSession } from './services/apiClient'
import { getCurrentUser, logoutUser } from './services/authService'
import {
  getProjects, getProject, deleteProject,
  uploadRepository as uploadZip, importGithubRepository as importGithub,
} from './services/projectService'

const SESSION_SIGNAL = 'RepoMind_session_changed_v3'

function signalSessionChange() {
  try {
    localStorage.setItem(SESSION_SIGNAL, crypto.randomUUID())
  } catch {
    // Storage can be unavailable; the current tab remains functional.
  }
}

function clearLegacyStorage() {
  try {
    for (const key of ['RepoMind_projects', 'RepoMind_active_project', 'RepoMind_repository_chat_histories_v2']) {
      localStorage.removeItem(key)
    }
  } catch {
    // Legacy data is never read even if storage removal fails.
  }
}

function App() {
  const [session, setSession] = useState({ status: 'checking', user: null, error: '' })
  const [revision, setRevision] = useState(0)
  const logoutPending = useRef(false)
  const [authOpen, setAuthOpen] = useState(false)

  useEffect(() => {
    clearLegacyStorage()
    const controller = new AbortController()
    function expire() {
      controller.abort()
      clearWorkspaceLocation()
      setSession({ status: 'anonymous', user: null, error: '' })
    }
    function changed(event) {
      if (event.key !== SESSION_SIGNAL) return
      controller.abort()
      invalidateApiSession()
      setSession({ status: 'checking', user: null, error: '' })
      setRevision(value => value + 1)
    }
    window.addEventListener('repomind:unauthorized', expire)
    window.addEventListener('storage', changed)
    getCurrentUser(controller.signal).then(user => {
      if (!controller.signal.aborted) {
        setSession({ status: user?.user_id ? 'authenticated' : 'anonymous', user, error: '' })
      }
    }).catch(error => {
      if (!controller.signal.aborted && error.name !== 'AbortError') {
        setSession({ status: 'error', user: null, error: error.message })
      }
    })
    return () => {
      controller.abort()
      window.removeEventListener('repomind:unauthorized', expire)
      window.removeEventListener('storage', changed)
    }
  }, [revision])

  function authenticated(user) {
    setAuthOpen(false)
    invalidateApiSession()
    signalSessionChange()
    setSession({ status: 'authenticated', user, error: '' })
  }

  async function logout() {
    if (logoutPending.current) return
    logoutPending.current = true
    clearWorkspaceLocation()
    invalidateApiSession()
    setSession({ status: 'checking', user: null, error: '' })
    try {
      await logoutUser()
      signalSessionChange()
      setSession({ status: 'anonymous', user: null, error: '' })
    } catch (error) {
      if (error.status === 401) {
        signalSessionChange()
        setSession({ status: 'anonymous', user: null, error: '' })
      } else {
        setSession({ status: 'logout-error', user: null, error: 'Sign out could not be confirmed. ' + error.message })
      }
    } finally {
      logoutPending.current = false
    }
  }

  if (session.status === 'authenticated') {
    return <Dashboard key={session.user.user_id} user={session.user} onLogout={logout} />
  }
  if (session.status === 'anonymous') {
    return authOpen ? <AuthPage key={revision} onAuthenticated={authenticated} onBack={() => setAuthOpen(false)} /> : <LandingPage onStart={() => setAuthOpen(true)} />
  }
  return (
    <main className="rm-auth-page">
      <section className="rm-auth-card">
        <h1>RepoMind AI</h1>
        {session.error ? <>
          <p role="alert" className="rm-auth-error">{session.error}</p>
          <button type="button" className="rm-auth-submit" onClick={session.status === 'logout-error' ? logout : () => {
            setSession({ status: 'checking', user: null, error: '' })
            setRevision(value => value + 1)
          }}>{session.status === 'logout-error' ? 'Retry sign out' : 'Retry connection'}</button>
        </> : <p role="status">Checking your session...</p>}
      </section>
    </main>
  )
}

function Dashboard({ user, onLogout }) {
  const fileInputRef = useRef(null)
  const operation = useRef(null)
  const [selectedFile, setSelectedFile] = useState(null)
  const [isDragging, setIsDragging] = useState(false)
  const [isUploading, setIsUploading] = useState(false)
  const [isGithubImporting, setIsGithubImporting] = useState(false)
  const [githubUrl, setGithubUrl] = useState('')
  const [error, setError] = useState('')
  const [projectError, setProjectError] = useState('')
  const [loadingProjects, setLoadingProjects] = useState(true)
  const [busy, setBusy] = useState(false)
  const [projects, setProjects] = useState([])
  const [route, setRoute] = useState(() => readWorkspaceRoute(window.location.pathname))
  const [activeProject, setCurrentProject] = useState(null)
  const routeId = route.repositoryId
  const [historyRevision, setHistoryRevision] = useState(0)
  const [search, setSearch] = useState('')
  const visibleProjects = projects.filter(project => String(project.display_name || '').toLowerCase().includes(search.trim().toLowerCase()))

  useEffect(() => {
    const controller = new AbortController()
    getProjects(controller.signal).then(items => {
      if (!controller.signal.aborted) {
        setProjects(items)
        setProjectError('')
      }
    }).catch(error => {
      if (!controller.signal.aborted && error.name !== 'AbortError') setProjectError(error.message)
    }).finally(() => {
      if (!controller.signal.aborted) setLoadingProjects(false)
    })
    return () => controller.abort()
  }, [historyRevision])

  useEffect(() => () => operation.current?.abort(), [])

  useEffect(() => {
    function onPopState() {
      const next = readWorkspaceRoute(window.location.pathname)
      if (next.invalid) clearWorkspaceLocation()
      setRoute(next)
      setCurrentProject(previous => previous?.repository_id === next.repositoryId ? previous : null)
      setProjectError('')
    }
    if (readWorkspaceRoute(window.location.pathname).invalid) clearWorkspaceLocation()
    window.addEventListener('popstate', onPopState)
    return () => window.removeEventListener('popstate', onPopState)
  }, [])

  useEffect(() => {
    if (!routeId) return
    const controller = new AbortController()
    getProject(routeId, controller.signal).then(project => {
      if (controller.signal.aborted || readWorkspaceRoute(window.location.pathname).repositoryId !== routeId) return
      if (project?.repository_id !== routeId) throw new Error('Repository unavailable.')
      setCurrentProject(project)
      setProjectError('')
    }).catch(error => {
      if (controller.signal.aborted || error.name === 'AbortError' || readWorkspaceRoute(window.location.pathname).repositoryId !== routeId) return
      clearWorkspaceLocation()
      setRoute(readWorkspaceRoute('/'))
      setCurrentProject(null)
      setProjectError(error.message || 'Repository unavailable.')
      setError(error.message || 'Repository unavailable.')
    })
    return () => controller.abort()
  }, [routeId])

  function navigateWorkspace(repositoryId = null, view = 'chat') {
    const path = workspacePath(repositoryId, view)
    if (window.location.pathname !== path) window.history.pushState(null, '', path)
    const next = readWorkspaceRoute(path)
    setRoute(next)
    setCurrentProject(previous => previous?.repository_id === next.repositoryId ? previous : null)
    setProjectError('')
  }

  function loadProjects() {
    setLoadingProjects(true)
    setHistoryRevision(value => value + 1)
  }

  async function runOperation(task) {
    if (operation.current || loadingProjects) return
    const controller = new AbortController()
    operation.current = controller
    setBusy(true)
    try {
      await task(controller.signal)
    } catch (error) {
      if (!controller.signal.aborted && error.name !== 'AbortError') {
        setError(error.message)
        setProjectError(error.message)
      }
    } finally {
      if (operation.current === controller) operation.current = null
      if (!controller.signal.aborted) setBusy(false)
    }
  }

  function handleFileSelect(file) {
    if (busy || !file) return
    setError('')
    if (!file.name.toLowerCase().endsWith('.zip') || file.size > 50 * 1024 * 1024) {
      setSelectedFile(null)
      setError('Choose a ZIP file no larger than 50 MiB.')
      return
    }
    setSelectedFile(file)
  }
  const handleInputChange = event => handleFileSelect(event.target.files?.[0])
  const handleDrop = event => {
    event.preventDefault()
    setIsDragging(false)
    handleFileSelect(event.dataTransfer.files?.[0])
  }
  const handleDragOver = event => { event.preventDefault(); setIsDragging(true) }
  const handleDragLeave = event => { event.preventDefault(); setIsDragging(false) }
  const openFilePicker = () => fileInputRef.current?.click()
  function resetUpload() {
    setSelectedFile(null)
    setError('')
    if (fileInputRef.current) fileInputRef.current.value = ''
  }
  function acceptProject(project) {
    setProjects(previous => [project, ...previous.filter(item => item.repository_id !== project.repository_id)])
    navigateWorkspace(project.repository_id)
  }
  function uploadRepository() {
    if (!selectedFile) return
    return runOperation(async signal => {
      setIsUploading(true)
      setError('')
      try {
        const project = await uploadZip(selectedFile, signal)
        if (signal.aborted) return
        acceptProject(project)
        resetUpload()
      } finally {
        if (!signal.aborted) setIsUploading(false)
      }
    })
  }
  function importGithubRepository() {
    if (!githubUrl.trim()) return
    return runOperation(async signal => {
      setIsGithubImporting(true)
      setError('')
      try {
        const project = await importGithub(githubUrl, signal)
        if (signal.aborted) return
        acceptProject(project)
        setGithubUrl('')
      } finally {
        if (!signal.aborted) setIsGithubImporting(false)
      }
    })
  }
  function handleNewProject() {
    resetUpload()
    navigateWorkspace()
  }
  function handleSelectProject(project) {
    if (busy || loadingProjects) return
    setError('')
    navigateWorkspace(project.repository_id)
  }
  function handleRemoveProject(repositoryId) {
    if (operation.current || loadingProjects) return
    const project = projects.find(item => item.repository_id === repositoryId)
    if (!project || !window.confirm(`Permanently delete "${project.display_name}" and its indexed data?`)) return
    return runOperation(async signal => {
      await deleteProject(repositoryId, signal)
      if (signal.aborted) return
      setProjects(previous => previous.filter(item => item.repository_id !== repositoryId))
      if (readWorkspaceRoute(window.location.pathname).repositoryId === repositoryId) navigateWorkspace()
      setProjectError('')
      setError('')
    })
  }

  if (routeId && activeProject?.repository_id !== routeId) {
    return <main className="rm-auth-page"><section className="rm-auth-card">
      <h1>RepoMind AI</h1><p role="status">Opening repository…</p>
      <button className="rm-secondary" onClick={() => navigateWorkspace()}>Back to repositories</button>
    </section></main>
  }

  if (routeId && activeProject?.repository_id === routeId) {
    return <RepositoryWorkspace
      key={activeProject.repository_id}
      repository={activeProject}
      activeView={route.view}
      setActiveView={view => navigateWorkspace(routeId, view)}
      projects={projects}
      onSelectProject={handleSelectProject}
      onNewProject={handleNewProject}
      onRemoveProject={handleRemoveProject}
      onLogout={onLogout}
      busy={busy}
      projectError={projectError}
    />
  }

  return (
    <div className="rm-dashboard">
      <header className="rm-topbar">
        <div className="rm-brand"><span className="rm-logo">&lt;/&gt;</span> RepoMind <b>AI</b></div>
        <div className="rm-top-actions"><a href="https://github.com/hitheeshchowdary/RepoMind-AI" target="_blank" rel="noreferrer"><ProductIcon name="github" size={16}/> Source code</a><details className="rm-profile"><summary aria-label="Account menu">{user.email?.slice(0, 1).toUpperCase() || 'U'}</summary><div><small>Signed in as</small><p>{user.email}</p><button className="rm-secondary" onClick={onLogout}><ProductIcon name="logout" size={16}/> Sign out</button></div></details></div>
      </header>
      <main className="rm-dashboard-main">
        <div className="rm-page-heading"><div><p className="rm-eyebrow">PERSONAL WORKSPACE</p><h1>Your repositories</h1><p>Import, explore and understand your code.</p></div></div>
        <section className="rm-import-grid" aria-label="Import a repository">
          <article className={`rm-panel ${isDragging ? 'rm-dragging' : ''}`} onDrop={handleDrop} onDragOver={handleDragOver} onDragLeave={handleDragLeave}>
            <span className="rm-feature-icon"><ProductIcon name="upload"/></span><h2>Upload ZIP</h2><p>Analyze a local source archive.</p>
            <input ref={fileInputRef} type="file" accept=".zip,application/zip" onChange={handleInputChange} hidden />
            <div className="rm-dropzone" aria-busy={isUploading}>
            {!selectedFile && <p>Drag and drop a ZIP file</p>}
            {selectedFile && <div className="rm-selected"><span>{selectedFile.name}</span><button className="rm-secondary" onClick={resetUpload} disabled={busy}>Remove</button></div>}
            <button className="rm-primary" disabled={busy || loadingProjects} onClick={selectedFile ? uploadRepository : openFilePicker}>{isUploading ? 'Indexing repository…' : selectedFile ? 'Upload repository' : 'Browse files'}</button>
            <small>ZIP only · Maximum 50 MiB</small></div>
          </article>
          <article className="rm-panel"><span className="rm-feature-icon"><ProductIcon name="github"/></span><h2>Import from GitHub</h2><p>Analyze a public GitHub repository directly from its URL.</p>
            <form className="rm-import-form" onSubmit={event => { event.preventDefault(); importGithubRepository() }}><input type="url" aria-label="Public GitHub repository URL" placeholder="https://github.com/owner/repo" value={githubUrl} onChange={event => { setGithubUrl(event.target.value); setError('') }} disabled={busy || loadingProjects} required /><button className="rm-primary" disabled={!githubUrl.trim() || busy || loadingProjects}>{isGithubImporting ? 'Importing…' : 'Import'}</button></form>
          </article>
        </section>
        {error && <p className="rm-feedback" role="alert">{error}</p>}
        <section className="rm-projects" aria-label="Your projects"><div className="rm-section-heading"><div className="rm-project-title"><h2>Your projects</h2><span className="rm-count">{loadingProjects ? 'Loading…' : `${projects.length} ${projects.length === 1 ? 'repository' : 'repositories'}`}</span></div>{projects.length > 0 && <input aria-label="Search projects" placeholder="Search repositories…" value={search} onChange={event => setSearch(event.target.value)} />}</div>
          {loadingProjects ? <p role="status" className="rm-empty">Loading your repositories…</p> : projectError ? <div className="rm-feedback" role="alert">{projectError} <button className="rm-secondary" onClick={loadProjects} disabled={busy}>Retry</button></div> : null}
          {!loadingProjects && !projectError && visibleProjects.length === 0 && <div className="rm-empty"><span className="rm-feature-icon"><ProductIcon name="folder"/></span><h3>{projects.length ? 'No matching repositories' : 'Start with your first repository'}</h3><p>{projects.length ? 'Try a different search.' : 'Upload a ZIP or import a public GitHub repository above.'}</p>{!projects.length && <button className="rm-secondary" onClick={openFilePicker} disabled={busy || loadingProjects}>Choose a ZIP file</button>}</div>}
          <div className="rm-project-grid">{visibleProjects.map(project => <article className="rm-project-tile" key={project.repository_id}><button className="rm-project-open" disabled={busy || loadingProjects} onClick={() => handleSelectProject(project)}><span className="rm-feature-icon"><ProductIcon name={project.source_type === 'github' ? 'github' : 'folder'}/></span><span><strong>{project.display_name}</strong><small>{project.source_type === 'github' ? 'GitHub repository' : project.source_type === 'zip' ? 'ZIP repository' : 'Repository'} · Ready</small></span><span aria-hidden="true">→</span></button><button className="rm-delete" disabled={busy || loadingProjects} onClick={() => handleRemoveProject(project.repository_id)} aria-label={`Delete ${project.display_name}`}>Delete</button></article>)}</div>
        </section>
      </main><footer className="rm-product-footer">RepoMind AI <span>Repository intelligence · Evidence-grounded answers</span></footer>
    </div>
  )
}

export default App
