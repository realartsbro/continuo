import { LYRICS_CSS, LyricsField, lyricsValue } from "./lyrics-section.js";
import { $audioEffectsView, AUDIO_EFFECTS_CSS, EffectsSection, effectsValue } from "./audio-effects.js";
// Audio page, Edit (lane w4-audio item 4, board E15 ② ⑥): the left tool column (Select · Range · Marker · Beat here)
// and the inspector. Lane w17-ainsp item 1 (GEM-088 Audio, AUD-077; board D-2 Tafel 2a/2b, kit variants-d2.js D2.s2a
// `songSecs`, on the Tafel 4 grammar of src/shared/ui/components/inspector.js; reference: the Image inspector, its ✕
// and Ctrl+[): one 36 px tab row Song · History with the Hide ✕, the head (file · format), the sections Analysis ·
// Tempo · Meter · Bar 1 · Markers · Stems · Song map (icon · title · head value · chevron), and one pinned footer with
// the Source select and the page's one primary, Use in Cut (36 px). The frame is composed from the blocks
// InspectorFrame uses (its footer takes a button only; Audio's carries the Source select and the drag), like Script's.
// Every result is reachable by Hermes through the music bridge (set_inspector, set_selection, add_marker, beat_here,
// stems) with the same functions these controls call.
import { atom, cn, useValue } from "@hermes/plugin-sdk";
import { FwButton, FwSection, FwSectionColumn, FwSeg, FwSplitter, FwTabs } from "../shared/ui/primitives/slider.js";
import { FW_CANVAS_MIN_SHARE, FW_PANE_LIMITS, fwStoredWidth } from "../shared/ui/components/panes.js";
import { FW_CSS, FW_TOKENS } from "../shared/ui/theme.js";
import { storageGet, storageSet } from "../shared/api/storage.js";
import { useEffect, useLayoutEffect, useRef, useState } from "../shared/util/react.js";
import { addHistory, readHistory } from "./voice-api.js";
import { HISTORY_ROW_CSS, HistoryRow } from "../shared/ui/components/history-row.js";
import { MuteSoloPair } from "../shared/ui/components/mute-solo.js";
import { projectOutputText } from "../project/settings/project-output.js";
import { jsx, jsxs } from "react/jsx-runtime";

const EDIT_TOOLS = [
  { id: 'select', label: 'Select', glyph: '↖︎', title: 'Select · click moves the playhead' },
  { id: 'range', label: 'Range', glyph: '⊢⊣', title: 'Range · drag sets IN–OUT' },
  { id: 'marker', label: 'Marker', glyph: '⚑', title: 'Marker · click adds a marker' }
]
const SPLITS = [{ id: 'vocals_rest', label: 'Vocals + rest' }, { id: 'four', label: '4 stems' }]

// The stems panel publishes its state here (it renders under the waveform; the Stems tab mirrors it).
const $audioStemsView = atom(null)
// What was done on the Edit page (newest first), kept with the project through /voice/history (the same History as
// Create's, you and Hermes); without a project only this session's lines.
const $audioEditLog = atom([])
const $audioEditRef = { current: null }
function logAudioEdit(text, by = audioActor.current) {
  $audioEditLog.set([{ by, text: String(text).slice(0, 200), at: Date.now() / 1000 }, ...($audioEditLog.get() || [])].slice(0, 60))
  if ($audioEditRef.current) void addHistory($audioEditRef.current, text, by)
}
// Lane w24-rest (Audio History): who makes the edit now. The music bridge sets 'hermes' while it applies an agent action,
// so an edit made through the page's own functions (set_selection, add_marker) is logged with its author.
const audioActor = { current: 'artist' }
// One History row per gesture (an IN–OUT drag is one Undo step, mergeAudioUndo): a change with the same key within
// `ms` rewrites the newest row; the row is kept with the project once the gesture rests.
const mergeTimers = new Map()
function logAudioEditMerged(key, text, by = audioActor.current, ms = 900) {
  const rows = $audioEditLog.get() || []
  const top = rows[0]
  const now = Date.now() / 1000
  const merged = Boolean(top && top.key === key && top.by === by && now - top.at < ms / 1000)
  const row = { by, key, text: String(text).slice(0, 200), at: now }
  $audioEditLog.set([row, ...(merged ? rows.slice(1) : rows)].slice(0, 60))
  clearTimeout(mergeTimers.get(key))
  mergeTimers.set(key, setTimeout(() => { mergeTimers.delete(key); if ($audioEditRef.current) void addHistory($audioEditRef.current, row.text, by) }, ms))
}

