import { useEffect, useRef, useState } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import { Container, Alert } from 'react-bootstrap'
import { useAuth } from '../context/AuthContext'
import { useLang } from '../context/LanguageContext'

// Target of the link in the confirmation email: /verify-email?token=…
// Confirms the address, signs the user in and goes to the home page.
export default function VerifyEmail() {
  const { t, lang } = useLang()
  const { verifyEmail } = useAuth()
  const navigate = useNavigate()
  const [params] = useSearchParams()
  const [error, setError] = useState(null)
  const started = useRef(false) // StrictMode runs effects twice in development

  useEffect(() => {
    if (started.current) return
    started.current = true
    verifyEmail(params.get('token') || '', lang)
      .then(() => navigate('/', { replace: true }))
      .catch(err => setError(err.message))
  }, [verifyEmail, params, navigate, lang])

  return (
    <Container className="mt-5 text-center" style={{ maxWidth: 420 }}>
      <h1>{t('Email confirmation')}</h1>
      {error ? (
        <>
          <Alert variant="danger">{t(error)}</Alert>
          <Link to="/login">{t('Back to sign in')}</Link>
        </>
      ) : (
        <p>{t('Loading…')}</p>
      )}
    </Container>
  )
}
