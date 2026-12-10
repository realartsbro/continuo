'use strict'
// Design gate (GEM-205, DESIGN.md "### Design gate (GEM-205)"): the 13 measured lines of the approved shared components
// (DESIGN.md "Shared components (approved)"), plus line H (GEM-207: the Hermes mark is an inline icon, <= 20 px).
// DOM geometry and computed style only, never a look at a picture.
//
//   facts(page)        in-page measurement of one page state -> raw numbers (no verdicts)
//   judge(facts, ctx)  -> [{ line, status: 'ok' | 'fail' | 'na' | 'pending', got }] for ctx { page, size, mode }
//   PENDING            lines whose shared component is not built yet (DESIGN.md points 6, 7, 10): measured, counted and
//                      listed as pending:<point>, never silently skipped and never green.
//
// The page walk lives in checks/page-live/design-gate.cjs (page-live section DesignGate, --only DesignGate): every
// inventory page at 1456 and 496 (and the Hermes running state at 496 / 1456 / 1920), dark and light, three samples over
// 1.5 s per state (a state that alternates is a FAIL: the artist caught a flicker a still screenshot hid).
//
// Run alone (gate check, fast): `node checks/design-gate.cjs [plugin.js]` = the self-test: a recorded clean state judges
// green, and one planted deviation per line (bar 44 px, Undo after a tool, panel row 40 px, a <select> in the column, a
// 37 px gutter, suite bar 34, video tabs 40, a sentence in an empty area, a disabled control at opacity 1, an unclassed
// button, a 160 px Hermes mark, an alternating sample) turns exactly that line red.
const DOC_PAGES = new Set(['audio', 'cut', 'deliver', 'image', 'image-empty', 'image-survey', 'script', 'video', 'video-compare', 'video-empty', 'image-hermes'])
const PENDING = { 6: 'transport (.tlt everywhere) not switched yet', 7: 'scrub strip without a timeline not switched yet', 10: 'Hermes tooltip (SDK Tip) not built yet' }
const LINES = ['1', '2', '3', '4', '5', '6', '7', '8', '9', '10', '11', '12', '13', 'H', 'B', 'S']

