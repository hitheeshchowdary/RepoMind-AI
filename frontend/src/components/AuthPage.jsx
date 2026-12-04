
import { useState } from 'react'

import {
  loginUser,
  registerUser,
  getCurrentUser,
} from '../services/authService'

import './AuthPage.css'

export default function AuthPage({ onAuthenticated, onBack }) {
  const [mode, setMode] = useState('login')
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [confirmPassword, setConfirmPassword] = useState('')
  const [showPassword, setShowPassword] = useState(false)
  const [isSubmitting, setIsSubmitting] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')

  const isRegistering = mode === 'register'

  function switchMode(nextMode) {
    if (isSubmitting) return

    setMode(nextMode)
    setPassword('')
    setConfirmPassword('')
    setShowPassword(false)
    setError('')
    setNotice('')
  }

  async function handleSubmit(event) {
    event.preventDefault()

    if (isSubmitting) return

    setError('')
    setNotice('')

    const normalizedEmail = email.trim()

    if (!normalizedEmail) {
      setError('Please enter your email address.')
      return
    }

    if (password.length < 12 || password.length > 128) {
      setError('Password must contain 12–128 characters.')
      return
    }

    if (isRegistering && password !== confirmPassword) {
      setError('Passwords do not match.')
      return
    }

    setIsSubmitting(true)

    try {
      if (isRegistering) {
        await registerUser(normalizedEmail, password)

        setMode('login')
        setPassword('')
        setConfirmPassword('')
        setShowPassword(false)

        setNotice(
          'Account created successfully. You can now sign in.',
        )

        return
      }

      await loginUser(normalizedEmail, password)

      const user = await getCurrentUser()

      if (!user?.user_id) {
        throw new Error(
          'Session verification failed. Check that browser cookies are enabled.',
        )
      }

      setPassword('')
      setConfirmPassword('')

      onAuthenticated(user)
    } catch (requestError) {
      if (requestError.name === 'AbortError') return

      if (requestError.status === 401) {
        setError('Incorrect email address or password.')
      } else {
        setError(
          requestError.message ||
            'Authentication failed. Please try again.',
        )
      }
    } finally {
      setIsSubmitting(false)
    }
  }

  return (
    <main className="rm-auth-page">
      <section className="rm-auth-card">
        <button type="button" className="rm-auth-back" disabled={isSubmitting} onClick={onBack}>← Back to home</button>
        <div className="rm-auth-brand">
          <div className="rm-auth-mark">
            &lt;/&gt;
          </div>

          <div>
            RepoMind <span>AI</span>
          </div>
        </div>

        <div className="rm-auth-intro">
          <h1>
            {isRegistering
              ? 'Create your account'
              : 'Welcome back'}
          </h1>

          <p>
            {isRegistering
              ? 'Create your personal repository workspace.'
              : 'Sign in to explore and understand your repositories.'}
          </p>
        </div>

        <div className="rm-auth-tabs">
          <button
            type="button"
            className={mode === 'login' ? 'active' : ''}
            aria-pressed={mode === 'login'}
            onClick={() => switchMode('login')}
            disabled={isSubmitting}
          >
            Sign in
          </button>

          <button
            type="button"
            className={mode === 'register' ? 'active' : ''}
            aria-pressed={mode === 'register'}
            onClick={() => switchMode('register')}
            disabled={isSubmitting}
          >
            Register
          </button>
        </div>

        <form
          className="rm-auth-form"
          onSubmit={handleSubmit}
        >
          <label htmlFor="rm-auth-email">
            Email address
          </label>

          <input
            id="rm-auth-email"
            type="email"
            autoComplete="email"
            maxLength={254}
            placeholder="you@example.com"
            value={email}
            onChange={(event) =>
              setEmail(event.target.value)
            }
            disabled={isSubmitting}
            required
          />

          <label htmlFor="rm-auth-password">
            Password
          </label>

          <div className="rm-auth-password-field">
            <input
              id="rm-auth-password"
              type={showPassword ? 'text' : 'password'}
              autoComplete={
                isRegistering
                  ? 'new-password'
                  : 'current-password'
              }
              placeholder="Enter your password"
              value={password}
              onChange={(event) =>
                setPassword(event.target.value)
              }
              minLength={12}
              maxLength={128}
              disabled={isSubmitting}
              required
            />

            <button
              type="button"
              onClick={() =>
                setShowPassword((previous) => !previous)
              }
              disabled={isSubmitting}
            >
              {showPassword ? 'Hide' : 'Show'}
            </button>
          </div>

          {isRegistering && (
            <>
              <span className="rm-auth-hint">
                Use at least 12 characters.
              </span>

              <label htmlFor="rm-auth-confirm">
                Confirm password
              </label>

              <input
                id="rm-auth-confirm"
                type={showPassword ? 'text' : 'password'}
                autoComplete="new-password"
                value={confirmPassword}
                onChange={(event) =>
                  setConfirmPassword(event.target.value)
                }
                maxLength={128}
                disabled={isSubmitting}
                required
                placeholder="Confirm your password"
              />
            </>
          )}

          {error && (
            <div className="rm-auth-error" role="alert">
              {error}
            </div>
          )}

          {notice && (
            <div className="rm-auth-notice" role="status">
              {notice}
            </div>
          )}

          <button
            className="rm-auth-submit"
            type="submit"
            disabled={isSubmitting}
          >
            {isSubmitting
              ? 'Please wait...'
              : isRegistering
                ? 'Create account'
                : 'Sign in'}
          </button>
        </form>

        <p className="rm-auth-footer">
          Your personal AI-powered repository workspace.
        </p>
      </section>
    </main>
  )
}
