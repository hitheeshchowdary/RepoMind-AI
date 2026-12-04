
import {
  apiRequest,
  jsonRequest,
} from './apiClient'

export async function registerUser(email, password) {
  return apiRequest(
    '/auth/register',
    jsonRequest('POST', {
      email: email.trim(),
      password,
    }),
    {
      notifyUnauthorized: false,
    },
  )
}

export async function loginUser(email, password) {
  return apiRequest(
    '/auth/login',
    jsonRequest('POST', {
      email: email.trim(),
      password,
    }),
    {
      notifyUnauthorized: false,
    },
  )
}

export async function getCurrentUser(signal) {
  try {
    return await apiRequest(
      '/auth/me',
      {
        method: 'GET',
        signal,
      },
      {
        notifyUnauthorized: false,
      },
    )
  } catch (error) {
    if (error.status === 401) {
      return null
    }

    throw error
  }
}

export async function logoutUser() {
  return apiRequest(
    '/auth/logout',
    {
      method: 'POST',
    },
    {
      notifyUnauthorized: false,
    },
  )
}
