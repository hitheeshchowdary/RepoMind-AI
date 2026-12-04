
import {
  apiRequest,
  jsonRequest,
} from './apiClient'

export function validateRepositoryId(repositoryId) {
  if (
    typeof repositoryId !== 'string' ||
    !/^repo_[a-f0-9]{32}$/.test(repositoryId)
  ) {
    throw new Error('Invalid repository ID.')
  }

  return repositoryId
}

function getProjectUrl(repositoryId) {
  const id = validateRepositoryId(repositoryId)

  return `/projects/${encodeURIComponent(id)}`
}

export async function getProjects(signal) {
  const data = await apiRequest('/projects', {
    method: 'GET',
    signal,
  })

  if (!Array.isArray(data?.projects)) {
    throw new Error(
      'The backend returned an invalid project list.',
    )
  }

  return data.projects
}

export async function getProject(repositoryId, signal) {
  return apiRequest(
    getProjectUrl(repositoryId),
    {
      method: 'GET',
      signal,
    },
  )
}

export async function deleteProject(repositoryId, signal) {
  return apiRequest(
    getProjectUrl(repositoryId),
    {
      method: 'DELETE',
      signal,
    },
  )
}

export async function uploadRepository(file, signal) {
  if (!file) {
    throw new Error('Please select a repository ZIP file.')
  }

  if (!file.name.toLowerCase().endsWith('.zip')) {
    throw new Error('Only ZIP files are supported.')
  }

  if (file.size > 50 * 1024 * 1024) {
    throw new Error('The ZIP file must not exceed 50 MB.')
  }

  const formData = new FormData()

  formData.append('file', file)

  return apiRequest(
    '/repository/upload',
    {
      method: 'POST',
      body: formData,
      signal,
    },
  )
}

export async function importGithubRepository(
  repositoryUrl,
  signal,
) {
  if (
    typeof repositoryUrl !== 'string' ||
    !repositoryUrl.trim()
  ) {
    throw new Error('Please enter a GitHub repository URL.')
  }

  return apiRequest(
    '/repository/github',
    jsonRequest(
      'POST',
      {
        repository_url: repositoryUrl.trim(),
      },
      signal,
    ),
  )
}
