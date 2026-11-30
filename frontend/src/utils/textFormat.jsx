import { Fragment } from 'react'

// File types the document upload accepts — keep in sync with TEXT_EXTENSIONS
// in backend/database/claude_client.py.
export const UPLOAD_ACCEPT =
  '.pdf,.txt,.md,.markdown,.rst,.csv,.tsv,.json,.xml,.html,.htm,.yaml,.yml,.ini,.log'

export function downloadLabel(filename) {
  return !filename || /\.pdf$/i.test(filename) ? 'Download original PDF' : 'Download original file'
}

// PDF-derived document content is stored/returned as JSON `{"filename", "pages":
// [...]}`; documents created directly hold plain text. Returns the text to
// display or edit either way — real `\n`s instead of a one-line JSON blob.
export function extractDisplayText(content) {
  try {
    const parsed = JSON.parse(content)
    if (parsed && typeof parsed === 'object' && Array.isArray(parsed.pages)) {
      return parsed.pages.join('\n\n')
    }
  } catch {
    // not JSON — plain text content
  }
  return content
}

// Renders `\n`-separated text as <br>-separated lines, collapsing other
// runs of whitespace (PDF extraction leaves stray spaces/tabs) to one space.
export function withLineBreaks(text) {
  return text
    .split(/\n+/)
    .map(line => line.replace(/\s+/g, ' ').trim())
    .filter(Boolean)
    .map((line, i) => (
      <Fragment key={i}>
        {i > 0 && <br />}
        {line}
      </Fragment>
    ))
}
