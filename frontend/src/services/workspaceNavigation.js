// URLs contain only opaque repository identifiers and view names.
// The backend remains the authority for repository access.
const ID = /^repo_[a-f0-9]{32}$/

export function readWorkspaceRoute(path) {
  if (path === '/' || path === '/projects' || path === '/projects/') {
    return { repositoryId: null, view: 'chat', invalid: false }
  }
  const match = /^\/projects\/(repo_[a-f0-9]{32})(?:\/(chat|issues))?\/?$/.exec(path)
  if (!match) return { repositoryId: null, view: 'chat', invalid: true }
  return { repositoryId: match[1], view: match[2] || 'chat', invalid: false }
}

export function workspacePath(repositoryId, view = 'chat') {
  if (repositoryId === null) return '/'
  if (typeof repositoryId !== 'string' || !ID.test(repositoryId)) throw new Error('Invalid repository ID.')
  if (view !== 'chat' && view !== 'issues') throw new Error('Invalid workspace view.')
  return `/projects/${repositoryId}/${view}`
}

export function clearWorkspaceLocation() {
  if (window.location.pathname !== '/' || window.location.search || window.location.hash) {
    window.history.replaceState(null, '', '/')
  }
}