// In-page: one page state's facts. Only parts the artist can see count (on top at one of five points inside the box).
function facts(page) {
  return page.evaluate(() => {
    const root = document.querySelector('[data-testid="film-suite-page"]') || document.body
    const pr = (document.querySelector('#page') || document.body).getBoundingClientRect()
    const vis = e => { if (!e || !e.getClientRects().length || e.closest('[hidden]')) return false; const cs = getComputedStyle(e); if (cs.visibility === 'hidden' || cs.display === 'none') return false; const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0 && r.right > pr.left && r.left < pr.right && r.bottom > pr.top && r.top < pr.bottom }
    const onTop = e => { const r = e.getBoundingClientRect(); return [[.5, .5], [.2, .5], [.8, .5], [.5, .25], [.5, .75]].some(([fx, fy]) => { const x = r.left + r.width * fx, y = r.top + r.height * fy; if (x < 0 || y < 0 || x >= innerWidth || y >= innerHeight) return false; const t = document.elementFromPoint(x, y); return t && (e === t || e.contains(t) || t.contains(e)) }) }
    const seen = e => vis(e) && onTop(e)
    const box = e => { const r = e.getBoundingClientRect(); return { x: Math.round(r.left - pr.left), y: Math.round(r.top - pr.top), w: Math.round(r.width), h: Math.round(r.height), r: Math.round(r.right - pr.left), b: Math.round(r.bottom - pr.top) } }
    const all = (sel, scope = root) => [...scope.querySelectorAll(sel)]
    const outer = els => els.filter(e => !els.some(o => o !== e && o.contains(e)))
    const cls = e => String(e.className && e.className.baseVal !== undefined ? e.className.baseVal : e.className || '')
    const tid = e => e.getAttribute('data-testid') || ''
    const name = e => (e.getAttribute('aria-label') || e.innerText || e.getAttribute('title') || tid(e) || cls(e) || e.tagName).replace(/\s+/g, ' ').trim().slice(0, 40)
    const px = v => parseFloat(v) || 0
    const F = { pageW: Math.round(pr.width), pageH: Math.round(pr.height) }

    // ---- line 1 + 2: the page bar ----
    const BAR = '.fw-bar, .tlv-bar, .fss2-top, .fmu-head, .aud-head, .tldp-cuthead, .fsh-vbar'
    const bars = outer(all(BAR).filter(seen))
    F.bars = bars.map(b => {
      const bb = box(b)
      const ctls = all('button, select, input, [role="button"], .fw-doc-title, [data-doc-title]', b).filter(vis).filter(e => !(e.closest('.fw-seg') && e.closest('.fw-seg') !== e && e.tagName === 'BUTTON' && e.closest('.fw-seg').closest(BAR) === b && false))
      // reading order: the controls of the bar, a segmented control counts once (its first button stands for it)
      const order = []
      for (const e of ctls) { const seg = e.closest('.fw-seg'); if (seg && seg !== b && b.contains(seg)) { if (!order.includes(seg)) order.push(seg) } else order.push(e) }
      const isUndo = e => /^(fw-undo|aud-undo-b|script-undo|fsh-tool-undo|tl-undo|undo|dlv-undo)$/.test(tid(e)) || /^Undo\b/.test(e.getAttribute('aria-label') || '')
      const isRedo = e => /^(fw-redo|aud-redo-b|script-redo|fsh-tool-redo|tl-redo|redo|dlv-redo)$/.test(tid(e)) || /^Redo\b/.test(e.getAttribute('aria-label') || '')
      const doc = order.findIndex(e => e.matches('.fw-doc-title, [data-doc-title]') && (e.textContent || '').trim())
      const framed = all('button', b).filter(vis).filter(e => !e.matches('.fw-select, [aria-haspopup], .fw-num') && !e.closest('.fw-seg, .fw-select, .fw-num'))
        .filter(e => { const cs = getComputedStyle(e); return px(cs.borderTopWidth) > 0 && cs.borderTopStyle !== 'none' && !/rgba\(0, 0, 0, 0\)|transparent/.test(cs.borderTopColor) })
      // groups = the bar's visible direct children (a .fw-grow spacer is no group); gaps between neighbours on one line
      // An action group = a direct child that holds a control (a value readout is no group: "Frame 0 f" stays a pair).
      // Gaps are measured between neighbouring action groups only, never between a value and its label.
      const act = e => e.matches('button, select, input, .fw-seg, [role="group"]') || Boolean(e.querySelector('button, select, input'))
      // The document name and its Undo / Redo are one group ("directly after the document name", line 2).
      const pairStart = e => e.matches('.fw-undoredo, [data-testid="fw-undo"]') || Boolean(e.querySelector(':scope > [data-testid="fw-undo"]'))
      const kids = [...b.children].filter(vis).filter(e => !e.matches('.fw-grow') && act(e)).map(e => ({ ...box(e), pair: pairStart(e) })).sort((a, c) => a.x - c.x)
      const gaps = []
      for (let i = 1; i < kids.length; i++) if (Math.abs(kids[i].y - kids[i - 1].y) < 8 && !kids[i].pair) gaps.push(kids[i].x - kids[i - 1].r)
      const kidsDump = [...b.children].filter(vis).map(e => `${e.tagName.toLowerCase()}.${cls(e).split(' ').slice(0, 2).join('.')}[${tid(e)}] "${name(e).slice(0, 18)}" ${box(e).x}+${box(e).w}`)
      // GEM-209: a control the bar clips (past its right edge, or past the page's) counts as cut, whatever the overflow style
      const br = b.getBoundingClientRect(), edge = Math.min(br.right, pr.right)
      const clipped = all('button, select, input', b).filter(e => e.getClientRects().length && getComputedStyle(e).visibility !== 'hidden').filter(e => e.getBoundingClientRect().right > edge + 1).map(name)
      return { cls: cls(b).slice(0, 60), testid: tid(b), ...bb, framed: framed.map(name), gaps, over: Math.max(b.scrollWidth - b.clientWidth, clipped.length ? 2 : 0), clipped, kids: kidsDump,
        undo: order.findIndex(isUndo), redo: order.findIndex(isRedo), doc, n: order.length, first: order.slice(0, 6).map(name),
        // "directly after the document name": the space between the name's right edge and Undo (px)
        docGap: doc >= 0 && order.findIndex(isUndo) > doc ? Math.round(order[order.findIndex(isUndo)].getBoundingClientRect().left - order[doc].getBoundingClientRect().right) : null }
    })
    // the work column: the top of the column the bar heads (the stage / lanes / sheet)
    const WORK = '[data-testid="fim-stage"], [data-testid="fsh-stage"], [data-testid="tl-monitor"], [data-testid="fmu-main"], [data-testid="script-page"], .fss2-page, [data-testid="tl-deliver-mid"], [data-testid="mpro"]'
    const work = all(WORK).find(vis)
    F.work = work ? box(work) : null

    // ---- line 3: panel title rows ----
    const HEADS = '.fmc-head, .fw-dtabs, .fsh-rtabs, .fw-sheet-h, .fss2-insp-h, .tldq-top'
    F.heads = outer(all(HEADS).filter(seen)).map(e => ({ cls: cls(e).slice(0, 50), testid: tid(e) || (e.querySelector('[data-testid]') || { getAttribute: () => '' }).getAttribute('data-testid'), ...box(e) }))

    // ---- line 4 + 5: the Media column ----
    const col = all('[data-testid="media-column"]').find(seen)
    if (col) {
      const head = col.querySelector('.fmc-head'), funnel = all('[data-testid="media-col-filter"]', col).filter(vis), count = col.querySelector('[data-testid="media-col-count"]')
      const line = col.querySelector('[data-testid="media-col-filter-line"]')
      F.col = { ...box(col), selects: all('select', col).filter(vis).length, types: all('.fmc-types', col).filter(vis).length, funnels: funnel.length,
        importInHead: Boolean(head && head.querySelector('[data-testid="media-col-import"]')), footer: count ? count.textContent.replace(/\s+/g, ' ').trim() : null,
        filterOn: funnel.length ? funnel[0].getAttribute('aria-pressed') === 'true' && !document.querySelector('[data-testid="media-col-filter-menu"]') : false,
        filterLine: Boolean(line && vis(line)) }
    } else F.col = null
    const INSP = '[data-testid="fim-controls"], .fw-insp, .fw-dock, .tli, [data-testid="tl-deliver-set"], .fss2-insp, .aei'
    const insp = all(INSP).find(seen)
    F.insp = insp ? box(insp) : null
    F.splits = all('.fw-split').filter(vis).map(e => ({ testid: tid(e), ...box(e) }))
    // r128ui (the Audio page's padding bands): the work container's box includes its padding, so line 5 passed while
    // the Audio work sat 17 px in. F.edge reads the content edge: from the work container down through every wrapper
    // that paints nothing (no fill, no border) and holds exactly one in-flow child, to the first level with content;
    // that level's in-flow rows (not the side panel, not a grip, not an absolute overlay), cut to the work's box, span
    // the content box. Where that span sits centred in its parent's content box on one axis (a letterboxed picture, a
    // centred page of text), it counts from the parent's content box on that axis: centring is no band, padding is.
    // Each gap is the containers' padding plus the first / last row's offset in one number: left against the Media
    // column's right edge when it borders the work (else the work's left), top and bottom against the work's own box
    // (the page bar and line B hold those edges), right against the side panel beside the work (else the work's right).
    // Audio Create has no work container of its own (fmu-main is hidden): its edge is read on fmu-create.
    F.edge = null
    const edgeWork = work || all('[data-testid="fmu-create"]').find(vis)
    if (edgeWork) {
      const skip = INSP + ', .fw-split, [data-testid="fmu-aside"]'
      const clear = c => !c || /rgba\(0, 0, 0, 0\)|transparent/.test(c)
      const paints = e => { const cs = getComputedStyle(e); return !clear(cs.backgroundColor) || cs.backgroundImage !== 'none' || ['Top', 'Right', 'Bottom', 'Left'].some(s => px(cs['border' + s + 'Width']) > 0 && cs['border' + s + 'Style'] !== 'none' && !clear(cs['border' + s + 'Color'])) }
      const flat = n => { // in-flow rows; a host whose content is all positioned (the Image stage) gives those instead
        const out = [], pos = []
        for (const c of n.children) {
          if (c.matches(skip)) continue
          const cs = getComputedStyle(c)
          if (cs.display === 'contents') { out.push(...flat(c)); continue }
          if (cs.position === 'fixed' || !c.getClientRects().length || cs.visibility === 'hidden') continue
          const b = c.getBoundingClientRect(); if (b.width < 2 || b.height < 2) continue
          ;(cs.position === 'absolute' ? pos : out).push(c)
        }
        return out.length ? out : pos
      }
      const inner = e => { const r = e.getBoundingClientRect(), cs = getComputedStyle(e); return { l: r.left + px(cs.borderLeftWidth) + px(cs.paddingLeft), t: r.top + px(cs.borderTopWidth) + px(cs.paddingTop), r: r.right - px(cs.borderRightWidth) - px(cs.paddingRight), b: r.bottom - px(cs.borderBottomWidth) - px(cs.paddingBottom) } }
      const wr = edgeWork.getBoundingClientRect()
      let host = edgeWork, rows = flat(edgeWork); const path = []
      while (rows.length === 1 && !paints(rows[0]) && flat(rows[0]).length) { host = rows[0]; path.push(cls(host).split(' ')[0] || host.tagName); rows = flat(host) }
      if (rows.length) {
        let u = null
        for (const row of rows) { const q = row.getBoundingClientRect(); u = u ? { l: Math.min(u.l, q.left), t: Math.min(u.t, q.top), r: Math.max(u.r, q.right), b: Math.max(u.b, q.bottom) } : { l: q.left, t: q.top, r: q.right, b: q.bottom } }
        u = { l: Math.max(u.l, wr.left), t: Math.max(u.t, wr.top), r: Math.min(u.r, wr.right), b: Math.min(u.b, wr.bottom) }
        const pc = inner(host)
        if (u.l - pc.l > 1 && Math.abs((u.l - pc.l) - (pc.r - u.r)) <= 1) { u.l = pc.l; u.r = pc.r }
        if (u.t - pc.t > 1 && Math.abs((u.t - pc.t) - (pc.b - u.b)) <= 1) { u.t = pc.t; u.b = pc.b }
        const W = box(edgeWork), c = { x: Math.round(u.l - pr.left), y: Math.round(u.t - pr.top), r: Math.round(u.r - pr.left), b: Math.round(u.b - pr.top) }
        const cb = col ? box(col) : null, ib = insp ? box(insp) : null
        const left = cb && cb.r <= W.x + 1 ? cb.r : W.x
        const right = ib && ib.x >= W.r - 1 ? ib.x : W.r
        // below 900 px the side panel stacks under the work inside the same container: the bottom edge is its top
        const under = all(skip, edgeWork).filter(e => e.getClientRects().length).map(box).filter(b => b.y >= c.b - 1 && b.x < c.r && b.r > c.x).map(b => b.y)
        const bottom = Math.min(W.b, ...under)
        // r128ui (one line per edge): where the work touches a neighbour that draws its own 1 px line (the Media
        // column's right edge, the page bar's bottom, the docked inspector's left edge, the suite bar's top), no visible
        // element of the work may draw a border on that side within 2 px of it: two lines side by side read as a band.
        // A border clipped away (overflow, clip-path) draws nothing and does not count.
        const lines = []
        const sb = all('[data-testid="frame-bar"]').find(vis), susy = sb && Math.abs(box(sb).y - W.b) <= 2 ? box(sb).y : null
        const nb = { Left: cb && cb.r <= W.x + 1 ? cb.r : null, Top: (F.bars.filter(x => x.b <= W.y + 1 && x.r > W.x && x.x < W.r).map(x => x.b).sort((m, n) => n - m)[0]) ?? null, Right: ib && ib.x >= W.r - 1 ? ib.x : null, Bottom: susy }
        // the part of an element left visible by its own clip-path and every clipping ancestor (overflow, clip-path inset)
        const inset = (cp, r) => { const m = /^inset\(([^)]*)\)/.exec(cp || ''); if (!m) return r; const v = m[1].split(/\s+/).map(px); const [t1, r1 = t1, b1 = t1, l1 = r1] = v; return { l: r.l + l1, t: r.t + t1, r: r.r - r1, b: r.b - b1 } }
        const visRect = e => {
          const q = e.getBoundingClientRect(); let v = inset(getComputedStyle(e).clipPath, { l: q.left, t: q.top, r: q.right, b: q.bottom })
          for (let n = e.parentElement; n && n !== document.body; n = n.parentElement) {
            const ns = getComputedStyle(n), nr = n.getBoundingClientRect(); let k = inset(ns.clipPath, { l: -1e6, t: -1e6, r: 1e6, b: 1e6 })
            if (ns.clipPath && ns.clipPath !== 'none') k = inset(ns.clipPath, { l: nr.left, t: nr.top, r: nr.right, b: nr.bottom })
            if (ns.overflowX !== 'visible') { k.l = Math.max(k.l, nr.left); k.r = Math.min(k.r, nr.right) }
            if (ns.overflowY !== 'visible') { k.t = Math.max(k.t, nr.top); k.b = Math.min(k.b, nr.bottom) }
            v = { l: Math.max(v.l, k.l), t: Math.max(v.t, k.t), r: Math.min(v.r, k.r), b: Math.min(v.b, k.b) }
          }
          return v
        }
        for (const e of edgeWork.querySelectorAll('*')) {
          if (e.closest(skip) || !e.getClientRects().length) continue
          const cs = getComputedStyle(e); if (cs.visibility === 'hidden' || cs.position === 'fixed') continue
          const q = box(e); if (q.w < 1 || q.h < 1) continue
          for (const s of ['Left', 'Top', 'Right', 'Bottom']) {
            const bw = px(cs['border' + s + 'Width'])
            if (nb[s] == null || !(bw > 0) || cs['border' + s + 'Style'] === 'none' || clear(cs['border' + s + 'Color'])) continue
            const at = s === 'Left' ? q.x : s === 'Right' ? q.r : s === 'Top' ? q.y : q.b
            const len = s === 'Left' || s === 'Right' ? q.h : q.w
            if (Math.abs(at - nb[s]) > 2 || len < 4) continue
            // the border's own pixels must still be visible (a clipped border draws nothing)
            const r = e.getBoundingClientRect(), v = visRect(e)
            const shown = s === 'Left' ? v.l < r.left + bw - 0.5 : s === 'Right' ? v.r > r.right - bw + 0.5 : s === 'Top' ? v.t < r.top + bw - 0.5 : v.b > r.bottom - bw + 0.5
            const along = s === 'Left' || s === 'Right' ? v.b - v.t : v.r - v.l
            if (!shown || along < 4) continue
            lines.push(`${s.toLowerCase()} ${(cls(e).split(' ')[0] || e.tagName)}[${tid(e)}] at ${at} vs ${nb[s]}`)
          }
        }
        F.edge = { on: tid(edgeWork), lines: [...new Set(lines)].slice(0, 12), content: c, left: c.x - left, top: c.y - W.y, right: right - c.r, bottom: bottom - c.b, against: { left, top: W.y, right, bottom }, path,
          rows: rows.slice(0, 6).map(r => `${(cls(r).split(' ')[0] || r.tagName)}[${tid(r)}] ${box(r).x},${box(r).y} ${box(r).w}x${box(r).h}`) }
      }
    }

    // ---- line 6 + 7 (pending): players and scrub ----
    F.transports = all('.tlt, .fsh-bar, .frv-bar, .mus-tp, .fsp-ctl-transport, [data-testid="mpro-transport"], .aud-transport, [data-testid="fsh-transport"]').filter(seen).map(e => ({ cls: cls(e).slice(0, 40), tlt: e.classList.contains('tlt'), h: box(e).h, range: e.querySelectorAll('input[type=range]').length }))
    F.ranges = all('input[type=range]').filter(vis).map(name)
    F.videoControls = all('video[controls]').filter(vis).length

    // ---- line 8: suite bar ----
    const fb = all('[data-testid="frame-bar"]').find(vis)
    if (fb) {
      const host = document.querySelector('.fw') || root, probe = document.createElement('span')
      probe.style.cssText = 'position:absolute;border-top:1px solid var(--fw-line)'; host.appendChild(probe)
      const line = getComputedStyle(probe).borderTopColor; probe.remove()
      F.suite = { ...box(fb), lineColor: getComputedStyle(fb).borderTopColor, fwLine: line,
        tabs: all('.fsb-tab', fb).filter(vis).map(t => ({ id: t.getAttribute('data-page'), icon: t.classList.contains('is-icon'), ...box(t) })) }
    } else F.suite = null

    // ---- line 9: the Video right panel ----
    const vtabs = all('.fsh-rtabs, .fsh-dock .fw-dtabs').filter(seen)
    const h = sel => { const e = all(sel).find(seen); return e ? box(e).h : null }
    F.video = { tabs: vtabs.map(e => box(e).h), mode: h('[data-testid="fsh-mode-switch"]'), model: h('[data-testid="fsh-target"]'), count: h('[data-testid="fsh-count-n"]') }

    // ---- line 10 (pending): native title tooltips on chrome ----
    F.titles = all('[title]').filter(vis).filter(e => !e.matches('img')).length

    // ---- line 11: empty areas ----
    F.empties = outer(all('[data-testid*="empty"], [data-empty]').filter(e => vis(e) || e.getClientRects().length)).filter(e => !e.closest('[hidden]') && !e.matches('[aria-hidden="true"]') && getComputedStyle(e).display !== 'none').map(e => {
      // rendered buttons (a well scrolled below the fold still holds its button: rendered = has a box, not hidden)
      const btns = all('button', e).filter(b => b.getClientRects().length && getComputedStyle(b).visibility !== 'hidden' && !b.closest('[hidden]'))
      const texts = []
      const walk = n => { for (const c of n.childNodes) { if (c.nodeType === 3 && c.textContent.trim() && !c.parentElement.closest('button') && c.parentElement.getClientRects().length) texts.push(c.textContent.trim().slice(0, 40)); else if (c.nodeType === 1) walk(c) } }
      walk(e)
      // w35-ui item 7: a button with no text of its own (the label passed as the jsx key) counts as blank.
      const blank = btns.filter(b => !b.textContent.trim()).length
      return { testid: tid(e), buttons: btns.length, blank, texts, ...box(e) }
    })

    // ---- line 12: disabled controls ----
    const lum = c => { const m = /rgba?\(([^)]+)\)/.exec(c || ''); if (!m) return null; const p = m[1].split(/[ ,/]+/).filter(Boolean).map(Number); const f = v => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4 }; return { l: 0.2126 * f(p[0]) + 0.7152 * f(p[1]) + 0.0722 * f(p[2]), a: p.length > 3 ? p[3] : 1, p } }
    const ground = e => { for (let n = e.parentElement; n; n = n.parentElement) { const c = lum(getComputedStyle(n).backgroundColor); if (c && c.a >= 1) return c } return lum(getComputedStyle(document.body).backgroundColor) }
    const effOpacity = e => { let o = 1; for (let n = e; n && n !== document.body; n = n.parentElement) o *= Number(getComputedStyle(n).opacity); return o }
    F.disabled = all('button:disabled, [aria-disabled="true"], select:disabled, input:disabled').filter(seen).filter(e => !e.closest('[aria-disabled="true"]') || e.closest('[aria-disabled="true"]') === e).map(e => {
      const cs = getComputedStyle(e), ink = lum(cs.color), g = ground(e), op = effOpacity(e)
      let ratio = null
      if (ink && g) { const a = (ink.a == null ? 1 : ink.a) * op; const mix = ink.p.slice(0, 3).map((v, i) => v * a + g.p[i] * (1 - a)); const L = lum(`rgb(${mix.join(',')})`).l; ratio = Math.round(((Math.max(L, g.l) + 0.05) / (Math.min(L, g.l) + 0.05)) * 100) / 100 }
      return { name: name(e), testid: tid(e), cls: cls(e).slice(0, 40), opacity: Math.round(op * 100) / 100, ratio, tabbable: !e.disabled && e.tabIndex >= 0, tip: e.getAttribute('title') || e.getAttribute('data-tip') || '' }
    })

    // ---- line 13: buttons, selects, menu buttons without an fw- class of their own ----
    F.unclassed = all('button, select, [aria-haspopup="menu"], [aria-haspopup="listbox"]').filter(vis).filter(e => !/(^|\s)fw-/.test(cls(e))).map(e => tid(e) || name(e)).slice(0, 400)

    // ---- line B (GEM-211): the three columns end on one bottom line; a docked panel footer's controls are 28/32 high ----
    const colBottom = e => { if (!e) return null; const r = e.getBoundingClientRect(); return Math.round(r.bottom - pr.top) }
    const workCol = work && (work.closest('.fsp-row > *') || work)
    F.bottoms = { media: col ? colBottom(col) : null, work: workCol ? colBottom(workCol) : null, insp: insp ? colBottom(insp) : null }
    // r128ui: the inspector footer's top line stands alone: no other horizontal line of the panel (a border at least
    // 40 px long, inside every clipping ancestor) lies 1-12 px above it. Every size, every page.
    F.footLines = []
    for (const foot of all('.fw-insp-f, .fw-ins-f').filter(seen)) {
      const fr = foot.getBoundingClientRect(), panel = foot.closest(INSP) || foot.parentElement
      const clr = c => !c || /rgba\(0, 0, 0, 0\)|transparent/.test(c)
      for (const e of panel.querySelectorAll('*')) {
        if (foot.contains(e) || !e.getClientRects().length) continue
        const cs = getComputedStyle(e), r = e.getBoundingClientRect(); if (r.width < 40 || cs.visibility === 'hidden') continue
        for (const [s, y] of [['Top', r.top], ['Bottom', r.bottom - 1]]) {
          if (!(px(cs['border' + s + 'Width']) > 0) || cs['border' + s + 'Style'] === 'none' || clr(cs['border' + s + 'Color'])) continue
          const gap = fr.top - y; if (gap < 1 || gap > 12) continue
          // shown: the line's row lies inside every clipping ancestor (a section scrolled out of the body draws nothing)
          let inView = true
          for (let n = e.parentElement; n && n !== document.body; n = n.parentElement) { const ns = getComputedStyle(n); if (ns.overflowY === 'visible') continue; const nr = n.getBoundingClientRect(); if (y < nr.top || y > nr.bottom - 1) { inView = false; break } }
          if (!inView) continue
          F.footLines.push(`${(cls(e).split(' ')[0] || e.tagName)}[${tid(e)}] ${s.toLowerCase()} ${Math.round(gap)} px above ${tid(foot) || cls(foot).split(' ')[0]}`)
        }
      }
    }
    F.footCtl = all('.fw-insp-f button, .fw-insp-f select, .fw-ins-f button, .fw-ins-f select').filter(seen).map(e => ({ name: name(e), h: box(e).h }))
    // ---- line H (GEM-207): the Hermes mark ----
    F.hmarks = all('img.fw-hmark').filter(vis).map(e => ({ cls: cls(e).slice(0, 40), ...box(e) }))
    return F
  })
}

