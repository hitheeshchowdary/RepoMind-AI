const API_BASE_URL = (
  import.meta.env.VITE_API_BASE_URL ||
  'http://localhost:8000'
).replace(/\/+$/, '')

export class ApiError extends Error {
  constructor(message, status = 0, retryAfter = null) {
    super(message)

    this.name = 'ApiError'
    this.status = status
    this.retryAfter = retryAfter
  }
}

const CLOUD_CONSENT_KEY = 'RepoMind_cloud_consent'
const CLOUD_CONSENT_VERSION = 'v1'

let sessionGeneration = 0
let cloudConsentAccepted = false

function hasCloudConsent() {
  if (cloudConsentAccepted) return true

  try {
    return sessionStorage.getItem(CLOUD_CONSENT_KEY) === CLOUD_CONSENT_VERSION
  } catch {
    return false
  }
}

function saveCloudConsent() {
  cloudConsentAccepted = true

  try {
    sessionStorage.setItem(
      CLOUD_CONSENT_KEY,
      CLOUD_CONSENT_VERSION,
    )
  } catch {
    // In-memory consent remains available.
  }
}

function clearCloudConsent() {
  cloudConsentAccepted = false

  try {
    sessionStorage.removeItem(CLOUD_CONSENT_KEY)
  } catch {
    // Storage may be unavailable.
  }
}

export function invalidateApiSession() {
  sessionGeneration += 1
  clearCloudConsent()
}

function getErrorMessage(status, data, retryAfter) {
  switch (status) {
    case 401:
      return 'Authentication required. Please sign in.'

    case 403:
      return 'This request is not permitted.'

    case 404:
      return 'The requested resource was not found.'

    case 409:
      return typeof data?.detail === 'string'
        ? data.detail
        : 'The request conflicts with the current resource state.'

    case 413:
      return 'The uploaded file is too large.'

    case 422:
      return 'Invalid input. Please check the provided information.'

    case 429:
      return retryAfter
        ? `Too many requests. Please try again after ${retryAfter} seconds.`
        : 'Too many requests. Please wait before trying again.'

    case 503:
      return 'The service is temporarily unavailable. Please try again later.'

    default:
      if (status >= 500) {
        return 'The server could not complete your request.'
      }

      return typeof data?.detail === 'string'
        ? data.detail
        : 'Unable to complete the request.'
  }
}

export async function apiRequest(
  path,
  options = {},
  config = {},
) {
  if (
    typeof path !== 'string' ||
    !path.startsWith('/') ||
    path.startsWith('//')
  ) {
    throw new Error('Invalid API path.')
  }

  const {
    notifyUnauthorized = true,
    allowNotFound = false,
  } = config

  const requestGeneration = sessionGeneration
  const headers = new Headers(options.headers)
  headers.set('X-RepoMind-Session', sessionGeneration)
  const consentPaths = [
    '/chat',
    '/repository/upload',
    '/repository/github',
  ]

  if (
    String(options.method || 'GET').toUpperCase() === 'POST' &&
    consentPaths.includes(path)
  ) {
    if (!hasCloudConsent()) {
      const accepted = window.confirm(
        'RepoMind AI stores imported repositories and completed conversations on its server.\n\n' +
        'Your questions and relevant source code excerpts may be sent to Google Gemini for processing.\n\n' +
        'Do not submit secrets, personal data, or confidential code. Only submit content you are authorized to share.\n\n' +
        'Select OK to acknowledge cloud processing for this session, or Cancel to stop.'
      )

      if (!accepted) {
        throw new ApiError(
          'Request cancelled. Cloud processing consent was not granted.'
        )
      }

      saveCloudConsent()
    }

    headers.set(
      'X-RepoMind-Cloud-Consent',
      CLOUD_CONSENT_VERSION,
    )
  }

  let response

  try {
    response = await fetch(`${API_BASE_URL}${path}`, {
      ...options,
      headers,
      credentials: 'include',
      cache: 'no-store',
    })
  } catch (error) {
    if (error.name === 'AbortError') {
      throw error
    }

    throw new ApiError(
      'Unable to connect to the RepoMind AI backend.',
    )
  }

  if (requestGeneration !== sessionGeneration) {
    throw new DOMException(
      'The active session has changed.',
      'AbortError',
    )
  }

  let data = null
  let validJson = true

  if (response.status !== 204) {
    try {
      data = await response.json()
    } catch {
      validJson = false
    }
  }

  if (requestGeneration !== sessionGeneration) {
    throw new DOMException(
      'The active session has changed.',
      'AbortError',
    )
  }

  if (response.status === 401 && notifyUnauthorized) {
    invalidateApiSession()

    window.dispatchEvent(
      new Event('repomind:unauthorized'),
    )
  }

  if (response.status === 404 && allowNotFound) {
    return null
  }

  if (!response.ok) {
    const header = response.headers.get('Retry-After')

    const retryAfter =
      header && /^\d+$/.test(header)
        ? Number(header)
        : null

    throw new ApiError(
      getErrorMessage(
        response.status,
        data,
        retryAfter,
      ),
      response.status,
      retryAfter,
    )
  }

  if (!validJson) {
    throw new ApiError(
      'The backend returned an invalid response.',
      response.status,
    )
  }

  return data
}

export function jsonRequest(method, body, signal) {
  return {
    method,
    headers: {
      'Content-Type': 'application/json',
    },
    body: JSON.stringify(body),
    signal,
  }
}
