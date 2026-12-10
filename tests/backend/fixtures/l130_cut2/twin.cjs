'use strict'
// Lane l130-cut2 (Cut part 2): the JS twin of the clip transform, run on cases the Python test writes.
// usage: node twin.cjs <in.json> <out.json>
// in: {cases: [{state, ops}], samples: [{frame, duration, rate, ks: [k]}], looks: [{clip: {start, duration, rate, frame}, at: [record frames], fit}]}
// out: {cases: [{state} | {error: {code, message, op_index}}], samples: [[transformAt per k]], looks: [[frameLook per frame]], checks: [why]}
const fs = require('fs'), path = require('path'), os = require('os')
const ROOT = path.resolve(__dirname, '..', '..', '..', '..')
const NM = require(path.join(ROOT, 'tools', 'node-packages.cjs')).nodeModules(['esbuild', 'react'])
const esbuild = require(path.join(NM, 'esbuild'))
const [input, output] = process.argv.slice(2)
const work = fs.mkdtempSync(path.join(process.env.TMPDIR || os.tmpdir(), 'cut2-twin-'))
try {
  const entry = path.join(work, 'entry.js')
  fs.writeFileSync(entry, ['ops/timeline-ops.js', 'ops/timeline-frame.js', 'preview/timeline-frame-view.js']
    .map((f, i) => `export * as m${i} from ${JSON.stringify(path.join(ROOT, 'desktop/film-suite/src/timeline', f).replace(/\\/g, '/'))}`).join('\n'))
  const out = path.join(work, 'bundle.cjs')
  esbuild.buildSync({ entryPoints: [entry], outfile: out, bundle: true, platform: 'node', format: 'cjs', logLevel: 'error', nodePaths: [NM] })
  const { m0: T, m1: F, m2: V } = require(out)
  const data = JSON.parse(fs.readFileSync(input, 'utf8'))
  const result = { cases: [], samples: [], looks: [], checks: [] }
  for (const c of data.cases) {
    try { result.cases.push({ state: T.applyOps(c.state, c.ops).state }) } catch (e) {
      result.cases.push({ error: { code: e.code || 'thrown', message: e.message, op_index: e.opIndex === undefined ? null : e.opIndex } })
    }
  }
  for (const s of data.samples) result.samples.push(s.ks.map(k => F.transformAt(s.frame, k, s.duration, s.rate)))
  for (const l of data.looks) result.looks.push(l.at.map(r => V.frameLook(l.clip, r, l.fit)))
  for (const c of data.checks || []) result.checks.push(F.checkFrame(c.frame, c.path, c.duration))
  fs.writeFileSync(output, JSON.stringify(result))
} finally { fs.rmSync(work, { recursive: true, force: true }) }
