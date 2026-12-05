import { useState } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import { Container, Form, Button, Alert } from 'react-bootstrap'
import { useAuth } from '../context/AuthContext'
import { useLang } from '../context/LanguageContext'

// Target of the link in the reset email: /reset-password?token=…
// Sets the new password, signs the user in and goes to the home page.
export default function ResetPassword() {
  const { t } = useLang()
  const { resetPassword } = useAuth()
  const navigate = useNavigate()
  const [params] = useSearchParams()
  const [password, setPassword] = useState('')
  const [error, setError] = useState(null)
  const [busy, setBusy] = useState(false)

  const handleSubmit = async e => {
    e.preventDefault()
    setError(null)
    setBusy(true)
    try {
      await resetPassword(params.get('token') || '', password)
      navigate('/', { replace: true })
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <Container className="mt-5" style={{ maxWidth: 420 }}>
      <h1 className="text-center">{t('Reset password')}</h1>
      {error && <Alert variant="danger">{t(error)}</Alert>}
      <Form onSubmit={handleSubmit}>
        <Form.Group className="mb-3" controlId="reset-password">
          <Form.Label>{t('New password')}</Form.Label>
          <Form.Control
            type="password"
            value={password}
            onChange={e => setPassword(e.target.value)}
            autoComplete="new-password"
            minLength={8}
            required
          />
          <Form.Text>{t('At least 8 characters.')}</Form.Text>
        </Form.Group>
        <Button type="submit" className="w-100" disabled={busy}>
          {t('Save')}
        </Button>
      </Form>
      <div className="text-center mt-3">
        <Link to="/login">{t('Back to sign in')}</Link>
      </div>
    </Container>
  )
}
