import { createContext, useContext, useEffect, useState } from 'react'
import { SERVER_URL } from '../config'

const AuthContext = createContext()

// POSTs JSON to an auth endpoint; resolves to the response body, or throws an
// Error carrying the server's message (translated where it is displayed).
// The error's `data` is the response body, e.g. { verification_required }.
async function postAuth(path, body) {
  const r = await fetch(`${SERVER_URL}${path}`, {
    method: 'POST',
    credentials: 'include',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body || {}),
  })
  const data = await r.json().catch(() => ({}))
  if (!r.ok) throw Object.assign(new Error(data.error || 'Failed to sign in'), { data })
  return data
}

export function AuthProvider({ children }) {
  const [user, setUser] = useState(undefined) // undefined = loading, null = guest

  useEffect(() => {
    fetch(`${SERVER_URL}/api/auth/me`, { credentials: 'include' })
      .then(r => (r.ok ? r.json() : { user: null }))
      .then(data => setUser(data.user))
      .catch(() => setUser(null))
  }, [])

  const logout = async () => {
    await fetch(`${SERVER_URL}/api/auth/logout`, { method: 'POST', credentials: 'include' })
    setUser(null)
  }

  // Each of these signs the user in when the server returns a user.
  const signIn = async (path, body) => {
    const data = await postAuth(path, body)
    if (data.user) setUser(data.user)
    return data
  }

  const login = (email, password) => signIn('/api/auth/login', { email, password })

  // Resolves to { verification_required: true } when a confirmation link was
  // emailed instead of signing in straight away.
  // workspace: { name, members: [{ name, email }] } when the new user creates
  // a workspace, otherwise null.
  const register = (name, email, password, lang, workspace) =>
    signIn('/api/auth/register', {
      name, email, password, lang,
      ...(workspace ? { workspace_name: workspace.name, members: workspace.members } : {}),
    })

  // lang: the language of the invitations sent to the workspace's members.
  const verifyEmail = (token, lang) => signIn('/api/auth/verify-email', { token, lang })
  const resendVerification = (email, lang) => postAuth('/api/auth/resend-verification', { email, lang })
  const forgotPassword = (email, lang) => postAuth('/api/auth/forgot-password', { email, lang })
  const resetPassword = (token, password) => signIn('/api/auth/reset-password', { token, password })

  const demoLogin = async () => {
    try {
      await signIn('/api/auth/demo-login')
    } catch {
      // stays signed out
    }
  }

  return (
    <AuthContext.Provider
      value={{
        user, setUser, logout, login, register, demoLogin,
        verifyEmail, resendVerification, forgotPassword, resetPassword,
      }}
    >
      {children}
    </AuthContext.Provider>
  )
}

export const useAuth = () => useContext(AuthContext)
