import { useEffect, useRef } from 'react'
import TomSelect from 'tom-select'
import 'tom-select/dist/css/tom-select.bootstrap5.css'
import { debounce } from '../../utils/debounce'

/**
 * Free-text search box with debounced, server-fetched suggestions (Tom Select).
 *
 * - fetchOptions(query) => Promise<Array<{ id, label }>>
 * - onSelect(option | null) fires when the user picks a suggestion
 * - onType(text) fires on every keystroke (onInputChange only fires after the
 *   debounce, together with the fetch)
 * - requireSelection: when true, typed text that doesn't match a fetched
 *   option cannot be committed (used where a real backend id is required,
 *   e.g. picking a question in the sidebar)
 * - clearAfterSelect: reset the box to empty right after a pick, for
 *   "search then act" flows instead of "type a persistent filter" flows
 */
export default function AsyncAutocomplete({
  fetchOptions,
  onSelect,
  onInputChange,
  onType,
  onResults,
  placeholder,
  requireSelection = false,
  clearAfterSelect = false,
  debounceMs = 1000,
  className,
}) {
  const inputRef = useRef(null)
  const tomRef = useRef(null)
  const latestOptionsRef = useRef([])

  useEffect(() => {
    const loadOptions = debounce((query, callback) => {
      onInputChange?.(query)
      fetchOptions(query)
        .then(options => {
          latestOptionsRef.current = options
          onResults?.(options)
          // Show exactly what the server returned for this query, not what
          // earlier queries left behind.
          tomRef.current?.clearOptions()
          callback(options)
        })
        .catch(() => callback())
    }, debounceMs)

    const ts = new TomSelect(inputRef.current, {
      valueField: 'id',
      labelField: 'label',
      searchField: 'label',
      // The server already chose and ordered the matches (the question search
      // is by meaning, so a match need not contain the typed words). Without
      // these two settings Tom Select filters the list again by the typed
      // text and hides such matches.
      score: () => () => 1,
      sortField: [{ field: '$order' }],
      maxItems: 1,
      persist: false,
      create: !requireSelection,
      createFilter: () => !requireSelection,
      load: loadOptions,
      shouldLoad: () => true,
      preload: true,
      onItemAdd() {
        this.blur()
      },
    })

    ts.on('item_add', value => {
      const option = latestOptionsRef.current.find(o => String(o.id) === String(value))
      onSelect?.(option || (requireSelection ? null : { id: value, label: value }))
      if (clearAfterSelect) ts.clear(true)
    })

    ts.on('type', text => onType?.(text))

    tomRef.current = ts
    return () => ts.destroy()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  // Tom Select copies the placeholder when it is created; keep it in step
  // when the text changes later (e.g. the UI language is switched).
  useEffect(() => {
    const ts = tomRef.current
    if (!ts) return
    ts.settings.placeholder = placeholder
    ts.inputState()
  }, [placeholder])

  return <input ref={inputRef} type="text" placeholder={placeholder} className={className} />
}
