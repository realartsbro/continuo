// A picture clip's framing in the program monitor (lane w46-d, issue #4): the same numbers the export draws
// (timeline_export/frame_chain.py). The media element fills the frame box; object-fit is the clip's fit or the cut's
// (fit = contain, fill = cover, stretch = fill) and a CSS transform zooms about the frame's centre and shifts by x/y
// permille of the frame, on the record frame shown (a move at frameProgress, like the export's per-frame move; a split
// clip's move.part shows its own frames of the original move, lane w47-p3).
import { frameProgress, transformAt } from "../ops/timeline-frame.js";

const OBJECT_FIT = { fit: 'contain', fill: 'cover', stretch: 'fill' }

/** {fit, zoom, x, y} (permille, fractional while moving) of `clip` on record frame `frame` of a cut whose fit is `cutFit`. */
export function frameLook(clip, frame, cutFit) {
  const f = clip && clip.frame
  if (!f) return { fit: cutFit, zoom: 1000, x: 0, y: 0 }
  const m = f.move, p = m ? frameProgress(f, frame - clip.start, clip.duration) : 0
  const at = key => (m ? f[key] + (m[key] - f[key]) * p : f[key])
  if (!f.keys && !f.rotate && !f.crop && f.opacity === undefined && !f.shake) return { fit: f.fit || cutFit, zoom: at('zoom'), x: at('x'), y: at('y') }
  // Lane l130-cut2 (Cut part 2): a frame with keys or part-2 values reads every value from transformAt, the numbers the
  // export draws (rotate, opacity, crop_*, shake_* ride along for handles drawn on top; applyLook shows zoom and x/y).
  return { ...transformAt(f, frame - clip.start, clip.duration, clip.rate || 24), fit: f.fit || cutFit }
}

/** Put the look on a shown media element (and name it in data-* for checks). */
export function applyLook(el, look) {
  el.style.objectFit = OBJECT_FIT[look.fit] || 'contain'
  const still = look.zoom === 1000 && look.x === 0 && look.y === 0
  el.style.transform = still ? '' : `translate(${look.x / 10}%, ${look.y / 10}%) scale(${look.zoom / 1000})`
  el.dataset.fit = look.fit
  el.dataset.zoom = String(Math.round(look.zoom * 1000) / 1000)
  el.dataset.fx = String(Math.round(look.x * 1000) / 1000)
  el.dataset.fy = String(Math.round(look.y * 1000) / 1000)
}