// The layout signature of a sample: what must not alternate between samples (the flicker GEM-203 had).
const signature = F => JSON.stringify([F.bars.map(b => [b.x, b.y, b.w, b.h]), F.heads.map(h => [h.x, h.y, h.w, h.h]), F.col && [F.col.x, F.col.w], F.work && [F.work.x, F.work.y, F.work.w], F.insp && [F.insp.x, F.insp.y, F.insp.w], F.suite && [F.suite.y, F.suite.h]])

// r128ui: pages whose content edge sits in by its own padding at base 0b3c3f8 (measured by line 5's content edge, the
// same in dark and light). Named, not fixed here (the r128ui lane changes the Audio page only; the orchestrator decides):
// each entry is the measured gap [left, top, right, bottom] in px at wide (>= 900) and narrow (496) size, and it is a
// ceiling: a larger gap on these pages is red, a smaller one green. Every page not listed must be flush (<= 1 px).
const EDGE_EXCEPTIONS = {
  // Video: .fsh-stage-in padding (stage + strip inset), wide 16/12/16/10, 496 8/8/8/8 (base 0b3c3f8)
  video: { wide: [16, 12, 16, 10], narrow: [8, 8, 8, 8] },
  'video-empty': { wide: [16, 12, 16, 10], narrow: [8, 8, 8, 8] },
  'video-compare': { wide: [16, 12, 16, 10], narrow: [8, 8, 8, 8] },
  // Image with pictures: the grid's own 8 px padding around the tiles (.fw-grid), wide 8/8/8/8 (at 496 one picture, flush)
  image: { wide: [8, 8, 8, 8], narrow: [0, 0, 0, 0] },
  // Media library and its preview (the library's grid on the Image stage, the lightbox over it): the same .fw-grid 8 px,
  // wide 8/8/8/8 (at 496 one picture, flush)
  'media-library': { wide: [8, 8, 8, 8], narrow: [0, 0, 0, 0] },
  'media-preview': { wide: [8, 8, 8, 8], narrow: [0, 0, 0, 0] },
  // Image survey: .fsv padding 12 around the cells, wide 12/12/12/12
  'image-survey': { wide: [12, 12, 12, 12], narrow: [12, 12, 12, 12] },
  // Script: the sheet's top margin inside the editor (CodeMirror content starts 24 px under the page bar), 0/24/0/0
  script: { wide: [0, 24, 0, 0], narrow: [0, 24, 0, 0] }
}
// r128ui: pages whose work draws its own border beside a neighbour's line (count per size class, measured on 44a8793):
// none needed; every page is held to none.
const EDGE_LINE_EXCEPTIONS = {}
// r128ui: pages with a second line just above the inspector footer at base (the count of such lines; at 496 only,
// measured on 44a8793; not fixed here, the orchestrator decides). Image: the prompt wrapper's bottom border 1 px above
// the footer's top line; Video: the composer's bottom border 1 px above fsh-foot.
const FOOT_LINE_EXCEPTIONS = {
  image: { narrow: 1 }, 'image-empty': { narrow: 1 }, 'image-hermes': { narrow: 1 }, // .fim-pwrap bottom, 1 px above .fw-insp-f
  video: { narrow: 1 }, 'video-empty': { narrow: 1 } // .fw-composer bottom, 1 px above fsh-foot
}
const EDGE_SIDES = ['left', 'top', 'right', 'bottom']
// The sides of a measured content edge that sit in further than allowed: 1 px everywhere, the named ceiling on EDGE_EXCEPTIONS.
function edgeExcept(E, page, narrow) {
  const cap = (EDGE_EXCEPTIONS[page] || {})[narrow ? 'narrow' : 'wide'] || [0, 0, 0, 0]
  return EDGE_SIDES.map((s, i) => [s, E[s], Math.max(1, cap[i])]).filter(([, v, c]) => v > c).map(([s, v]) => `${s} ${v}`)
}

