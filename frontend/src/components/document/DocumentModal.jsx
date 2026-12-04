import { useEffect, useRef, useState } from 'react'
import { Modal, Form, Button, Alert, Spinner } from 'react-bootstrap'
import { SERVER_URL } from '../../config'
import { extractDisplayText, withLineBreaks, UPLOAD_ACCEPT, downloadLabel } from '../../utils/textFormat'
import { useLang } from '../../context/LanguageContext'

async function fetchDocument(id) {
  const res = await fetch(`${SERVER_URL}/api/documents/${id}`, { credentials: 'include' })
  if (!res.ok) throw new Error('Failed to load document')
  return res.json()
}

async function saveDocument(document, values, pdfFile) {
  const isEdit = Boolean(document?.id)
  const formData = new FormData()
  formData.append('description', values.description)
  formData.append('content', values.content)
  formData.append('link', values.link)
  formData.append('group_id', values.group_id)
  if (pdfFile) formData.append('file', pdfFile)
  const res = await fetch(
    isEdit ? `${SERVER_URL}/api/documents/${document.id}` : `${SERVER_URL}/api/documents`,
    {
      method: isEdit ? 'PUT' : 'POST',
      credentials: 'include',
      body: formData,
    }
  )
  const data = await res.json()
  if (!res.ok) throw Object.assign(new Error(data.error), { values: data.values })
  return data
}

async function extractPdf(file) {
  const formData = new FormData()
  formData.append('file', file)
  const res = await fetch(`${SERVER_URL}/api/documents/extract-pdf`, {
    method: 'POST',
    credentials: 'include',
    body: formData,
  })
  const data = await res.json()
  if (!res.ok) throw new Error(data.error || 'Failed to read file')
  return data.content // the suggested group is ignored here: an existing document keeps its group
}

export default function DocumentModal({ document, readOnly = false, onSaved, onClose }) {
  const { t } = useLang()
  const [values, setValues] = useState({ description: '', content: '', link: '', group_id: '' })
  const [groupOptions, setGroupOptions] = useState([])
  const [hasPdf, setHasPdf] = useState(false)
  const [storedFilename, setStoredFilename] = useState(null)
  const [pdfFile, setPdfFile] = useState(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(null)
  const [saving, setSaving] = useState(false)
  const [extracting, setExtracting] = useState(false)
  const initialValuesRef = useRef(values)
  const isDirty = pdfFile || JSON.stringify(values) !== JSON.stringify(initialValuesRef.current)

  useEffect(() => {
    fetch(`${SERVER_URL}/api/groups/options`, { credentials: 'include' })
      .then(r => r.json())
      .then(setGroupOptions)
  }, [])

  useEffect(() => {
    if (!document?.id) {
      setLoading(false)
      return
    }
    fetchDocument(document.id)
      .then(full => {
        const next = {
          description: full.description || '',
          content: extractDisplayText(full.content || ''),
          link: full.link || '',
          group_id: full.group_id != null ? String(full.group_id) : '',
        }
        initialValuesRef.current = next
        setValues(next)
        setHasPdf(full.has_pdf)
        setStoredFilename(full.pdf_filename)
      })
      .catch(e => setError(e.message))
      .finally(() => setLoading(false))
  }, [document])

  const handleSubmit = async e => {
    e.preventDefault()
    e.stopPropagation()
    setSaving(true)
    setError(null)
    try {
      await saveDocument(document, values, pdfFile)
      onSaved()
    } catch (err) {
      setError(err.message)
      if (err.values) setValues(v => ({ ...v, ...err.values }))
    } finally {
      setSaving(false)
    }
  }

  const handleFileChange = async e => {
    const file = e.target.files?.[0]
    e.target.value = ''
    if (!file) return
    setPdfFile(file)
    setExtracting(true)
    setError(null)
    try {
      const content = await extractPdf(file)
      setValues(v => ({ ...v, content: extractDisplayText(content) }))
    } catch (err) {
      setError(err.message)
    } finally {
      setExtracting(false)
    }
  }

  return (
    <Modal show onHide={onClose} dialogClassName="document-modal" centered>
      <Modal.Header closeButton>
        <Modal.Title>{readOnly ? t('View document') : document ? t('Edit document') : t('Upload document')}</Modal.Title>
      </Modal.Header>
      <Form onSubmit={handleSubmit}>
        <Modal.Body className="document-modal-body">
          {error && <Alert variant="danger">{t(error)}</Alert>}
          {loading ? (
            <Spinner animation="border" size="sm" />
          ) : (
            <>
              <Form.Group className="mb-3">
                <Form.Label>{t('Description')}</Form.Label>
                <Form.Control
                  className="form-input"
                  value={values.description}
                  onChange={e => setValues(v => ({ ...v, description: e.target.value }))}
                  readOnly={readOnly}
                  autoFocus
                />
              </Form.Group>
              <Form.Group className="mb-3">
                <Form.Label>{t('Group')}</Form.Label>
                <Form.Select
                  className="form-input"
                  value={values.group_id}
                  onChange={e => setValues(v => ({ ...v, group_id: e.target.value }))}
                  disabled={readOnly}
                >
                  <option value="">{t('Select a group…')}</option>
                  {groupOptions.map(o => (
                    <option key={o.id} value={o.id}>{o.name}</option>
                  ))}
                </Form.Select>
              </Form.Group>
              {!readOnly && (
                <Form.Group className="mb-3">
                  <Form.Label>{t('Upload PDF or text file')}</Form.Label>
                  <Form.Control
                    type="file"
                    accept={UPLOAD_ACCEPT}
                    className="form-input"
                    onChange={handleFileChange}
                    disabled={extracting}
                  />
                  {extracting && <div className="text-muted small mt-1">{t('Extracting text…')}</div>}
                  {pdfFile && <div className="text-muted small mt-1">{t('Selected')}: {pdfFile.name}</div>}
                </Form.Group>
              )}
              {hasPdf && document?.id && (
                <div className="mb-3">
                  <a href={`${SERVER_URL}/api/documents/${document.id}/pdf`} target="_blank" rel="noreferrer">
                    {t(downloadLabel(storedFilename))}
                  </a>
                </div>
              )}
              <Form.Group className="mb-3">
                <Form.Label>{t('Content')}</Form.Label>
                <div className="form-input document-content-display">
                  {withLineBreaks(values.content)}
                </div>
              </Form.Group>
              <Form.Group className="mb-3">
                <Form.Label>{t('Link')}</Form.Label>
                <Form.Control
                  className="form-input"
                  value={values.link}
                  onChange={e => setValues(v => ({ ...v, link: e.target.value }))}
                  readOnly={readOnly}
                />
              </Form.Group>
            </>
          )}
        </Modal.Body>
        {!readOnly && isDirty && (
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
