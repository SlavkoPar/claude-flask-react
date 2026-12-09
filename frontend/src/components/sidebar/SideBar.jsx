import { useRef, useState } from 'react'
import { Button } from 'react-bootstrap'
import { SERVER_URL } from '../../config'
import AsyncAutocomplete from '../common/AsyncAutocomplete'
import { withLineBreaks } from '../../utils/textFormat'
import { useLang } from '../../context/LanguageContext'

// lang: only the questions written in the selected language are listed.
async function searchQuestions(q, lang) {
  const params = new URLSearchParams({ q, lang })
  const res = await fetch(`${SERVER_URL}/api/questions/search?${params.toString()}`, { credentials: 'include' })
  if (!res.ok) throw new Error('Failed to search questions')
  const data = await res.json()
  return data.map(q => ({ id: q.id, label: q.text }))
}

async function searchDocuments(q) {
  const params = new URLSearchParams({ q })
  const res = await fetch(`${SERVER_URL}/api/documents/search?${params.toString()}`, { credentials: 'include' })
  if (!res.ok) throw new Error('Failed to search documents')
  return res.json()
}

async function createQuestionFromFilter(text, lang) {
  const res = await fetch(`${SERVER_URL}/api/questions/from-filter`, {
    method: 'POST',
    credentials: 'include',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ text, lang }),
  })
  const data = await res.json().catch(() => ({}))
  // A refused request may still have paid for a Claude call: keep its usage.
  if (!res.ok) throw Object.assign(new Error(data.error || 'Failed to save question'), { usage: data.usage })
  return data
}

async function askQuestion(text, lang) {
  const res = await fetch(`${SERVER_URL}/api/questions/ask`, {
    method: 'POST',
    credentials: 'include',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ text, lang }),
  })
  const data = await res.json().catch(() => ({}))
  if (!res.ok) throw new Error(data.error || 'Failed to save question')
  return data
}

// Claude answers a question that has no saved answer, from the closest
// documents. Resolves to { reply, saved, usage }; saved = the answer was found
// in a document and is now a saved answer of the question.
async function askClaude(questionId, lang) {
  const res = await fetch(`${SERVER_URL}/api/questions/${questionId}/claude-answer`, {
    method: 'POST',
    credentials: 'include',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ lang }),
  })
  if (!res.ok) throw new Error('Failed to get a chat answer')
  return res.json()
}

async function fetchCandidateAnswers(questionId) {
  const res = await fetch(`${SERVER_URL}/api/questions/${questionId}/candidate-answers`, { credentials: 'include' })
  if (!res.ok) throw new Error('Failed to load candidate answers')
  return res.json()
}

// Records that the user asked this saved question (who and when).
function recordHit(questionId) {
  fetch(`${SERVER_URL}/api/questions/${questionId}/hits`, { method: 'POST', credentials: 'include' }).catch(() => {})
}

async function markFixed(questionId, answerId) {
  const res = await fetch(`${SERVER_URL}/api/questions/${questionId}/answers/${answerId}/fixed`, {
    method: 'POST',
    credentials: 'include',
  })
  if (!res.ok) throw new Error('Failed to mark answer fixed')
}

async function markNotFixed(questionId, answerId) {
  const res = await fetch(`${SERVER_URL}/api/questions/${questionId}/answers/${answerId}/not-fixed`, {
    method: 'POST',
    credentials: 'include',
  })
  if (!res.ok) throw new Error('Failed to mark answer not fixed')
}

