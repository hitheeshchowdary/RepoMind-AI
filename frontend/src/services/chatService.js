import {
  apiRequest,
  jsonRequest,
} from './apiClient'

import {
  validateRepositoryId,
} from './projectService'

export async function askRepositoryQuestion({
  repositoryId,
  repositoryName,
  question,
  topK = 5,
  signal,
}) {
  const id = validateRepositoryId(
    repositoryId ?? repositoryName,
  )

  if (
    typeof question !== 'string' ||
    !question.trim()
  ) {
    throw new Error('Please enter a question.')
  }

  const normalizedQuestion = question.trim()

  if (normalizedQuestion.length > 2000) {
    throw new Error(
      'Questions must not exceed 2,000 characters.',
    )
  }

  if (
    !Number.isInteger(topK) ||
    topK < 1 ||
    topK > 10
  ) {
    throw new Error(
      'The retrieval limit must be between 1 and 10.',
    )
  }

  return apiRequest(
    '/chat',
    jsonRequest(
      'POST',
      {
        repository_name: id,
        question: normalizedQuestion,
        top_k: topK,
      },
      signal,
    ),
  )
}

export async function getChatHistory(repositoryId, signal) {
  const id = validateRepositoryId(repositoryId)
  const data = await apiRequest(`/chat/history/${id}`, { method: 'GET', signal })
  if (!Array.isArray(data?.turns)) throw new Error('Invalid conversation history.')
  return data.turns.flatMap(turn => [
    { id: `turn-${turn.turn_id}-user`, role: 'user', content: turn.question },
    { id: `turn-${turn.turn_id}-assistant`, role: 'assistant', content: turn.answer, sources: turn.sources || [] },
  ])
}

export function clearChatHistory(repositoryId, signal) {
  const id = validateRepositoryId(repositoryId)
  return apiRequest(`/chat/history/${id}`, { method: 'DELETE', signal })
}