const hhmm = t => { const d = new Date((Number(t) || 0) * 1000); return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}` }

/** The tool column left of the waveform. Beat here is a one-shot action (needs the analysis). */
function AudioEditTools({ tool, onTool, onBeatHere, beatHereWhy }) {
  return jsxs('div', { className: 'aet', role: 'toolbar', 'aria-orientation': 'vertical', 'aria-label': 'Edit tools', 'data-testid': 'aud-tools', children: [
    ...EDIT_TOOLS.map(t => jsx('button', { type: 'button', className: 'aet-b fw-seg-b', 'data-testid': `aud-tool-${t.id}`, 'aria-pressed': tool === t.id, 'aria-label': t.label, title: t.title, onClick: () => onTool(t.id), children: t.glyph }, t.id)),
    jsx('button', { type: 'button', className: 'aet-b fw-seg-b', 'data-testid': 'aud-tool-beat', 'aria-label': 'Beat here', disabled: Boolean(beatHereWhy), title: beatHereWhy || 'Beat here · grid starts at the playhead', onClick: onBeatHere, children: '♩' }, 'beat')
  ] })
}

// w35-ui GEM-216: the separation's measured fact (lengths and residual), a quiet row of the Stems section.
const stemsMeasuredText = m => (m ? `${m.lengths_equal ? 'Same length' : 'Lengths differ'} · residual ${m.residual_db} dB` : '')

function StemsTab() {
  const view = useValue($audioStemsView)
  if (!view) return jsx('p', { className: 'aei-empty', 'data-testid': 'aud-insp-stems-none', children: null })
  const { track, split, status, model, stems, pct, kit, note, playing, notReady, measured } = view
  const file = fileName(track) // w35-ui item 3 (critic run 3 #3): the file Separate processes, named (the open source, never the Media selection)
  const running = status === 'running'
  return jsxs('div', { className: 'aei-stems', 'data-testid': 'aud-insp-stems', 'data-state': running ? 'running' : stems.length ? 'done' : 'none', children: [
    jsxs('div', { className: 'aei-kv', children: [jsx('span', { children: 'File' }), jsx('span', { 'data-testid': 'aud-insp-stems-file', title: track || undefined, children: file || '—' })] }),
    jsxs('div', { className: 'aei-kv', children: [jsx('span', { children: 'Model' }), jsx('span', { 'data-testid': 'aud-insp-stems-model', title: notReady || undefined, children: model ? `${model} · Local${notReady ? ' · not ready' : ''}` : '—' })] }),
    jsx(FwSeg, { label: 'Split', testid: 'aud-insp-split', className: 'aud-mode', value: split, onChange: s => kit.setSplit(s), fill: true, options: SPLITS.map(o => ({ ...o, attrs: { className: 'fw-seg-b' } })) }),
    // w35-ui GEM-216: the separation's measured fact, quiet, here (was text over the Mix lane).
    stems.length && measured ? jsxs('div', { className: 'aei-kv', children: [jsx('span', { children: 'Check' }), jsx('span', { 'data-testid': 'aud-stems-measured', children: stemsMeasuredText(measured) })] }) : null,
    stems.length ? jsx('div', { className: 'aei-rows', children: stems.map(s => jsxs('div', { className: cn('aei-row', !s.audible && 'is-pale'), 'data-testid': 'aud-insp-stem', 'data-id': s.id, children: [
      jsx('span', { children: s.label }),
      jsx(MuteSoloPair, { mute: { on: s.mute, title: `Mute ${s.label}`, run: () => kit.setStem(s.id, 'mute', !s.mute) }, solo: { on: s.solo, title: `Solo ${s.label}`, run: () => kit.setStem(s.id, 'solo', !s.solo) } }, 'ms')
    ] }, s.id)) }) : null,
    running ? jsxs('div', { className: 'aei-run', role: 'status', 'data-testid': 'aud-stems-status', children: [
      jsx('span', { className: 'aud-stems-bar', children: jsx('span', { style: { width: `${pct}%` } }) }, 'b'),
      jsx('span', { children: `Separating · ${pct} %` }, 't'),
      jsx(FwButton, { variant: 'secondary', onClick: () => void kit.stop(), 'data-testid': 'aud-stems-stop', title: 'Stop waiting (nothing is kept)', children: 'Stop' }, 's')
    ] }) : null,
    jsxs('div', { className: 'aei-btns', children: [
      jsx(FwButton, { variant: 'secondary', disabled: running || Boolean(notReady), onClick: () => { void kit.separate(); logAudioEdit(`Stems · ${split === 'four' ? '4' : 'vocals + rest'}${model ? ` · ${model}` : ''}`) }, 'data-testid': 'aud-insp-separate', title: notReady || `Split ${file || 'the open file'} into ${split === 'four' ? 'vocals, drums, bass, other' : 'vocals and the rest'} (local)`, children: stems.length ? 'Separate again' : 'Separate stems' }),
      stems.length ? jsx(FwButton, { variant: 'secondary', onClick: () => void kit.play(), 'data-testid': 'aud-stems-play', title: `Play the audible stems of ${file || 'the open file'}`, children: playing ? 'Stop' : 'Play stems' }) : null,
      stems.length ? jsx(FwButton, { variant: 'secondary', onClick: () => { void kit.toMedia(); logAudioEdit(`Added ${stems.length} stems to Media`) }, 'data-testid': 'aud-insp-to-media', title: `Copy the stems of ${file || 'the open file'} into the project folder (Stems/…), where Media lists them`, children: `Add ${stems.length} stems to Media` }) : null
    ] }),
    note ? jsx('p', { className: 'aei-note', role: 'status', 'data-testid': 'aud-stems-note', children: note }) : null
  ] })
}

function HistoryTab({ projectRef }) {
  const own = useValue($audioEditLog) || []
  const [kept, setKept] = useState([])
  useEffect(() => { let live = true; if (projectRef) readHistory(projectRef).then(rows => { if (live) setKept(rows) }, () => {}); else setKept([]); return () => { live = false } }, [projectRef && projectRef.project_id, own.length])
  const seen = new Set(kept.map(k => `${k.text}|${Math.round(k.at)}`))
  const rows = [...kept, ...own.filter(h => !seen.has(`${h.text}|${Math.round(h.at)}`))].sort((a, b) => b.at - a.at).slice(0, 80)
  // w33-design GEM-231: the shared History row (Hermes' mark / the artist's icon), as on Image, Script and Cut.
  return rows.length
    ? jsx('ol', { className: 'aei-hist fw-hist', 'data-testid': 'aud-insp-history', children: rows.map((h, i) => jsx(HistoryRow, { by: h.by === 'hermes' ? 'hermes' : 'artist', what: h.text, at: hhmm(h.at), className: 'aei-hist-r' }, i)) })
    : jsx('div', { className: 'aei-hist', 'data-testid': 'aud-insp-history', children: jsx('p', { className: 'aei-empty', 'data-testid': 'aud-insp-history-none', children: '—' }) })
}

// w17-ainsp item 1 (AUD-077): shown or hidden like the Image inspector (✕, Ctrl+[, the bar button, Hermes'
// set_inspector); kept per profile, so it survives a page switch and a restart.
const AUDIO_INSP_KEY = 'filmSuite.audio.inspector'
const $audioInspOpen = atom(null)
const audioInspOpen = () => { const v = $audioInspOpen.get(); return v === null ? storageGet(AUDIO_INSP_KEY, 'open') !== 'hidden' : v }
function setAudioInspOpen(open) {
  if (typeof open !== 'boolean') return false
  $audioInspOpen.set(open)
  storageSet(AUDIO_INSP_KEY, open ? 'open' : 'hidden')
  return true
}
function useAudioInspOpen() { const v = useValue($audioInspOpen); return v === null ? audioInspOpen() : v }
/** Ctrl+[ (the Image inspector's key; never inside a field). */
const audioInspKey = event => Boolean(event && !event.defaultPrevented && (event.ctrlKey || event.metaKey) && !event.altKey && !event.shiftKey && event.key === '[')
// The open sections (Tafel 2a: Tempo and Markers open; Analysis open until the song is analysed).
const $audioInspSecs = atom({})
const AUDIO_INSP_TABS = [{ id: 'song', label: 'Song' }, { id: 'history', label: 'History' }]
const fileFormat = name => { const m = /\.([a-z0-9]{2,5})$/i.exec(String(name || '')); return m ? m[1].toUpperCase() : '' }
const fileName = path => String(path || '').split(/[\\/]/).pop()

/** The inspector of the Edit page: tabs Song · History, the sections of D2.s2a, the footer with Use in Cut.
 *  parts: { analysis: { state, value, body }, timing (the Tempo editor), markers (the Markers list) } from the panel;
 *  values: { tempo, meter, barOne, markers, stems, songMap } head values the page knows. */
// w32-fix5 GEM-203 (DESIGN.md Shared components 5; model: Cut's fw-split-insp / tl-split-insp): the Audio inspector
// has the shared drag grip on its left edge, 220-520 px, remembered for the Audio page; the work keeps >= 40 % of the row.
const AUDIO_INSP_W_KEY = 'filmSuite.music.inspectorWidth'
const AUDIO_INSP_DEFAULT = 340
function useAudioInspWidth(ref) {
  const limits = FW_PANE_LIMITS.insp
  const [w, setW] = useState(() => fwStoredWidth(AUDIO_INSP_W_KEY, limits))
  const [row, setRow] = useState([0, 0])
  useLayoutEffect(() => {
    const node = ref.current && ref.current.closest('.fsp-row')
    if (!node) return undefined
    const read = () => { const col = node.querySelector('[data-testid="media-column"].is-docked'); const next = [node.clientWidth, col ? Math.round(col.getBoundingClientRect().width) : 0]; setRow(cur => (cur[0] === next[0] && cur[1] === next[1] ? cur : next)) }
    read()
    if (typeof ResizeObserver === 'undefined') return undefined
    const observer = new ResizeObserver(read)
    observer.observe(node)
    return () => observer.disconnect()
  }, [])
  const [rowW, mediaW] = row
  const max = Math.max(limits.min, Math.min(limits.max, Math.floor(rowW * (1 - FW_CANVAS_MIN_SHARE)) - mediaW))
  const shown = Math.min(w || AUDIO_INSP_DEFAULT, max)
  const size = value => { const next = value === null ? null : Math.round(Math.max(limits.min, Math.min(max, value))); setW(next); storageSet(AUDIO_INSP_W_KEY, next) }
  return { on: rowW >= 900, shown, min: limits.min, max, size }
}

function AudioEditInspector({ tab, onTab, parts, values = {}, track = '', projectName = '', projectDir = '', projectRef = null, foot = null, onHide }) {
  const footRef = useFootClearance(Boolean(foot))
  const asideRef = useRef(null)
  const insp = useAudioInspWidth(asideRef)
  // w33-design GEM-201 point 3: both panel title rows on one top edge. The docked inspector spans the page's height beside
  // the page bar (the bar ends at its edge); its width comes from the stored value and the row, never from a measurement
  // of itself, so nothing here can loop (GEM-203).
  useLayoutEffect(() => {
    const host = asideRef.current && asideRef.current.closest('.fim.fmu')
    if (!host) return undefined
    if (insp.on) { host.style.setProperty('--aei-w', insp.shown + 'px'); host.setAttribute('data-aei', 'docked') } else { host.style.removeProperty('--aei-w'); host.removeAttribute('data-aei') }
    return () => { host.style.removeProperty('--aei-w'); host.removeAttribute('data-aei') }
  }, [insp.on, insp.shown])
  $audioEditRef.current = projectRef
  const opened = useValue($audioInspSecs) || {}
  const stems = useValue($audioStemsView)
  const effects = useValue($audioEffectsView)
  const an = parts && parts.analysis
  const analysed = an ? an.state === 'done' : false
  const tim = parts && parts.timing
  const isOpen = (id, dflt) => (opened[id] === undefined ? dflt : opened[id])
  const toggle = (id, dflt) => () => $audioInspSecs.set({ ...($audioInspSecs.get() || {}), [id]: !isOpen(id, dflt) })
  const sec = (id, icon, title, value, body, dflt, extra = {}) => {
    const open = Boolean(body) && isOpen(id, dflt)
    return jsx(FwSection, { id, icon, title, value: value || '–', valueTestid: `aud-sec-${id}-v`, testid: `aud-sec-${id}`, open, onToggle: body ? toggle(id, dflt) : undefined, fixed: !body, ...extra, children: body }, id)
  }
  const stemCount = stems && Array.isArray(stems.stems) ? stems.stems.length : 0
  const song = jsxs('div', { className: 'aei-song', 'data-testid': 'aud-insp-song', children: [
    jsxs('div', { className: 'fw-ins-head', 'data-testid': 'aud-insp-head', children: [
      // w39-p2-detail2 (decided, rule 3): the song's place reads project-relative (‹Sample film›\\sound\\harbour-pad.mp3) like
      // Deliver's Location; a file outside the project shows its name only, never a full user path on the surface.
      jsx('span', { className: 'fw-ins-name', 'data-testid': 'aud-insp-name', title: track ? (projectOutputText({ folder: track, projectFolder: projectDir }, projectName) !== String(track).replace(/[\\/]+$/, '') ? projectOutputText({ folder: track, projectFolder: projectDir }, projectName) : fileName(track)) : undefined, children: fileName(track) || '—' }, 'n'),
      fileFormat(track) ? jsx('span', { className: 'fw-ins-meta', children: fileFormat(track) }, 'm') : null
    ] }, 'head'),
    an ? sec('analysis', 'spark', 'Analysis', an.value, an.body, an.open !== undefined ? an.open : !analysed) : null,
    // w17-ainsp item 2: the timing editor's three parts, each stored at once (aud-insp-timing keeps the Tempo part).
    sec('tempo', 'clock', 'Tempo', values.tempo, analysed && tim && tim.tempo ? jsx('div', { className: 'aei-timing', 'data-testid': 'aud-insp-timing', 'data-state': tim.state, children: tim.tempo }) : null, true),
    sec('meter', 'grid', 'Meter', values.meter, analysed && tim && tim.meter ? jsx('div', { className: 'aei-timing', 'data-testid': 'aud-insp-meter', children: tim.meter }) : null, false),
    // w18-aedit item 5 (owner audit 9; Tafel 2d's Key row): the detected key under Meter, dimmer and "unsure" below the
    // sure threshold of music-layers.js (musicKeyFact); a fixed row (no body), the value is the fact.
    values.key ? jsx(FwSection, { id: 'key', icon: 'music', title: 'Key', value: jsx('span', { className: `aei-key ${values.key.sure ? 'is-sure' : 'is-unsure'}`, 'data-testid': 'aud-key', 'data-sure': values.key.sure ? 'true' : 'false', title: values.key.sure ? 'Key' : 'Key · unsure', children: values.key.sure ? values.key.text : `${values.key.text}?` /* w18-aedit2 item 5: the tempo's convention ("120? BPM") */ }), valueTestid: 'aud-sec-key-v', testid: 'aud-sec-key', open: false, fixed: true }, 'key') : null,
    sec('bar1', 'bar-one', 'Bar 1', values.barOne, analysed && tim && tim.bar1 ? jsx('div', { className: 'aei-timing', 'data-testid': 'aud-insp-bar1', children: tim.bar1 }) : null, false),
    // w17-ainspb item 3: the list in the body, the '+' (M) in the head (Tafel 2 D2.s2a: act ibtn plus).
    sec('markers', 'markers', 'Markers', (parts && parts.markers && parts.markers.value) || values.markers, parts && parts.markers ? parts.markers.body : null, true, parts && parts.markers ? { action: parts.markers.action } : {}),
    // w24-rest AUD-066: the lyrics the Words lane is aligned to (the recognizer's draft until corrected).
    values.lyrics ? sec('lyrics', 'focus-text', 'Lyrics', lyricsValue(values.lyrics.body && values.lyrics.body.lyrics), jsx(LyricsField, { body: values.lyrics.body, onEdit: values.lyrics.onEdit }), false) : null,
    sec('stems', 'wave', 'Stems', stems ? (stems.status === 'running' ? `${stems.pct} %` : stemCount ? `${stemCount} stems` : 'none') : 'none', stems ? jsx(StemsTab, {}) : null, false),
    // A saved chain of the artist's own VST3 plugins on the open file (audio-effects.js); the source is never changed.
    sec('effects', 'plug', 'Effects', effectsValue(effects), effects ? jsx(EffectsSection, {}) : null, false),
    // w35-ui item B (critic run 3, Audio Edit): a fact row only when there is a map ("N of M lanes"); without one no dead
    // "Song map · none" row (the lanes on the canvas are the map; Analyse makes it)
    (parts && parts.songMap) || values.songMap ? sec('map', 'layers', 'Song map', (parts && parts.songMap) || values.songMap, null, false) : null
  ] })
  return jsxs('aside', { ref: asideRef, className: 'mpro-aside fmu-aside fw-ins aei', 'aria-label': 'Inspector', 'data-testid': 'fmu-aside', 'data-tab': tab, style: insp.on ? { '--aei-w': insp.shown + 'px' } : undefined, children: [
    insp.on ? jsx(FwSplitter, { label: 'Inspector width', testid: 'aud-split-insp', side: 'right', value: insp.shown, min: insp.min, max: insp.max, onSize: insp.size, onReset: () => insp.size(null) }, 'split') : null,
    jsxs('div', { className: 'fw-dtabs fw-ins-row', 'data-testid': 'aud-insp-tabs', children: [
      jsx(FwTabs, { label: 'Inspector', value: tab, onChange: onTab, tabTestid: 'aud-insp-tab-', tabs: AUDIO_INSP_TABS }, 't'),
      jsx('span', { className: 'fw-grow' }, 'g'),
      jsx(FwButton, { variant: 'ghost', icon: 'x', className: 'fw-dock-hide', 'data-testid': 'aud-insp-hide', 'aria-label': 'Hide the inspector', title: 'Hide the inspector (Ctrl+[)', onClick: onHide }, 'x')
    ] }, 'row'),
    jsx(FwSectionColumn().Provider, { value: true, children: jsx('div', { className: 'fw-insp-b fw-ins-b', 'data-testid': 'aud-insp-edit', children: tab === 'history' ? jsx(HistoryTab, { projectRef }) : song }) }, 'b'),
    foot ? jsx('div', { className: 'fw-insp-f fw-ins-f', 'data-testid': 'aud-insp-foot', ref: footRef, children: foot }, 'foot') : null
  ] })
}

// Lane w26-gatefix (gate 186, 4c2 at 560x900): below 900 px the module scrolls and w25-audio2 item 4 pins this footer to
// the bottom of the visible pane (sticky). The module keeps the footer's height as scroll padding, so a control scrolled
// or tabbed into view stops above the footer, never under it (DESIGN.md Inspector footer: nothing is cut off under it).
function useFootClearance(on) {
  const ref = useRef(null)
  useEffect(() => {
    const foot = ref.current
    const scroller = foot && foot.closest('.fim.fmu')
    if (!on || !foot || !scroller || typeof ResizeObserver !== 'function') return undefined
    const measure = () => scroller.style.setProperty('--aud-foot-h', `${Math.ceil(foot.getBoundingClientRect().height)}px`)
    measure()
    const observer = new ResizeObserver(measure)
    observer.observe(foot)
    return () => { observer.disconnect(); scroller.style.removeProperty('--aud-foot-h') }
  }, [on])
  return ref
}

/** The bar button that brings the hidden inspector back (Image: fw-strip-insp-open). */
function AudioInspShow() {
  return jsx(FwButton, { variant: 'ghost', icon: 'panel-r', className: 'aud-insp-show', 'data-testid': 'aud-insp-show', 'aria-label': 'Show the inspector', title: 'Show the inspector (Ctrl+[)', onClick: () => setAudioInspOpen(true) }, 'show')
}

// The shared blocks' own rules (tab row, tabs, sections, rows, fields, buttons, footer) from FW_CSS unchanged, scoped to
// the Audio inspector (the Audio page does not load FW_CSS; Script does the same, script-write.js): used, never restyled.
const AUDIO_INSP_BLOCKS_CSS = FW_CSS.split('\n')
  .filter(line => /^\.fw-(ins|insp-b|insp-f|sec|dtabs|tabs?|grow|btn|ic|prow|lbl|pctl|select|seg|num|input|dock-hide)\b[^{]*\{[^}]*\}$/.test(line))
  .map(line => { const at = line.indexOf('{'); return line.slice(0, at).split(',').map(x => '.aei ' + x.trim()).join(',') + line.slice(at) })
  .join('\n')

// The shared grip's own rules (FW_CSS .fw-split*, as Script takes them, script-panes.js), placed on the inspector's left edge.
const AUDIO_SPLIT_CSS = FW_CSS.split('\n').filter(line => line.startsWith('.fw-split')).join('\n')
const AUDIO_EDIT_INSPECTOR_CSS = AUDIO_INSP_BLOCKS_CSS + LYRICS_CSS + AUDIO_EFFECTS_CSS + AUDIO_SPLIT_CSS + HISTORY_ROW_CSS + `
/* w32-fix5 GEM-203: the inspector's width and its drag grip (left edge, over the 1 px line). */
.mpro .mpro-aside.aei,.mpro .aei.mpro-aside{position:relative;overflow:visible}
.mpro-aside.aei[style]{flex:0 0 var(--aei-w);width:var(--aei-w)}
/* w33-design GEM-201 point 3 + GEM-211: the docked inspector is the page's right column: top edge with the Media title row,
   bottom edge with the Media column and the work (one bottom line), the bar and the work end at its left edge. */
