import { Button } from 'react-bootstrap'
import aIcon from '../../assets/A.png'
import { useLang } from '../../context/LanguageContext'

export default function Row({ answer, onEdit, onDelete }) {
  const { t } = useLang()
  return (
    <div className="answer-row">
      <img src={aIcon} alt={t('Answer')} className="answer-row-a-icon" />
      <button type="button" className="btn btn-link answer-row-title p-0" onClick={() => onEdit(answer)}>
        {answer.short_desc}
      </button>
      {answer.link && (
        <a href={answer.link} target="_blank" rel="noreferrer" className="answer-row-link">↗</a>
      )}
      <Button type="button" variant="outline-danger" size="sm" aria-label={t('Delete answer')} onClick={() => onDelete(answer.id)}>✕</Button>
    </div>
  )
}
