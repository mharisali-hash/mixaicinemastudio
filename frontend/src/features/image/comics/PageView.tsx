import { useRef } from 'react'
import { balloonBox, hasSpeaker, moved, pageName, pageScript, type Box, type Comic, type ComicLine, type ComicPage } from '@/lib/comics'
import { cn } from '@/lib/utils'

const at = ([x, y, w, h]: Box) => ({ left: `${x * 100}%`, top: `${y * 100}%`, width: `${w * 100}%`, height: `${h * 100}%` })

/** The page at full size. Each panel is a button; the chosen panel's balloons can be dragged. */
export function PageView({ comic, page, panelId, lines, editable, onPick, onMove }: {
  comic: Comic
  page: ComicPage
  panelId: string | null
  // the chosen panel's lines as they stand in the editor
  lines: ComicLine[]
  editable: boolean
  onPick: (panelId: string) => void
  onMove: (lineId: string, to: { x: number; y: number }) => void
}) {
  return (
    <figure className="mx-auto w-full" style={{ maxWidth: `min(100%, calc(78vh * ${comic.aspect}))` }}>
      <div className="relative w-full overflow-hidden rounded-[4px] bg-studio-raised shadow-card" style={{ aspectRatio: comic.aspect }}>
        {page.image_url ? (
          <img src={page.image_url} alt={pageScript(comic, page)} className="size-full select-none" draggable={false} />
        ) : (
          <p className="flex size-full items-center justify-center p-6 text-center text-body text-studio-muted">{comic.status === 'running' ? 'This page is still being drawn.' : 'This page isn’t drawn yet.'}</p>
        )}
        {editable &&
          page.panels.map((q, i) => {
            const on = q.id === panelId
            return (
              <div key={q.id} className="absolute" style={at(q.box)}>
                <button
                  type="button"
                  aria-pressed={on}
                  aria-label={`${page.kind === 'cover' ? 'Cover picture' : `Panel ${i + 1}`}${q.error ? ', not drawn' : ''}`}
                  onClick={() => onPick(q.id)}
                  className={cn(
                    'absolute inset-0 cursor-pointer rounded-[2px] outline-offset-2 hover:outline-2 hover:outline-studio-accent focus-visible:outline-3 focus-visible:outline-studio-accent',
                    on && 'outline-3 outline-studio-accent',
                  )}
                />
                {on && lines.map((ln) => <Balloon key={ln.id} line={ln} onMove={(to) => onMove(ln.id, to)} />)}
              </div>
            )
          })}
      </div>
      <figcaption className="mt-2 text-center text-small text-studio-muted">
        {pageName(page)} of {comic.pages.length === 1 ? 'one' : comic.pages.length}
      </figcaption>
    </figure>
  )
}

function Balloon({ line, onMove }: { line: ComicLine; onMove: (to: { x: number; y: number }) => void }) {
  const start = useRef<{ px: number; py: number; line: ComicLine } | null>(null)
  const box = balloonBox(line)
  if (!box) return null
  const down = (e: React.PointerEvent<HTMLButtonElement>) => {
    e.currentTarget.setPointerCapture(e.pointerId)
    start.current = { px: e.clientX, py: e.clientY, line }
  }
  const move = (e: React.PointerEvent<HTMLButtonElement>) => {
    const s = start.current
    const frame = e.currentTarget.parentElement?.getBoundingClientRect()
    if (!s || !frame) return
    const dx = (e.clientX - s.px) / frame.width
    const dy = (e.clientY - s.py) / frame.height
    // a click with a shaky hand is not a move
    if (line.x === null && Math.hypot(e.clientX - s.px, e.clientY - s.py) < 4) return
    onMove(moved(s.line, dx, dy))
  }
  const key = (e: React.KeyboardEvent) => {
    const step = e.shiftKey ? 0.06 : 0.02
    const d = { ArrowLeft: [-step, 0], ArrowRight: [step, 0], ArrowUp: [0, -step], ArrowDown: [0, step] }[e.key]
    if (!d) return
    e.preventDefault()
    onMove(moved(line, d[0], d[1]))
  }
  const what = line.kind === 'sfx' ? 'sound' : hasSpeaker(line.kind) ? 'balloon' : 'caption'
  return (
    <button
      type="button"
      aria-label={`Move the ${what} “${line.text}” with the arrow keys`}
      onPointerDown={down}
      onPointerMove={move}
      onPointerUp={() => (start.current = null)}
      onPointerCancel={() => (start.current = null)}
      onKeyDown={key}
      style={at(box)}
      className="absolute cursor-move touch-none rounded-[6px] border-2 border-dashed border-studio-accent-pressed bg-studio-accent/10 focus-visible:outline-3 focus-visible:outline-studio-accent"
    />
  )
}
