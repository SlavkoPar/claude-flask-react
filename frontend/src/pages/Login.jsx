import { useState } from 'react'
import { Navigate, useNavigate } from 'react-router-dom'
import { Container, Form, Button, Alert } from 'react-bootstrap'
import { useAuth } from '../context/AuthContext'
import { useLang } from '../context/LanguageContext'

// One page, three modes: 'login' (email and password), 'register' (create an
// account; a confirmation link is emailed) and 'forgot' (email a reset link).
// In 'register' the user may also create a workspace and list its members.
// Someone listed as a member signs up without a workspace and joins that one.
export default function Login() {
  const { t, lang } = useLang()
  const { user, login, register, demoLogin, resendVerification, forgotPassword } = useAuth()
  const navigate = useNavigate()
  const [mode, setMode] = useState('login')
  const [name, setName] = useState('')
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [withWorkspace, setWithWorkspace] = useState(false)
  const [workspaceName, setWorkspaceName] = useState('')
  const [members, setMembers] = useState([{ name: '', email: '' }])
  const [error, setError] = useState(null)
  const [errorDetail, setErrorDetail] = useState(null) // the member address an error is about
  const [notice, setNotice] = useState(null) // { text, vars }
  const [unverified, setUnverified] = useState(false) // offer to resend the link
  const [busy, setBusy] = useState(false)

  if (user) return <Navigate to="/" replace />

  const run = async action => {
    setError(null)
    setErrorDetail(null)
    setNotice(null)
    setBusy(true)
    try {
      await action()
    } catch (err) {
      setError(err.message)
      setErrorDetail(err.data?.detail || null)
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
        // Rows left completely empty are not members.
        const workspace = withWorkspace
          ? { name: workspaceName, members: members.filter(m => m.name.trim() || m.email.trim()) }
          : null
        const data = await register(name, email, password, lang, workspace)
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

  const setMember = (i, field, value) =>
    setMembers(list => list.map((m, j) => (j === i ? { ...m, [field]: value } : m)))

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
          {errorDetail && `: ${errorDetail}`}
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
        {mode === 'register' && (
          <>
            <Form.Check
              className="mb-3"
              id="login-with-workspace"
              label={t('Create a workspace')}
              checked={withWorkspace}
              onChange={e => setWithWorkspace(e.target.checked)}
            />
            {withWorkspace && (
              <>
                <Form.Group className="mb-3" controlId="login-workspace-name">
                  <Form.Label>{t('Workspace name')}</Form.Label>
                  <Form.Control value={workspaceName} onChange={e => setWorkspaceName(e.target.value)} required />
                </Form.Group>
                <Form.Label>{t('Workspace members')}</Form.Label>
                {members.map((m, i) => (
                  <div key={i} className="d-flex gap-2 mb-2">
                    <Form.Control
                      placeholder={t('Member name')}
                      aria-label={t('Member name')}
                      value={m.name}
                      onChange={e => setMember(i, 'name', e.target.value)}
                    />
                    <Form.Control
                      type="email"
                      placeholder={t('Email')}
                      aria-label={t('Email')}
                      value={m.email}
                      onChange={e => setMember(i, 'email', e.target.value)}
                    />
                    <Button
                      variant="outline-secondary"
                      aria-label={t('Remove member')}
                      title={t('Remove member')}
                      onClick={() => setMembers(list => list.filter((_, j) => j !== i))}
                    >
                      ×
                    </Button>
                  </div>
                ))}
                <div className="mb-3">
                  <Button
                    variant="outline-primary"
                    size="sm"
                    onClick={() => setMembers(list => [...list, { name: '', email: '' }])}
                  >
                    {t('Add member')}
                  </Button>
                  <Form.Text className="d-block">
                    {t('Members join the workspace when they create an account with the email entered here.')}
                  </Form.Text>
                </div>
              </>
            )}
          </>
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
