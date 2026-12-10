'use strict'
const MC = require('../lib/media-col.cjs') // w39-p2-chrome: the Media column's ONE toggle and ONE library button
// Film Suite page-live section DesignGate (--only DesignGate): the design gate GEM-205 (DESIGN.md "### Design gate
// (GEM-205)", lines in checks/design-gate.cjs). Boots the real bundle with the frame fake (sample project "Harbour film":
// the sample cut, the harbour script, a 30 s song, fake pictures and takes; the walk of lane w30-inv), visits every
// inventory page at 1456 and 496, dark and light, and judges each state on the 13 lines + line H (GEM-207 Hermes mark).
// Every state is sampled three times over 1.5 s (in-page timer, no fixed Playwright wait); a layout that alternates
// between samples is a FAIL (line S), the flicker a still screenshot hid (GEM-203, a2e2f678).
// Plus the Hermes running state (GEM-207): a Hermes direct job on an empty Image stage at 496, 1456 and 1920.
// One PL.step per line (all states); pending lines (6, 7, 10: components not built yet) are printed and counted.
// Env: DG_SIZES (1456,496), DG_PAGES (comma list), DG_LINES (lines asserted, default every non-pending line),
// DG_OUT (json table), DG_PLANT=bar44 (test only: a CSS override makes every page bar 44 px; the gate must turn red).
const path = require('path')
const { FRAME_FAKE, frameData, seedScript, scriptViews } = require('../lib/frame-fake.cjs')
const { theme } = require('../lib/frame-measure.cjs')
const G = require('../design-gate.cjs')

const PLANTS = { bar44: '.fw-bar,.tlv-bar,.fss2-top,.fmu-head,.aud-head,.tldp-cuthead,.fsh-vbar{height:44px!important;min-height:44px!important}' }

