
const API_BASE_URL = (
  import.meta.env.VITE_API_BASE_URL || 'http://localhost:8000'
).replace(/\/+$/, '')

function getIssuesUrl(repositoryName) {
  if (!repositoryName?.trim()) {
    throw new Error('Repository name is required.')
  }

  return `${API_BASE_URL}/repository/${encodeURIComponent(repositoryName)}/issues`
}

async function parseResponse(response) {
  let data

  try {
    data = await response.json()
  } catch {
    throw new Error('The backend returned an invalid response.')
  }

  if (!response.ok) {
    const error = new Error(
      typeof data?.detail === 'string'
        ? data.detail
        : 'Unable to complete the code analysis request.',
    )

    error.status = response.status
    throw error
  }

  return data
}

export async function getRepositoryIssues(repositoryName, signal) {
  const response = await fetch(getIssuesUrl(repositoryName), {
    method: 'GET',
    cache: 'no-store',
    signal,
  })

  if (response.status === 404) {
    return null
  }

  return parseResponse(response)
}

export async function startRepositoryScan(repositoryName, signal) {
  const response = await fetch(
    `${getIssuesUrl(repositoryName)}/scan`,
    {
      method: 'POST',
      signal,
    },
  )

  return parseResponse(response)
}