function judge(F, ctx) {
  const out = [], put = (line, status, got) => out.push({ line, status, got })
  const narrow = ctx.size < 900
  const hasBar = !/^(start|media-library|media-preview)$/.test(ctx.page)
  // 1 page bar
  if (!hasBar) put('1', 'na', 'no work column')
  else {
    const b = F.bars
    const bad = []
    if (b.length !== 1) bad.push(`${b.length} bars ${JSON.stringify(b.map(x => x.cls.split(' ')[0] + '@' + x.y + '/' + x.h))}`)
    for (const x of b) {
      if (x.h !== 36) bad.push(`${x.cls.split(' ').slice(0, 2).join('.')} h ${x.h}`)
      if (x.y > 1) bad.push(`${x.cls.split(' ')[0]} top ${x.y}`)
      if (x.over > 1) bad.push(`content cut ${x.over} px ${JSON.stringify(x.clipped || [])} ${JSON.stringify(x.kids)}`)
      if (x.framed.length) bad.push(`framed ${JSON.stringify(x.framed.slice(0, 4))}`)
      const g = x.gaps.filter(v => v > 2 && v < 12)
      if (g.length) bad.push(`group gaps ${JSON.stringify(g)}`)
    }
    put('1', bad.length ? 'fail' : 'ok', bad.join('; ') || `${b[0].cls.split(' ')[0]} 36 @${b[0].y}`)
  }
  // 2 Undo/Redo
  if (!DOC_PAGES.has(ctx.page)) put('2', 'na', 'no document')
  else {
    const b = F.bars[0]
    if (!b) put('2', 'fail', 'no page bar')
    else if (b.undo < 0 || b.redo < 0) put('2', 'fail', `no ${b.undo < 0 ? 'Undo' : ''}${b.undo < 0 && b.redo < 0 ? '/' : ''}${b.redo < 0 ? 'Redo' : ''} in the bar (first ${JSON.stringify(b.first)})`)
    else if (b.redo !== b.undo + 1 || (b.doc >= 0 && b.undo !== b.doc + 1)) put('2', 'fail', `order doc ${b.doc} undo ${b.undo} redo ${b.redo}`)
    else if (b.docGap != null && b.docGap > 24) put('2', 'fail', `Undo ${b.docGap} px after the document name`)
    else put('2', 'ok', `doc ${b.doc} undo ${b.undo} redo ${b.redo} gap ${b.docGap}`)
  }
  // 3 panel title rows
  const heads = F.heads
  if (!heads.length) put('3', 'na', 'no side panel')
  else {
    const bad = heads.filter(h => h.h !== 36).map(h => `${h.cls.split(' ').slice(0, 2).join('.')} h ${h.h}`)
    const tops = [...new Set(heads.map(h => h.y))]
    if (!narrow && heads.length > 1 && Math.max(...tops) - Math.min(...tops) > 1) bad.push(`tops ${JSON.stringify(heads.map(h => h.cls.split(' ')[0] + '@' + h.y))}`)
    put('3', bad.length ? 'fail' : 'ok', bad.join('; ') || `${heads.length} rows 36 @${tops.join('/')}`)
  }
  // 4 Media header
  if (!F.col) put('4', 'na', 'no Media column')
  else {
    const c = F.col, bad = []
    if (c.selects) bad.push(`${c.selects} <select>`)
    if (c.types) bad.push('type toggles')
    if (c.funnels !== 1) bad.push(`${c.funnels} filter buttons`)
    // w36-media GEM-217 (approved): Import… lives in the library (was GEM-202). w39-p2-chrome: the head is Media · Filter;
    // the library and the column toggle are the bar's (W32Fix5 4c).
    if (c.importInHead) bad.push('Import in the title row (GEM-217: the library imports)')
    // w45-s22 (MED-041, the artist's row): the footer counts only when there is something. An empty footer passes ONLY in the
    // truly empty state: the column shows its empty well (media-col-empty, drawn when nothing is shown, nothing runs and
    // nothing loads). Anywhere else "" is a missing count.
    const trulyEmpty = c.footer === '' && F.empties.some(e => e.testid === 'media-col-empty')
    if (!trulyEmpty && (c.footer == null || !/^\d+( of \d+)? \w+( · \d+ running)?$/.test(c.footer))) bad.push(`footer ${JSON.stringify(c.footer)}`)
    if (c.filterLine !== c.filterOn) bad.push(`filter line ${c.filterLine} while filter ${c.filterOn}`)
    put('4', bad.length ? 'fail' : 'ok', bad.join('; ') || `footer "${c.footer}"`)
  }
  // 5 grips + gutter (drag, range and persistence: page-live W32Fix5 2a/2b on Image, Video, Audio, MediaColumn on Cut)
  // r128ui: plus the content edge (F.edge): the work's content touches its four neighbours (<= 1 px), at every size.
  if ((narrow || !F.col || !F.work) && !F.edge) put('5', 'na', narrow ? 'drawer at 496' : 'no Media column beside the work')
  else {
    const bad = []
    let gap = null
    if (!narrow && F.col && F.work) {
      const near = (x, edge) => Math.abs(x - edge) <= 8 || Math.abs(x + 4 - edge) <= 8
      if (!F.splits.some(s => near(s.x, F.col.r))) bad.push('no Media grip')
      if (F.insp && !F.splits.some(s => near(s.x, F.insp.x) || near(s.r, F.insp.x))) bad.push('no right panel grip')
      gap = F.work.x - F.col.r
      if (gap > 1) bad.push(`gap ${gap}`)
    }
    if (F.edge) { const off = edgeExcept(F.edge, ctx.page, narrow); if (off.length) bad.push(`content edge ${off.join(', ')} (content ${JSON.stringify(F.edge.content)} against ${JSON.stringify(F.edge.against)})`) }
    if (F.edge && F.edge.lines && F.edge.lines.length > ((EDGE_LINE_EXCEPTIONS[ctx.page] || {})[narrow ? 'narrow' : 'wide'] || 0)) bad.push(`double line at the edge ${JSON.stringify(F.edge.lines.slice(0, 4))}`)
    if ((F.footLines || []).length > ((FOOT_LINE_EXCEPTIONS[ctx.page] || {})[narrow ? 'narrow' : 'wide'] || 0)) bad.push(`double line above the inspector footer ${JSON.stringify(F.footLines.slice(0, 3))}`)
    put('5', bad.length ? 'fail' : 'ok', bad.join('; ') || `gap ${gap}, ${F.splits.length} grips, content edge ${F.edge ? EDGE_SIDES.map(s => F.edge[s]).join('/') : 'none'}`)
  }
  // 6, 7 pending: measured and listed
  const tr = F.transports.filter(t => !t.tlt || t.h !== 36 || t.range)
  put('6', 'pending', F.transports.length ? `${tr.length}/${F.transports.length} off ${JSON.stringify(tr.map(t => t.cls.split(' ')[0] + ' ' + t.h).slice(0, 3))}` : 'no player')
  put('7', 'pending', `${F.ranges.length} range inputs, ${F.videoControls} video[controls]`)
  // 8 suite bar
  if (!F.suite) put('8', 'na', 'no suite bar')
  else {
    const s = F.suite, bad = []
    if (s.h !== 36) bad.push(`bar h ${s.h}`)
    const offTabs = s.tabs.filter(t => t.h !== 28 || (t.icon && t.w !== t.h))
    if (offTabs.length) bad.push(`tabs ${JSON.stringify(offTabs.slice(0, 3).map(t => `${t.id} ${t.w}x${t.h}`))}`)
    if (s.lineColor !== s.fwLine) bad.push(`top line ${s.lineColor} != --fw-line ${s.fwLine}`)
    put('8', bad.length ? 'fail' : 'ok', bad.join('; ') || `36, ${s.tabs.length} tabs 28`)
  }
  // 9 Video right panel
  if (!/^video/.test(ctx.page)) put('9', 'na', 'not Video')
  else {
    const v = F.video, bad = []
    for (const t of v.tabs) if (t !== 36) bad.push(`tabs ${t}`)
    for (const k of ['mode', 'model', 'count']) if (v[k] != null && v[k] !== 28) bad.push(`${k} ${v[k]}`)
    if (!v.tabs.length && !narrow) bad.push('no tab row')
    put('9', bad.length ? 'fail' : 'ok', bad.join('; ') || JSON.stringify(v))
  }
  put('10', 'pending', `${F.titles} native title tooltips`)
  // 11 empty areas
  // w35-ui item 7: every visible button in a well names its step (no blank button).
  const eb = F.empties.filter(e => e.buttons !== 1 || e.texts.length || e.blank)
  put('11', !F.empties.length ? 'na' : eb.length ? 'fail' : 'ok', !F.empties.length ? 'no empty area' : eb.length ? JSON.stringify(eb.slice(0, 4).map(e => `${e.testid}: ${e.buttons} btn${e.blank ? ` (${e.blank} blank)` : ''}, text ${JSON.stringify(e.texts.slice(0, 2))}`)) : `${F.empties.length} wells`)
  // 12 disabled
  const db = F.disabled.filter(d => Math.abs(d.opacity - 0.4) > 0.02 || !d.tabbable || !/^.+ · .+$/.test(d.tip))
  put('12', !F.disabled.length ? 'na' : db.length ? 'fail' : 'ok', !F.disabled.length ? 'none disabled' : db.length ? `${db.length}/${F.disabled.length} ${JSON.stringify(db.slice(0, 4).map(d => `${d.testid || d.name} op ${d.opacity}${d.tabbable ? '' : ' no-tab'} "${d.tip.slice(0, 24)}"`))}` : `${F.disabled.length} disabled ok`)
  // 13 fw- class
  put('13', F.unclassed.length ? 'fail' : 'ok', F.unclassed.length ? `${F.unclassed.length} ${JSON.stringify(F.unclassed.slice(0, 6))}` : 'all fw-')
  // B column bottoms + footer controls (GEM-211)
  if (narrow || !F.bottoms || [F.bottoms.media, F.bottoms.work, F.bottoms.insp].filter(v => v != null).length < 2) put('B', 'na', 'fewer than two columns')
  else {
    const v = [F.bottoms.media, F.bottoms.work, F.bottoms.insp].filter(x => x != null), bad = []
    if (Math.max(...v) - Math.min(...v) > 1) bad.push(`bottoms ${JSON.stringify(F.bottoms)}`)
    const off = (F.footCtl || []).filter(c => ![28, 32, 36].includes(c.h)) // Controls block: 28, 32; the footer primary 36 (DESIGN.md §2 Controls)
    if (off.length) bad.push(`footer controls ${JSON.stringify(off.slice(0, 4))}`)
    put('B', bad.length ? 'fail' : 'ok', bad.join('; ') || `bottoms ${v.join('/')}`)
  }
  // H Hermes mark (GEM-207)
  const big = F.hmarks.filter(m => m.w > 20 || m.h > 20)
  put('H', !F.hmarks.length ? 'na' : big.length ? 'fail' : 'ok', !F.hmarks.length ? 'no mark' : big.length ? JSON.stringify(big.map(m => `${m.cls} ${m.w}x${m.h}`)) : `${F.hmarks.length} marks <= 20 (${F.hmarks.map(m => m.w).join(',')})`)
  // S stable over the samples
  if (F.samples) put('S', F.samples.length > 1 ? 'fail' : 'ok', F.samples.length > 1 ? `${F.samples.length} layouts alternate` : 'one layout over 1.5 s')
  return out
}