module.exports = PL => async () => {
  const page = PL.page, fs = PL.fs, at = 'DesignGate'
  const SIZES = (process.env.DG_SIZES || '1456,496').split(',').map(Number)
  const ONLY = process.env.DG_PAGES ? new Set(process.env.DG_PAGES.split(',')) : null
  const ASSERT = new Set((process.env.DG_LINES || G.LINES.filter(l => !G.PENDING[l]).join(',')).split(','))
  const PLANT = PLANTS[process.env.DG_PLANT] || null
  const rows = []
  const settle = () => page.waitForFunction(() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(() => r(document.getAnimations().filter(a => a.playState === 'running' && !(a.effect && a.effect.getComputedTiming && a.effect.getComputedTiming().iterations === Infinity)).length === 0)))), null, { timeout: 4000 }).catch(() => {})
  const sig = (sel, ms = 8000) => page.waitForSelector(sel, { timeout: ms }).then(() => true, () => false)
  const tap = sel => page.click(sel, { timeout: 3000 }).then(() => true, () => false)
  const pause = ms => page.evaluate(ms => new Promise(r => setTimeout(r, ms)), ms)
  const plant = () => PLANT ? page.evaluate(css => { let s = document.getElementById('dg-plant'); if (!s) { s = document.createElement('style'); s.id = 'dg-plant'; document.head.appendChild(s) } s.textContent = css }, PLANT) : null

  // Three samples over 1.5 s; the facts of the first, the distinct layouts of all three.
  const sample = async () => {
    const all = []
    for (let i = 0; i < 3; i++) { if (i) await pause(750); all.push(await G.facts(page)) }
    const F = all[0]
    F.samples = [...new Set(all.map(G.signature))]
    return F
  }
  // r128ui: `lines` limits a state to the lines it was added for (the Audio states without inspector / without a song
  // are measured on line 5, the content edge, only); every other state is judged on every line as before.
  const capture = async (pageId, size, note = '', lines = null) => {
    if (ONLY && !ONLY.has(pageId)) return
    for (const mode of ['dark', 'light']) {
      await theme(page, mode); await plant(); await page.mouse.move(2, 2); await settle()
      const F = await sample()
      const res = G.judge(F, { page: pageId, size, mode }).filter(r => !lines || lines.includes(r.line))
      rows.push({ page: pageId, size, mode, note, res, edge: F.edge, work: F.work, hmarks: F.hmarks, disabled: F.disabled, unclassed: F.unclassed, empties: F.empties, bottoms: F.bottoms, footCtl: F.footCtl })
      console.log(`dg-edge ${pageId} ${size} ${mode}: ` + (F.edge ? `on ${F.edge.on} left ${F.edge.left} top ${F.edge.top} right ${F.edge.right} bottom ${F.edge.bottom} content ${JSON.stringify(F.edge.content)} against ${JSON.stringify(F.edge.against)} work ${JSON.stringify(F.work)} via ${JSON.stringify(F.edge.path)} rows ${JSON.stringify(F.edge.rows)} lines ${JSON.stringify(F.edge.lines)} foot ${JSON.stringify(F.footLines)}` : 'no work'))
      console.log(`dg ${pageId} ${size} ${mode}: ` + res.filter(r => r.status !== 'na').map(r => `${r.line}=${r.status === 'ok' ? 'ok' : r.status === 'pending' ? 'p' : 'FAIL'}`).join(' '))
    }
    await theme(page, 'dark')
  }

  const PROJECT = { project_id: 'prj_' + '3'.repeat(32), name: 'Harbour film', revision: 1, approved_roots: ['C:/music'], shoot: { revision: 1, state: { approvedRoots: ['C:/music'] } } }
  const views = scriptViews(PROJECT.name)
  const booth = frameData().booth
  const WALK = !ONLY || [...ONLY].some(p => p !== 'image-hermes')
  for (const size of WALK ? SIZES : []) {
    const narrow = size < 900
    PL.frame = narrow ? { w: size, h: 790 } : null
    await page.setViewportSize(narrow ? { width: size + 960, height: 790 } : { width: size, height: 791 })
    await page.evaluate(() => { for (const k of Object.keys(window.__storage || {})) delete window.__storage[k]; window.__storage['filmSuite.page.module'] = 'image'; window.__storage['filmSuite.page.jobsOpen'] = false })
    PL.shootLive = true; PL.modelMode = 'ready'; PL.v2Mode = 'v2'; PL.liveMode = null
    // every take finishes; /projects/review/* answered like review.cjs' fake so Take A/B opens (lane w30-inv walk)
    const TAKES_OK = () => { const base = window.fakeRest; const R = { list: [] }
      window.fakeRest = (url, opts = {}) => { const b = opts.body || {}
        if (url === '/poll' && window.__fake && window.__fake.shootJobs[b.id]) window.__fake.shootJobs[b.id].fail = false
        if (url === '/projects/review/start') { const t = b.takes.map((x, i) => ({ id: x.id, label: x.label, sha256: String(i + 1).repeat(64) })); const c = { schema: 'studio.take-review/1', kind: 'comparison', comparison_id: 'cmp_' + '1'.repeat(32), shot: b.shot, blind: b.blind, by: b.by, at: 1, a: t[0], b: t[1], picked: b.takes.map(x => x.id), notes: [], decision: null }; R.list.unshift(c); return Promise.resolve(JSON.parse(JSON.stringify({ comparison: c }))) }
        if (url === '/projects/review/read') return Promise.resolve(JSON.parse(JSON.stringify({ schema: 'studio.take-review/1', project_id: b.project_ref && b.project_ref.project_id, comparisons: R.list, open: R.list.filter(c => !c.decision).map(c => c.comparison_id), decisions: [] })))
        return base(url, opts) } }
    await PL.install('full', { before: [seedScript(frameData({ views, timeline: booth, script: { [PROJECT.project_id]: { revision: 1, view: views.imported } } })), FRAME_FAKE, TAKES_OK] })
    await page.evaluate(p => { window.__shootContext.set({ kind: 'project', project: p, contextEpoch: 3001 }); window.hermesDesktop.selectPaths = async () => ['C:/music/long-song.wav'] }, PROJECT)
    await sig('[data-testid="frame-bar"]')
    const IM = '[data-slot="image"] ', SH = '[data-slot="shoot"] ', TL = '[data-slot="timeline"] '
    const go = async id => { await tap(`[data-testid="frame-bar"] [data-testid="frame-page-${id}"]`); await settle() }
    const showMedia = async () => { if (narrow) return; if (await page.locator(MC.SHOW_COL).count()) { await tap(MC.SHOW_COL); await settle() } }

    await go('image'); await showMedia()
    await sig(IM + '[data-testid="fim-model"][data-source="catalog"]')
    await capture('image-empty', size)
    await page.fill(IM + 'textarea[aria-label="Prompt"]', 'a quiet harbour at dawn').catch(() => {})
    await page.fill(IM + 'input[aria-label="Batch"]', '2').catch(() => {})
    await tap(IM + '[data-testid="fim-generate"]')
    await page.waitForFunction(s => document.querySelectorAll(s + '[data-testid="fw-grid-tile"][data-state="done"], ' + s + '[data-testid="image-result"] img').length >= 1, IM, { timeout: 20000 }).catch(() => {})
    await settle()
    await capture('image', size)
    if (await tap(IM + '[data-testid="fim-survey-open"]')) { await sig(IM + '[data-testid="fsv-cell"] img', 6000); await capture('image-survey', size); await page.keyboard.press('Escape'); await settle() }

    await tap('[data-testid="frame-bar"] [data-testid="frame-page-start"]'); await sig('[data-testid="project-start"], [data-testid="start-lockup"]', 4000); await settle()
    await capture('start', size)

    await go('script'); await sig('[data-slot="script"] [data-testid="script-shell"]', 6000)
    await capture('script', size)

    await go('music'); await showMedia()
    if (await sig(SH + '[data-testid="fmu-empty"]', 6000)) {
      await settle(); await capture('audio-empty', size, 'no song open', ['5']); await PL.shot(`dg-audio-empty-${size}`)
      /* AUD-055: no Choose on empty Audio */ await require('./audio-edit-open-song.cjs')(page, SH)
    }
    await sig(SH + '[data-testid="mpro-transport"]', 15000)
    await page.waitForFunction(s => { const e = document.querySelector(s + '[data-testid="mpro"]'); return e && e.dataset.analysis }, SH, { timeout: 9000 }).catch(() => {})
    await settle()
    await capture('audio', size)
    // w39-p2-wins item 1: Audio Create is measured too (its head was 45 px), and Create|Edit lands at the same x/y.
    const modeAt = () => page.evaluate(s => { const e = document.querySelector(s + '[data-testid="aud-mode"]'); if (!e) return null; const r = e.getBoundingClientRect(); return [Math.round(r.left), Math.round(r.top)] }, SH)
    const editAt = await modeAt(); await PL.shot(`dg-audio-edit-${size}`)
    // r128ui: the timeline region's keyboard focus ring stays visible with the work flush: drawn, and inside every
    // clipping ancestor (an outer ring would be cut at the Media column, the bar and the inspector).
    const ring = await page.evaluate(s => {
      const e = document.querySelector(s + '.mpro-root'); if (!e) return null
      e.focus({ focusVisible: true })
      const cs = getComputedStyle(e), w = parseFloat(cs.outlineWidth) || 0, off = parseFloat(cs.outlineOffset) || 0, r = e.getBoundingClientRect()
      const out = w + off // how far the ring reaches past the box
      let cut = 0
      // an ancestor that clips (hidden / clip) cuts the ring; a scroller only moves it out of view, and what lies above a
      // scroller clips the scroller's viewport, not the ring (that axis stops counting there)
      const clips = v => v === 'hidden' || v === 'clip', scrolls = v => v === 'auto' || v === 'scroll'
      let ax = true, ay = true
      for (let p = e.parentElement; p && p !== document.body && (ax || ay); p = p.parentElement) { const ps = getComputedStyle(p), q = p.getBoundingClientRect(); if (ax && clips(ps.overflowX)) cut = Math.max(cut, q.left - (r.left - out), (r.right + out) - q.right); if (ay && clips(ps.overflowY)) cut = Math.max(cut, q.top - (r.top - out), (r.bottom + out) - q.bottom); if (scrolls(ps.overflowX)) ax = false; if (scrolls(ps.overflowY)) ay = false }
      const res = { focused: document.activeElement === e, style: cs.outlineStyle, width: w, offset: off, cut: Math.round(cut) }
      e.blur(); return res
    }, SH)
    PL.step(Boolean(ring && ring.focused && ring.style !== 'none' && ring.width >= 2 && ring.cut <= 0), `${at} ${size}: the Audio timeline region shows its focus ring, not clipped ${JSON.stringify(ring)}`)
    // r128ui: the inspector hidden (Ctrl+[): the work reaches the page's right edge, flush like Cut.
    if (!narrow && (!ONLY || ONLY.has('audio-noinsp'))) {
      await page.evaluate(() => { if (document.activeElement && document.activeElement.blur) document.activeElement.blur() })
      await page.keyboard.press('Control+BracketLeft')
      if (await page.waitForFunction(s => { const e = document.querySelector(s + '[data-testid="fmu-aside"]'); return !(e && e.getClientRects().length) && Boolean(document.querySelector(s + '[data-testid="aud-insp-show"]')) }, SH, { timeout: 4000 }).then(() => true, () => false)) {
        await settle(); await capture('audio-noinsp', size, 'inspector hidden (Ctrl+[)', ['5']); await PL.shot(`dg-audio-noinsp-${size}`)
      } else PL.step(false, `${at} ${size}: Ctrl+[ did not hide the Audio inspector`)
      await page.keyboard.press('Control+BracketLeft')
      await page.waitForFunction(s => { const e = document.querySelector(s + '[data-testid="fmu-aside"]'); return Boolean(e && e.getClientRects().length) }, SH, { timeout: 4000 }).catch(() => {}); await settle()
    }
    if (await tap(SH + '[data-testid="aud-mode"] button:has-text("Create")')) {
      await sig(SH + '[data-testid="aud"]', 6000); await settle()
      const createAt = await modeAt()
      PL.step(Boolean(editAt && createAt) && editAt[0] === createAt[0] && editAt[1] === createAt[1], `${at} ${size}: Audio Create|Edit sits at the same x/y in Edit ${JSON.stringify(editAt)} and Create ${JSON.stringify(createAt)}`)
      await capture('audio-create', size); await PL.shot(`dg-audio-create-${size}`)
      await tap(SH + '[data-testid="aud-mode"] button:has-text("Edit")'); await settle()
    } else PL.step(false, `${at} ${size}: Audio Create|Edit not found`)

    await go('shoot'); await showMedia()
    await sig(SH + '[data-testid="fsh"]', 8000)
    await capture('video-empty', size)
    try { await require('./video-pick.cjs')(() => PL.page, SH).pickProvider('comfyui-local') } catch (e) {}
    for (let n = 1; n <= 2; n++) {
      await page.fill(SH + '[data-testid="fsh-prompt-input"]', `[Shot 3] The red boat slips out of the harbour ${n}`).catch(() => {})
      await page.waitForFunction(s => { const g = document.querySelector(s + '[data-testid="fsh-generate"]'); return g && !g.disabled && g.getAttribute('aria-disabled') !== 'true' }, SH, { timeout: 6000 }).catch(() => {})
      await tap(SH + '[data-testid="fsh-generate"]')
      await page.waitForFunction(([s, n]) => document.querySelectorAll(s + '[data-testid="fsh-take"][data-state="done"]').length >= n, [SH, n], { timeout: 25000 }).catch(() => {})
    }
    await settle()
    await capture('video', size)
    await page.waitForFunction(() => Object.values(window.__fake.shootJobs).every(j => j.state !== 'running'), null, { timeout: 25000 }).catch(() => {})
    await tap(SH + '[data-testid="fw-dock-tab-take"]')
    await page.waitForFunction(s => { const b = document.querySelector(s + '[data-testid="review-compare"]'); return b && !b.disabled && b.getAttribute('aria-disabled') !== 'true' }, SH, { timeout: 8000 }).catch(() => {})
    if (await tap(SH + '[data-testid="review-compare"]')) {
      await sig(SH + '[data-testid="review-start"]', 4000)
      await tap('[data-testid="review-start"]')
      if (await sig('[data-testid="review-view"]', 6000)) { await settle(); await capture('video-compare', size) }
      await tap('[data-testid="review-close"]'); await page.keyboard.press('Escape'); await settle()
    }

    await go('timeline'); await showMedia()
    await sig(TL + '[data-testid="tl"][data-state="ready"]', 8000); await settle()
    await capture('cut', size)
    await go('deliver'); await sig('[data-testid="tl-deliver"]', 6000); await settle()
    await capture('deliver', size)
    // w39-p2-wins item 3: "Not checked" (the check route is not faked here) carries the alert glyph, no typed '!'.
    const ncMark = await page.evaluate(() => { const e = document.querySelector('[data-testid="tl-deliver-check"][data-state="error"]'); if (!e) return null; const m = e.querySelector('.tld-mark.is-warn'); return { text: e.textContent, mark: Boolean(m && m.querySelector('svg.fw-ic')), typed: [...e.querySelectorAll('b')].map(b => b.textContent) } })
    if (ncMark) PL.step(ncMark.mark && !ncMark.typed.length && /^Not checked/.test(ncMark.text), `${at} ${size}: Deliver "Not checked" carries the alert glyph ${JSON.stringify(ncMark)}`)
    await PL.shot(`dg-deliver-${size}`)

    await go('image')
    if (await tap('[data-testid="film-suite-media-tab"]')) {
      await sig('[data-testid="film-suite-media"]', 6000); await settle()
      await capture('media-library', size)
      const vids = page.locator('[data-testid="film-suite-media"] [data-testid="media-tile"][data-kind="video"]')
      const tile = (await vids.count()) ? vids.first() : page.locator('[data-testid="film-suite-media"] [data-testid="media-tile"]').first()
      if (await tile.count()) { await tile.dblclick().catch(() => {}); if (await sig('[data-testid="lb-stage"]', 5000)) { await settle(); await capture('media-preview', size) } await page.keyboard.press('Escape'); await settle() }
      await page.keyboard.press('Escape'); await settle()
    }
  }

  // GEM-207: a Hermes direct job on an empty Image stage (the running line "Hermes · Running · 0:10"), 496 / 1456 / 1920.
  if (!ONLY || ONLY.has('image-hermes')) {
    for (const size of (process.env.DG_HSIZES || '496,1456,1920').split(',').map(Number)) {
      const narrow = size < 900
      PL.frame = narrow ? { w: size, h: 790 } : null
      await page.setViewportSize(narrow ? { width: size + 960, height: 790 } : { width: size, height: size > 1600 ? 1080 : 791 })
      await page.evaluate(() => { for (const k of Object.keys(window.__storage || {})) delete window.__storage[k]; window.__storage['filmSuite.page.module'] = 'image'; window.__storage['filmSuite.page.jobsOpen'] = false })
      PL.shootLive = false; PL.modelMode = 'ready'; PL.v2Mode = 'v2'; PL.liveMode = null; PL.pushEvents = true
      await PL.install('full')
      const IM = '[data-slot="image"] '
      await sig(IM + '[data-testid="fim-model"][data-source="catalog"]')
      await page.waitForFunction(() => window.__fake.pings > 0 && (window.__emitted || []).some(e => e.name === 'hello'), null, { timeout: 8000 }).catch(() => {})
      await page.waitForFunction(() => Boolean(window.__fake.lastJobsBody && window.__fake.lastJobsBody.owner_scope), null, { timeout: 8000 }).catch(() => {})
      const id = 'imgjob_' + ('d' + size).padEnd(32, '0')
      await page.evaluate(id => { const S = window.__fake; S.runs[id] = { prompt: 'a lighthouse at dusk, film still', seed: 7, render_spec: null, polls: 0, hue: 40 }; S.hold = id
        window.__emit('jobs.changed', { job_ids: [id], reason: 'submitted', by: 'hermes', owner_scope: S.lastJobsBody.owner_scope }) }, id)
      const by = await sig(IM + '[data-testid="fw-live-by"]', 4000)
      if (!by) console.log(`dg image-hermes ${size}: no Hermes running line ` + JSON.stringify(await page.evaluate(s => ({ live: !!document.querySelector(s + '[data-testid="fw-live-line"]'), pings: window.__fake.pings, emitted: (window.__emitted || []).map(e => e.name).slice(-6), jobs: !!window.__fake.lastJobsBody }), IM)))
      await capture('image-hermes', size, 'Hermes job running on an empty stage')
      await page.evaluate(id => { window.__fake.hold = null; window.__emit('jobs.changed', { job_ids: [id], reason: 'published', owner_scope: window.__fake.lastJobsBody.owner_scope }) }, id)
      PL.pushEvents = false
    }
  }
  PL.frame = null

  const out = process.env.DG_OUT || path.join(PL.work, 'design-gate.json')
  fs.writeFileSync(out, JSON.stringify({ plant: process.env.DG_PLANT || null, rows }, null, 1))
  console.log(`dg table: ${out}`)
  for (const line of G.LINES) {
    const per = rows.map(r => ({ r, x: r.res.find(z => z.line === line) })).filter(z => z.x)
    const fails = per.filter(z => z.x.status === 'fail'), pend = per.filter(z => z.x.status === 'pending')
    if (G.PENDING[line]) { console.log(`pending:${line} (${G.PENDING[line]}) measured on ${pend.length} states: ${[...new Set(pend.map(z => z.r.page + ' ' + z.x.got))].slice(0, 6).join(' | ')}`); continue }
    if (!ASSERT.has(line)) { console.log(`not asserted:${line} ${fails.length} failing states`); continue }
    const pages = [...new Set(fails.map(z => z.r.page))]
    PL.step(fails.length === 0 && per.length > 0, `${at} line ${line}: ${per.filter(z => z.x.status === 'ok').length} states ok, ${fails.length} fail${pages.length ? ' on ' + pages.join(', ') + ' ' + JSON.stringify(fails.slice(0, 3).map(z => `${z.r.page}@${z.r.size}/${z.r.mode}: ${z.x.got}`)) : ''}`)
  }
  PL.step(rows.length > 0, `${at}: ${rows.length} page states measured, pending lines ${Object.keys(G.PENDING).map(k => 'pending:' + k).join(' ')}`)
}
