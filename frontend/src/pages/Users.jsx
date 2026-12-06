import { useEffect, useState } from 'react'
import { Navigate } from 'react-router-dom'
import { Container, Table, Alert } from 'react-bootstrap'
import { SERVER_URL } from '../config'
import { useAuth } from '../context/AuthContext'
import { useLang } from '../context/LanguageContext'

// Admin only (the addresses in the backend's ADMIN_EMAILS setting): every
// account with its workspace. The API refuses anyone else; hiding the page
// here is only for convenience.
export default function Users() {
  const { t } = useLang()
  const { user } = useAuth()
  const [users, setUsers] = useState(null)
  const [error, setError] = useState(null)

  useEffect(() => {
    if (!user?.is_admin) return
    fetch(`${SERVER_URL}/api/admin/users`, { credentials: 'include' })
      .then(async r => {
        const data = await r.json().catch(() => ({}))
        if (!r.ok) throw new Error(data.error || 'Failed to load users')
        setUsers(data)
      })
      .catch(e => setError(e.message))
  }, [user])

  if (!user.is_admin) return <Navigate to="/" replace />

  return (
    <Container>
      <h1 className="mb-3">{t('Users')}</h1>
      {error && <Alert variant="danger">{t(error)}</Alert>}
      {!users ? (
        !error && <p>{t('Loading…')}</p>
      ) : (
        <>
          <p className="text-muted">{t('{n} users', { n: users.length })}</p>
          <Table striped hover responsive size="sm">
            <thead>
              <tr>
                <th>{t('User name')}</th>
                <th>{t('Email')}</th>
                <th>{t('Email confirmed')}</th>
                <th>{t('Workspace')}</th>
                <th>{t('Created')}</th>
              </tr>
            </thead>
            <tbody>
              {users.map(u => (
                <tr key={u.id}>
                  <td>{u.name}</td>
                  <td>{u.email}</td>
                  <td>{u.email_verified ? t('Yes') : t('No')}</td>
                  <td>{u.workspace ? `${u.workspace.name} (${t(u.workspace.role)})` : ''}</td>
                  <td>{u.created_at ? `${u.created_at.slice(0, 16)} UTC` : ''}</td>
                </tr>
              ))}
            </tbody>
          </Table>
        </>
      )}
    </Container>
  )
}
