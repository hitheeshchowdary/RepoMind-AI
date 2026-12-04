
import {
  apiRequest,
} from './apiClient'

import {
  validateRepositoryId,
} from './projectService'

function getIssuesUrl(repositoryId) {
  const id = validateRepositoryId(repositoryId)

  return `/repository/${encodeURIComponent(id)}/issues`
}

export async function getRepositoryIssues(
  repositoryId,
  signal,
) {
  return apiRequest(
    getIssuesUrl(repositoryId),
    {
      method: 'GET',
      signal,
    },
    {
      allowNotFound: true,
    },
  )
}

export async function startRepositoryScan(
  repositoryId,
  signal,
) {
  return apiRequest(
    `${getIssuesUrl(repositoryId)}/scan`,
    {
      method: 'POST',
      signal,
    },
  )
}
