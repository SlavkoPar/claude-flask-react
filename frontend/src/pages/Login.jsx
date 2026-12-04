import { Container, Button } from 'react-bootstrap'
import { SERVER_URL } from '../config'
import { useLang } from '../context/LanguageContext'

export default function Login() {
  const { t } = useLang()
  return (
    <Container className="text-center mt-5">
      <h1>{t('Sign in')}</h1>
      <p>{t('You need to sign in to continue.')}</p>
      <Button variant="outline-secondary" href={`${SERVER_URL}/auth/google`}>
        {t('Sign in with Google')}
      </Button>
    </Container>
  )
}
