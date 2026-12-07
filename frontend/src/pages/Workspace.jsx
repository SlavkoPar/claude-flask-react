import { useEffect, useState } from 'react'
import { Container, Form, Button, Alert, Badge } from 'react-bootstrap'
import { SERVER_URL } from '../config'
import { useAuth } from '../context/AuthContext'
import { useLang } from '../context/LanguageContext'

// The signed-in user's workspace. The owner edits the list of members here
// (add, remove, rename) and saves it as a whole; a member sees it read-only;
// a user without a workspace creates one (name and members).
export default function Workspace() {
  const { t, lang } = useLang()
  const { user, setUser } = useAuth()
  const [name, setName] = useState('')
  const [workspace, setWorkspace] = useState(undefined) // undefined: loading, null: none
  const [members, setMembers] = useState([])
  const [error, setError] = useState(null)
  const [errorDetail, setErrorDetail] = useState(null) // the member address an error is about
  const [saved, setSaved] = useState(false)
  const [loadFailed, setLoadFailed] = useState(false)
  const [busy, setBusy] = useState(false)

  const show = data => {
    setWorkspace(data.workspace)
    setMembers((data.workspace?.members || []).map(m => ({ ...m })))
  }

  useEffect(() => {
    fetch(`${SERVER_URL}/api/workspace`, { credentials: 'include' })
      .then(async r => {
        const data = await r.json().catch(() => ({}))
        if (!r.ok) throw new Error(data.error || 'Failed to load the workspace')
        show(data)
      })
      .catch(e => {
        setWorkspace(null)
        setLoadFailed(true)
        setError(e.message)
      })
  }, [])

  const setMember = (i, field, value) => {
    setSaved(false)
    setMembers(list => list.map((m, j) => (j === i ? { ...m, [field]: value } : m)))
  }

  const save = async e => {
    e.preventDefault()
    setError(null)
    setErrorDetail(null)
    setSaved(false)
    setBusy(true)
    try {
      const r = await fetch(`${SERVER_URL}/api/workspace${workspace ? '/members' : ''}`, {
        method: workspace ? 'PUT' : 'POST',
        credentials: 'include',
        headers: { 'Content-Type': 'application/json' },
        // Rows left completely empty are not members.
        body: JSON.stringify({
          lang,
          ...(workspace ? {} : { name }),
          members: members
            .filter(m => m.name.trim() || m.email.trim())
            .map(m => ({ name: m.name, email: m.email })),
        }),
      })
      const data = await r.json().catch(() => ({}))
      if (!r.ok) {
        setError(data.error || 'Failed to save the members')
        setErrorDetail(data.detail || null)
        return
      }
      show(data)
      setSaved(true)
      // The header menu shows the workspace from the signed-in user.
      const { id, name: workspaceName, role } = data.workspace
      setUser({ ...user, workspace: { id, name: workspaceName, role } })
    } catch {
      setError('Failed to save the members')
    } finally {
      setBusy(false)
    }
  }

  if (workspace === undefined) return <Container><p>{t('Loading…')}</p></Container>

  const isOwner = !workspace || workspace.role === 'owner' // without a workspace: about to create one

  return (
    <Container style={{ maxWidth: 640 }}>
      <h1 className="mb-3">{t('Workspace')}{workspace ? `: ${workspace.name}` : ''}</h1>
      {error && (
        <Alert variant="danger">
          {t(error)}
          {errorDetail && `: ${errorDetail}`}
        </Alert>
      )}
      {saved && <Alert variant="success">{t('The members were saved')}</Alert>}
      {!loadFailed && (
        <>
          {workspace ? (
            <p className="text-muted">
              {t('Owner')}: {workspace.owner.name} ({workspace.owner.email})
            </p>
          ) : (
            <p className="text-muted">{t('You are not in a workspace yet. Create one here.')}</p>
          )}
          {isOwner ? (
            <Form onSubmit={save}>
              {!workspace && (
                <Form.Group className="mb-3" controlId="workspace-name">
                  <Form.Label>{t('Workspace name')}</Form.Label>
                  <Form.Control value={name} onChange={e => setName(e.target.value)} required />
                </Form.Group>
              )}
              <h2 className="h5">{t('Workspace members')}</h2>
              {members.map((m, i) => (
                <div key={i} className="d-flex gap-2 mb-2 align-items-center">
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
                  <Badge bg={m.joined ? 'success' : 'secondary'} style={{ minWidth: 80 }}>
                    {m.joined ? t('joined') : t('invited')}
                  </Badge>
                  <Button
                    variant="outline-secondary"
                    aria-label={t('Remove member')}
                    title={t('Remove member')}
                    onClick={() => {
                      setSaved(false)
                      setMembers(list => list.filter((_, j) => j !== i))
                    }}
                  >
                    ×
                  </Button>
                </div>
              ))}
              <div className="mb-3">
                <Button
                  variant="outline-primary"
                  size="sm"
                  onClick={() => setMembers(list => [...list, { name: '', email: '', joined: false }])}
                >
                  {t('Add member')}
                </Button>
                <Form.Text className="d-block">
                  {t('Members join the workspace when they create an account with the email entered here.')}
                </Form.Text>
              </div>
              <Button type="submit" disabled={busy}>{workspace ? t('Save') : t('Create a workspace')}</Button>
            </Form>
          ) : members.length === 0 ? (
            <p>{t('No members')}</p>
          ) : (
            <ul aria-label={t('Workspace members')}>
              {members.map(m => (
                <li key={m.email}>
                  {m.name} ({m.email}){!m.joined && ` – ${t('invited')}`}
                </li>
              ))}
            </ul>
          )}
        </>
      )}
    </Container>
  )
}