.fim.fmu[data-aei=docked]{position:relative}
.fim.fmu[data-aei=docked]>.fmu-head,.fim.fmu[data-aei=docked]>.fmu-main{margin-right:var(--aei-w)}
.fim.fmu[data-aei=docked]>.fmu-main{padding-right:0;position:static!important}
.fim.fmu[data-aei=docked] .fmu-main .mpro,.fim.fmu[data-aei=docked] .fmu-main .mpro-root,.fim.fmu[data-aei=docked] .fmu-main .fmu-tl{position:static}
.fim.fmu[data-aei=docked] .mpro .aei.mpro-aside{position:absolute;top:0;right:0;bottom:0;width:var(--aei-w);margin:0;z-index:7}
.aei>.fw-split[data-side=right]{left:-4px;margin-left:0}
.mpro-tlrow{display:flex;align-items:stretch;gap:6px;min-width:0}
/* The row (tools + timeline) is the sticky work surface now; the timeline inside it cannot stick on its own. */
.fmu-main .mpro-tlrow{position:sticky;top:0;z-index:6}
.mpro-tlrow>.mpro-tl{flex:1 1 auto;min-width:0}
.aet{flex:none;display:flex;flex-direction:column;gap:2px;padding:2px;border:0;border-radius:var(--fw-r-track,5px);background:var(--fw-sel-track,var(--fw-track));align-self:flex-start}
.aet-b{width:var(--fw-ctl-h,1.75rem);height:var(--fw-ctl-h,1.75rem);display:inline-flex;align-items:center;justify-content:center;padding:0;border:1px solid transparent;border-radius:var(--fw-r1,3px);background:transparent;color:var(--ui-text-secondary);font-family:inherit;font-size:.875rem!important;line-height:1;cursor:pointer}
.aet-b:hover:not(:disabled){background:transparent;color:var(--ui-text-primary)}
.aet-b[aria-pressed=true],.aet-b[aria-pressed=true]:hover:not(:disabled){background:var(--fw-sel-bg,var(--background,var(--ui-bg-chrome)));border-color:transparent;box-shadow:var(--fw-sel-shadow,0 0 0 .0625rem color-mix(in srgb,var(--dt-foreground,var(--ui-base)) 6%,transparent),0 .125rem .5rem color-mix(in srgb,#000 4%,transparent));color:var(--ui-text-primary)}
.aet-b:disabled{opacity:.4;cursor:default}
.aet-b:focus-visible{outline:2px solid var(--ui-accent);outline-offset:-2px}
.aei{${FW_TOKENS}}
/* The aside is the frame: the body scrolls, the tab row and the footer stay (fw-ins). */
.mpro-aside.aei{overflow:hidden;padding:0;gap:0;border-left:1px solid var(--fw-line)}
.aei .fw-insp-f .aud-use{width:100%}
/* DESIGN.md Inspector 3: no rule under the last section. */
.aei-song>.fw-sec:last-child{border-bottom:0}
.aei-song>.fw-ins-head>.fw-ins-meta{font-size:var(--fw-fs,.75rem)}
.aei .fw-sr{position:absolute;overflow:hidden;clip-path:inset(50%);white-space:nowrap}
.aei-song{display:flex;flex-direction:column;min-width:0}
.aei .fw-sec-b>.aei-stems,.aei .fw-sec-b>.aei-timing,.aei .fw-sec-b>.mti-an{padding:4px 12px 12px}
.aei-hist{padding:8px 12px}
.aei .aei-empty{padding:8px 12px}
/* w17-ainspb item 3: the body scrolls between the tab row and the footer; no section is cut off under the footer. */
.aei.mpro-aside{overflow:hidden}
.aei .fw-insp-b{flex:1 1 auto;min-height:0;overflow-y:auto;overscroll-behavior:contain}
.aei .fw-sec-b>.mmk{padding:4px 12px 12px}
.aei .fw-insp-f{flex:none}
.aei-key.is-sure{color:var(--ui-text-primary)}
.aei-key.is-unsure{color:var(--ui-text-secondary)}
/* w18-aedit item 5 (AUD-137): the Analysis rows keep the inspector row rhythm (DESIGN.md Inspector: one row gap). */
.aei .mti-an{display:grid;gap:8px}
.aei .mti-an .mti-fill{flex:1 1 auto}
.aei-kv{display:grid;grid-template-columns:72px minmax(0,1fr);gap:4px 8px;color:var(--ui-text-secondary)}
.aei-kv>span:nth-child(2n){color:var(--ui-text-primary)}
.aei-stems{display:flex;flex-direction:column;gap:8px}
.aei-rows{display:flex;flex-direction:column;gap:2px}
.aei-row{display:grid;grid-template-columns:minmax(0,1fr) auto;align-items:center;gap:4px;color:var(--ui-text-primary)}
.aei-row.is-pale>span{color:var(--ui-text-secondary)}
.aei-btns{display:flex;flex-wrap:wrap;gap:6px}
.aei-btns>.fw-btn,.aei-run>.fw-btn{min-height:var(--fw-ctl-h,1.75rem)}
.aei-run{display:flex;align-items:center;gap:8px;color:var(--ui-text-secondary)}
.aei-run>.aud-stems-bar{flex:1 1 auto}
.aei-note,.aei-empty{margin:0;color:var(--ui-text-secondary)}
.aei-hist{display:flex;flex-direction:column;gap:2px}
.aei-hist>li.aei-hist-r{border-bottom:1px solid var(--fw-line)}
.aei-t{color:var(--ui-text-secondary);font-variant-numeric:tabular-nums}
`

export { $audioEditLog, $audioInspOpen, $audioStemsView, AUDIO_EDIT_INSPECTOR_CSS, AudioEditInspector, AudioEditTools, AudioInspShow, EDIT_TOOLS, audioInspKey, audioInspOpen, audioActor, logAudioEdit, logAudioEditMerged, setAudioInspOpen, useAudioInspOpen }
