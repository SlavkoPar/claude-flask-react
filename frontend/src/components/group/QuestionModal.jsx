import { useEffect, useRef, useState } from 'react'
import { Modal, Form, Button, Alert } from 'react-bootstrap'
import { SERVER_URL } from '../../config'
import AssignedAnswersSection from './AssignedAnswersSection'
import { useLang } from '../../context/LanguageContext'

async function saveQuestion(groupId, question, values, lang) {
  const isEdit = Boolean(question?.id)
  const res = await fetch(
    isEdit ? `${SERVER_URL}/api/questions/${question.id}` : `${SERVER_URL}/api/questions`,
    {
      method: isEdit ? 'PUT' : 'POST',
      headers: { 'Content-Type': 'application/json' },
      credentials: 'include',
      // lang: a new question is taken to be written in the selected language
      body: JSON.stringify(isEdit ? values : { ...values, group_id: groupId, lang }),
    }
  )
  const data = await res.json()
  if (!res.ok) throw Object.assign(new Error(data.error), { values: data.values })
  return data
}

export default function QuestionModal({ groupId, question, onSaved, onClose }) {
  const { t, lang } = useLang()
  const [values, setValues] = useState({
    text: question?.text || '',
    description: question?.description || '',
  })
  const [error, setError] = useState(null)
  const [saving, setSaving] = useState(false)
  const initialValuesRef = useRef(values)
  const [hits, setHits] = useState([]) // who asked the question and when

  useEffect(() => {
    if (!question?.id) return
    fetch(`${SERVER_URL}/api/questions/${question.id}/hits`, { credentials: 'include' })
      .then(r => (r.ok ? r.json() : []))
      .then(setHits)
      .catch(() => {})
  }, [question?.id])
  const isDirty = JSON.stringify(values) !== JSON.stringify(initialValuesRef.current)

  const handleSubmit = async e => {
    e.preventDefault()
    e.stopPropagation()
    setSaving(true)
    setError(null)
    try {
      await saveQuestion(groupId, question, values, lang)
      onSaved()
    } catch (err) {
      setError(err.message)
      if (err.values) setValues(v => ({ ...v, ...err.values }))
    } finally {
      setSaving(false)
    }
  }

  return (
    <Modal show onHide={onClose} dialogClassName="question-modal" centered>
      <Modal.Header closeButton>
        <Modal.Title>{question ? t('Edit question') : t('Add question')}</Modal.Title>
      </Modal.Header>
      <Form onSubmit={handleSubmit}>
        <Modal.Body className="question-modal-body">
          {error && <Alert variant="danger">{t(error)}</Alert>}
          <Form.Group className="mb-3">
            <Form.Label>{t('Text')}</Form.Label>
            <Form.Control
              value={values.text}
              onChange={e => setValues(v => ({ ...v, text: e.target.value }))}
              autoFocus
            />
          </Form.Group>
          <Form.Group className="mb-3">
            <Form.Label>{t('Description')}</Form.Label>
            <Form.Control
              as="textarea"
              rows={3}
              value={values.description}
              onChange={e => setValues(v => ({ ...v, description: e.target.value }))}
            />
          </Form.Group>
          {question?.id && (
            <div className="mb-3">
              <h5 className="mb-1">{t('Asked {n} times', { n: hits.length })}</h5>
              {hits.length > 0 && (
                <ul className="question-hits small mb-0">
                  {hits.map(h => (
                    <li key={h.id}>
                      {h.user_name}, {new Date(h.created_at.replace(' ', 'T') + 'Z').toLocaleString(lang)}
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )}
          {question?.id ? (
            <AssignedAnswersSection questionId={question.id} />
          ) : (
            <div className="text-muted small">{t('Save the question first to assign answers.')}</div>
          )}
        </Modal.Body>
        {isDirty && (
          <Modal.Footer>
            <Button
              type="button"
              variant="outline-secondary"
              onClick={() => setValues(initialValuesRef.current)}
            >
              {t('Cancel')}
            </Button>
            <Button type="submit" variant="primary" disabled={saving}>{t('Save')}</Button>
          </Modal.Footer>
        )}
      </Form>
    </Modal>
  )
}
