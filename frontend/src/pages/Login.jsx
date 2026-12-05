import { useState } from 'react'
import { Navigate, useNavigate } from 'react-router-dom'
import { Container, Form, Button, Alert } from 'react-bootstrap'
import { useAuth } from '../context/AuthContext'
import { useLang } from '../context/LanguageContext'

// One page, three modes: 'login' (email and password), 'register' (create an
// account; a confirmation link is emailed) and 'forgot' (email a reset link).
export default function Login() {
  const { t, lang } = useLang()
  const { user, login, register, demoLogin, resendVerification, forgotPassword } = useAuth()
  const navigate = useNavigate()
  const [mode, setMode] = useState('login')
  const [name, setName] = useState('')
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState(null)
  const [notice, setNotice] = useState(null) // { text, vars }
  const [unverified, setUnverified] = useState(false) // offer to resend the link
  const [busy, setBusy] = useState(false)

  if (user) return <Navigate to="/" replace />

  const run = async action => {
    setError(null)
    setNotice(null)
    setBusy(true)
    try {
      await action()
    } catch (err) {
      setError(err.message)
      setUnverified(Boolean(err.data?.verification_required))
    } finally {
      setBusy(false)
    }
  }

  const sentNotice = () => setNotice({ text: 'We sent a confirmation link to {email}. Open it to finish.', vars: { email } })

  const handleSubmit = e => {
    e.preventDefault()
    setUnverified(false)
    run(async () => {
      if (mode === 'register') {
        const data = await register(name, email, password, lang)
        if (data.verification_required) {
          sentNotice()
          setMode('login')
          setPassword('')
        } else navigate('/')
      } else if (mode === 'forgot') {
        await forgotPassword(email, lang)
        setNotice({ text: 'If {email} has an account, a link to reset the password was sent to it.', vars: { email } })
      } else {
        await login(email, password)
        navigate('/')
      }
    })
  }

  const handleResend = () =>
    run(async () => {
      await resendVerification(email, lang)
      setUnverified(false)
      sentNotice()
    })

  const switchMode = next => {
    setMode(next)
    setError(null)
    setNotice(null)
    setUnverified(false)
  }

  const title = { login: 'Sign in', register: 'Create account', forgot: 'Reset password' }[mode]
  const submitLabel = { login: 'Sign in', register: 'Create account', forgot: 'Send reset link' }[mode]

  return (
    <Container className="mt-5" style={{ maxWidth: 420 }}>
      <h1 className="text-center">{t(title)}</h1>
      {notice && <Alert variant="success">{t(notice.text, notice.vars)}</Alert>}
      {error && (
        <Alert variant="danger">
          {t(error)}
          {unverified && (
            <div>
              <Button variant="link" className="p-0" onClick={handleResend} disabled={busy}>
                {t('Send the confirmation link again')}
              </Button>
            </div>
          )}
        </Alert>
      )}
      <Form onSubmit={handleSubmit}>
        {mode === 'register' && (
          <Form.Group className="mb-3" controlId="login-name">
            <Form.Label>{t('Name')}</Form.Label>
            <Form.Control value={name} onChange={e => setName(e.target.value)} autoComplete="name" required />
          </Form.Group>
        )}
        <Form.Group className="mb-3" controlId="login-email">
          <Form.Label>{t('Email')}</Form.Label>
          <Form.Control
            type="email"
            value={email}
            onChange={e => setEmail(e.target.value)}
            autoComplete="email"
            required
          />
        </Form.Group>
        {mode !== 'forgot' && (
          <Form.Group className="mb-3" controlId="login-password">
            <Form.Label>{t('Password')}</Form.Label>
            <Form.Control
              type="password"
              value={password}
              onChange={e => setPassword(e.target.value)}
              autoComplete={mode === 'register' ? 'new-password' : 'current-password'}
              minLength={mode === 'register' ? 8 : undefined}
              required
            />
            {mode === 'register' && <Form.Text>{t('At least 8 characters.')}</Form.Text>}
          </Form.Group>
        )}
        <Button type="submit" className="w-100" disabled={busy}>
          {t(submitLabel)}
        </Button>
      </Form>
      <div className="text-center mt-3">
        {mode === 'login' ? (
          <>
            <Button variant="link" onClick={() => switchMode('register')}>{t('Create a new account')}</Button>
            <Button variant="link" onClick={() => switchMode('forgot')}>{t('Forgot password?')}</Button>
            <Button variant="link" onClick={demoLogin}>{t('Sign in as Demo user')}</Button>
          </>
        ) : (
          <Button variant="link" onClick={() => switchMode('login')}>
            {mode === 'register' ? t('I already have an account') : t('Back to sign in')}
          </Button>
        )}
      </div>
    </Container>
  )
}