module.exports = { facts, judge, signature, LINES, PENDING, DOC_PAGES, EDGE_EXCEPTIONS }

// ---- self-test (run-gate runs every checks/*.cjs with the bundle as argument) ----
if (require.main === module) {
  const clean = () => ({
    pageW: 1456, pageH: 757,
    bars: [{ cls: 'fw-bar', testid: 'fw-bar', x: 256, y: 0, w: 900, h: 36, r: 1156, b: 36, framed: [], gaps: [0, 12, 16], undo: 1, redo: 2, doc: 0, n: 5, first: [] }],
    work: { x: 256, y: 36, w: 900, h: 700, r: 1156, b: 736 },
    edge: { content: { x: 256, y: 36, r: 1156, b: 736 }, left: 0, top: 0, right: 0, bottom: 0, against: { left: 255, top: 36, right: 1157, bottom: 736 } },
    heads: [{ cls: 'fmc-head', x: 0, y: 0, w: 255, h: 36 }, { cls: 'fw-dtabs', x: 1157, y: 0, w: 299, h: 36 }],
    col: { x: 0, y: 0, w: 255, h: 757, r: 255, b: 757, selects: 0, types: 0, funnels: 1, importInHead: false, footer: '7 results · 1 running', filterOn: false, filterLine: false },
    insp: { x: 1157, y: 0, w: 299, h: 757, r: 1456, b: 757 }, splits: [{ x: 251, r: 259 }, { x: 1153, r: 1161 }],
    transports: [], ranges: [], videoControls: 0,
    suite: { y: 757, h: 36, lineColor: 'rgb(1, 2, 3)', fwLine: 'rgb(1, 2, 3)', tabs: [{ id: 'image', icon: true, w: 28, h: 28 }] },
    video: { tabs: [36], mode: 28, model: 28, count: 28 }, titles: 0,
    empties: [{ testid: 'media-col-empty', buttons: 1, blank: 0, texts: [] }],
    disabled: [{ name: 'Undo', testid: 'fw-undo', opacity: 0.4, ratio: 2, tabbable: true, tip: 'Undo · Nothing to undo' /* w39-p2-detail2: sentence case after · */ }],
    unclassed: [], hmarks: [{ cls: 'fw-hmark', w: 14, h: 14 }], samples: ['a'], bottoms: { media: 757, work: 757, insp: 757 }, footCtl: [{ name: 'Generate', h: 32 }]
  })
  const ctx = { page: 'video', size: 1456, mode: 'dark' }
  const red = (F, line) => judge(F, ctx).filter(r => r.status === 'fail').map(r => r.line)
  const plants = [
    ['1', F => { F.bars[0].h = 44 }], ['1', F => { F.bars[0].framed = ['Import…'] }], ['2', F => { F.bars[0].undo = 3; F.bars[0].redo = 4 }], ['2', F => { F.bars[0].docGap = 600 }],
    ['3', F => { F.heads[1].h = 40 }], ['3', F => { F.heads[1].y = 48 }], ['4', F => { F.col.selects = 1 }], ['4', F => { F.col.footer = 'Import…4 of 5 results' }],
    ['4', F => { F.col.footer = ''; F.empties = [{ testid: 'fmu-empty', buttons: 1, blank: 0, texts: [] }] }],
    ['5', F => { F.work.x = 292 }], ['5', F => { F.edge.left = 17; F.edge.top = 12 }], ['5', F => { F.edge.right = 16 + 1; F.edge.bottom = 12 }], ['5', F => { F.edge.lines = ['left mpro-hd[trk-head] at 256 vs 255'] }], ['5', F => { F.footLines = ['fw-sec[aud-sec-analysis] bottom 8 px above aud-insp-foot'] }], ['8', F => { F.suite.h = 34 }], ['8', F => { F.suite.tabs[0].w = 26 }], ['9', F => { F.video.tabs = [40] }],
    ['11', F => { F.empties[0].texts = ['Nothing matches this filter.'] }], ['11', F => { F.empties[0].blank = 1 }], ['12', F => { F.disabled[0].opacity = 1 }], ['12', F => { F.disabled[0].tip = 'Undo (Ctrl+Z)' }],
    ['13', F => { F.unclassed = ['media-layer-filter'] }], ['H', F => { F.hmarks[0].w = 160; F.hmarks[0].h = 160 }], ['S', F => { F.samples = ['a', 'b'] }], ['B', F => { F.bottoms.insp = 742 }], ['B', F => { F.footCtl[0].h = 42 }]
  ]
  let bad = 0
  const base = red(clean())
  if (base.length) { bad++; console.log(`FAIL clean state judged red on ${base}`) } else console.log('ok: a clean state is green on every line')
  for (const [line, plant] of plants) {
    const F = clean(); plant(F)
    const r = red(F)
    const ok = r.length === 1 && r[0] === line
    if (!ok) bad++
    console.log(`${ok ? 'ok' : 'FAIL'}: planted ${plant.toString().replace(/\s+/g, ' ').slice(6, 70)} -> red ${JSON.stringify(r)} (want ${line})`)
  }
  // r128ui: the Audio page's bands at base (the artist's green marks) are red on line 5 at 1600 and 496, while the box
  // gap stays 0 (the container touches the column; only its content sits in); flush content is green at 496 too.
  for (const [size, E] of [[1600, [16, 12, 16, 12]], [496, [12, 10, 12, 10]]]) {
    const F = clean(); Object.assign(F.edge, { left: E[0], top: E[1], right: E[2], bottom: E[3] })
    const r = judge(F, { page: 'audio', size, mode: 'dark' }).filter(x => x.status === 'fail').map(x => x.line)
    if (r.join() !== '5') { bad++; console.log(`FAIL Audio bands ${E} at ${size} judged red on ${JSON.stringify(r)} (want 5)`) } else console.log(`ok: Audio bands ${E.join('/')} at ${size} are red on line 5 (box gap ${F.work.x - F.col.r})`)
  }
  { const F = clean(); const r = judge(F, { page: 'audio', size: 496, mode: 'dark' }).filter(x => x.status === 'fail').map(x => x.line); if (r.length) { bad++; console.log(`FAIL flush Audio at 496 red on ${r}`) } else console.log('ok: flush Audio content at 496 is green on line 5') }
  // the named exceptions are ceilings: Video at its measured 16/12/16/10 is green, one px more is red
  { const F = clean(); Object.assign(F.edge, { left: 16, top: 12, right: 16, bottom: 10 }); const ok1 = !red(F).length; F.edge.top = 13; const ok2 = red(F).join() === '5'; if (!ok1 || !ok2) { bad++; console.log(`FAIL Video exception ceiling (at ${ok1}, over ${ok2})`) } else console.log('ok: Video at its named 16/12/16/10 is green, 13 on top is red') }
  // MED-041: the truly empty state (empty footer, the column's empty well shown) is green on line 4.
  { const F = clean(); F.col.footer = ''; const r = red(F); if (r.length) { bad++; console.log(`FAIL truly empty column (footer "", media-col-empty well) judged red on ${r}`) } else console.log('ok: the truly empty column (no count, the empty well) is green on line 4') }
  const pend = judge(clean(), ctx).filter(r => r.status === 'pending').map(r => r.line)
  if (pend.join() !== '6,7,10') { bad++; console.log(`FAIL pending lines ${pend}`) } else console.log('ok: lines 6, 7, 10 are reported pending (counted), never green')
  console.log(`design-gate self-test: ${plants.length + 7} checks, ${bad ? bad + ' FAILED' : 'all passed'}`)
  process.exit(bad ? 1 : 0)
}
