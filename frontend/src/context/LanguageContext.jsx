import { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react'
import en from '../i18n/en'
import es from '../i18n/es'
import sr from '../i18n/sr'

export const LANGUAGES = [
  { code: 'sr', label: 'Srpski' },
  { code: 'en', label: 'English' },
  { code: 'es', label: 'Español' },
]
const DICTIONARIES = { en, es, sr }
const DEFAULT_LANGUAGE = 'sr'
const STORAGE_KEY = 'knowledge.lang'

function storedLanguage() {
  try {
    const saved = window.localStorage.getItem(STORAGE_KEY)
    if (saved && DICTIONARIES[saved]) return saved
  } catch {
    // storage unavailable (private mode): fall back to the default
  }
  return DEFAULT_LANGUAGE
}

const LanguageContext = createContext()

export function LanguageProvider({ children }) {
  const [lang, setLangState] = useState(storedLanguage)

  useEffect(() => {
    document.documentElement.setAttribute('lang', lang)
  }, [lang])

  const setLang = useCallback(code => {
    if (!DICTIONARIES[code]) return
    setLangState(code)
    try {
      window.localStorage.setItem(STORAGE_KEY, code)
    } catch {
      // not persisted; the choice still applies until the page is reloaded
    }
  }, [])

  // t('English text') returns the text in the current language. The English
  // text itself is the key, so anything without a translation (including
  // error messages coming from the server) is shown unchanged. Placeholders
  // like {name} are filled in from `vars`.
  const t = useCallback((key, vars) => {
    if (typeof key !== 'string') return key
    let text = DICTIONARIES[lang][key] ?? en[key] ?? key
    if (vars) {
      for (const [name, value] of Object.entries(vars)) text = text.replaceAll(`{${name}}`, value)
    }
    return text
  }, [lang])

  const value = useMemo(() => ({ lang, setLang, t }), [lang, setLang, t])
  return <LanguageContext.Provider value={value}>{children}</LanguageContext.Provider>
}

export const useLang = () => useContext(LanguageContext)