export default function SideBar({ open, onClose }) {
  const { t, lang } = useLang()
  // The autocomplete keeps the callbacks it was created with, so they read
  // the current language through a ref instead of a (stale) closure.
  const langRef = useRef(lang)
  langRef.current = lang
  const [question, setQuestion] = useState(null)
  const [candidates, setCandidates] = useState([])
  const [index, setIndex] = useState(0)
  const [error, setError] = useState(null)
  const [chatReply, setChatReply] = useState(null)
  const [chatLoading, setChatLoading] = useState(false)
  const [resolved, setResolved] = useState(false)
  const filterRef = useRef('')
  const typedRef = useRef('')
  const [typed, setTyped] = useState('')
  const [asking, setAsking] = useState(false)
  // What the Claude calls of the current search cost: { usd, tokens, priced }.
  // null until Claude has been called (a search answered from saved
  // questions and answers costs nothing).
  const [cost, setCost] = useState(null)

  // usage: { input_tokens, output_tokens, cost_usd } from the API.
  const addCost = usage => {
    if (!usage) return
    setCost(c => ({
      usd: (c?.usd || 0) + (usage.cost_usd || 0),
      tokens: (c?.tokens || 0) + usage.input_tokens + usage.output_tokens,
      priced: (c?.priced ?? true) && usage.cost_usd != null,
    }))
  }

  // A question with no candidate answers: ask Claude. An answer it finds in
  // a document is saved on the server, so the candidates are loaded again and
  // it is shown like any saved answer (and is free the next time). An answer
  // from Claude's general knowledge is only displayed.
  const askClaudeFor = questionId => {
    setChatReply(null)
    setChatLoading(true)
    askClaude(questionId, langRef.current)
      .then(async data => {
        addCost(data.usage)
        const saved = data.saved ? await fetchCandidateAnswers(questionId) : []
        const at = saved.findIndex(a => a.id === data.answer_id)
        if (at >= 0) {
          setCandidates(saved)
          setIndex(at)
          setResolved(false)
        } else setChatReply(data.reply)
      })
      .catch(() => setChatReply(null))
      .finally(() => setChatLoading(false))
  }

  // alreadyCounted: the question comes from "Ask", which recorded the hit on the server.
  const handleSelectQuestion = (option, alreadyCounted = false) => {
    if (!option) return
    if (alreadyCounted !== true) recordHit(option.id)
    setCost(null)
    setQuestion(option)
    setIndex(0)
    setChatReply(null)
    setResolved(false)
    fetchCandidateAnswers(option.id)
      .then(result => {
        setCandidates(result)
        if (result.length === 0) askClaudeFor(option.id)
      })
      .catch(e => setError(e.message))
  }

  // No question matched the typed filter — fall back to a document match, and
  // if one satisfies the search, save the filter itself as a new question so
  // its (vector-searched) candidate answers can be shown and acted on normally.
  const handleQuestionResults = options => {
    const filter = filterRef.current
    if (options.length > 0 || !filter) return
    searchDocuments(filter)
      .then(docs => {
        if (docs.length === 0) return
        setCost(null)
        return createQuestionFromFilter(filter, langRef.current).then(newQuestion => {
          addCost(newQuestion.usage)
          setQuestion({ id: newQuestion.id, label: newQuestion.text })
          setIndex(0)
          setChatReply(null)
          setResolved(false)
          return fetchCandidateAnswers(newQuestion.id).then(result => {
            setCandidates(result)
            if (result.length === 0) askClaudeFor(newQuestion.id)
          })
        })
      })
      .catch(e => {
        addCost(e.usage)
        setError(e.message)
      })
  }

  // Explicit "Ask": always saves the question as typed (the automatic path
  // above only saves one when a document matches it), then shows its candidate
  // answers, falling back to Claude grounded on the best-matching document.
  const handleAsk = async () => {
    const text = typedRef.current.trim()
    if (!text || asking) return
    setAsking(true)
    setError(null)
    try {
      const saved = await askQuestion(text, langRef.current)
      handleSelectQuestion({ id: saved.id, label: saved.text }, true)
    } catch (e) {
      setError(e.message)
    } finally {
      setAsking(false)
    }
  }

  const current = candidates[index]

  const handleNotFixed = async () => {
    try {
      await markNotFixed(question.id, current.id)
      setIndex(i => (i + 1) % candidates.length)
    } catch (e) {
      setError(e.message)
    }
  }

  const handleFixed = async () => {
    try {
      await markFixed(question.id, current.id)
      setResolved(true)
    } catch (e) {
      setError(e.message)
    }
  }

  return (
    <>
      {open && <div className="sidebar-backdrop" onClick={onClose} />}
      <div className={`sidebar-panel ${open ? 'sidebar-panel-open' : ''}`}>
        <div className="d-flex justify-content-between align-items-center mb-3">
          <h5 className="mb-0">{t('Search')}</h5>
          <Button variant="outline-secondary" size="sm" onClick={onClose}>{t('Close')}</Button>
        </div>
        {error && <div className="text-danger small mb-2">{t(error)}</div>}
        <AsyncAutocomplete
          className="form-input mb-2"
          placeholder={t('Filter questions')}
          fetchOptions={q => searchQuestions(q, langRef.current)}
          onSelect={handleSelectQuestion}
          onInputChange={q => { filterRef.current = q }}
          onType={text => { typedRef.current = text; setTyped(text) }}
          onResults={handleQuestionResults}
          requireSelection
        />
        <div className="d-flex align-items-center gap-2 mb-3">
          <Button variant="primary" size="sm" onClick={handleAsk} disabled={!typed.trim() || asking}>
            {asking ? t('Saving…') : t('Ask')}
          </Button>
          <span className="text-muted small">{t('Saves the question as typed and looks for an answer.')}</span>
        </div>

        {question && (
          <div className="small mb-2">
            <strong>{t('Answer for question:')}</strong> {question.label}
          </div>
        )}

        {cost && (
          <div className="text-muted small mb-2">
            {cost.priced
              ? t('Claude cost of this search: ${usd} ({tokens} tokens)', {
                  usd: cost.usd.toFixed(4),
                  tokens: cost.tokens,
                })
              : t('Claude used {tokens} tokens for this search', { tokens: cost.tokens })}
          </div>
        )}

        {question && chatLoading && <div className="text-muted small mb-2">{t('Asking Claude…')}</div>}
        {question && !chatLoading && chatReply && (
          <div className="sidebar-answer-card mb-2">
            <div className="text-muted small mb-1">{t("Claude's answer")}</div>
            <div className="small">{withLineBreaks(chatReply)}</div>
          </div>
        )}

        {!question ? (
          <div className="text-muted small">{t('Select a question above.')}</div>
        ) : candidates.length === 0 ? (
          !chatLoading && !chatReply && <div className="text-muted small">{t('No matching answers found.')}</div>
        ) : (
          <div className="sidebar-answer-card">
            <div className="text-muted small mb-1">
              {resolved ? t('Marked as fixed') : t('Answer {n} of {total}', { n: index + 1, total: candidates.length })}
            </div>
            <div className="answer-row-title mb-2">
              {current.description}
              {current.link && (
                <a href={current.link} target="_blank" rel="noreferrer" className="answer-row-link">↗</a>
              )}
            </div>
            {!resolved && (
              <div className="d-flex gap-2">
                <Button variant="success" size="sm" onClick={handleFixed}>{t('Fixed')}</Button>
                <Button variant="outline-danger" size="sm" onClick={handleNotFixed}>{t('Not Fixed')}</Button>
                {/* When none of the offered answers fits: Claude reads the documents. */}
                <Button
                  variant="outline-primary"
                  size="sm"
                  className="ms-auto"
                  onClick={() => askClaudeFor(question.id)}
                  disabled={chatLoading}
                  title={t('Claude looks for the answer in the documents and saves it.')}
                >
                  {t('Ask Claude')}
                </Button>
              </div>
            )}
            {current.related_documents?.length > 0 && (
              <div className="sidebar-related-documents">
                <div className="text-muted small mb-1">{t('Related document')}</div>
                {current.related_documents.map(doc => (
                  <div key={doc.id} className="sidebar-related-document small">
                    <div>
                      <span className="title">{doc.description}</span>
                      {doc.link && (
                        <a href={doc.link} target="_blank" rel="noreferrer" className="answer-row-link"> ↗</a>
                      )}
                    </div>
                    <div className="sidebar-related-document-snippet">{withLineBreaks(doc.snippet)}</div>
                  </div>
                ))}
              </div>
            )}
          </div>
        )}
      </div>
    </>
  )
}
