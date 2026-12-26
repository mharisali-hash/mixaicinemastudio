import { useId, useState } from 'react'
import { ArrowDown, ArrowUp, Plus, RotateCcw, Trash2, Undo2 } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Label } from '@/components/ui/label'
import { Textarea } from '@/components/ui/textarea'
import type { useComicEdits } from '@/hooks/useComics'
import { edits, hasSpeaker, LINE_KINDS, LINE_MAX, MAX_LINES, sameLines, type Comic, type ComicLine, type ComicPage, type ComicPanel, type LineKind } from '@/lib/comics'
import { announce } from '@/stores/ui'

const SELECT = 'h-8 min-w-0 flex-1 rounded-[6px] border border-studio-border-strong bg-studio-raised px-2 text-small focus-visible:outline-2 focus-visible:outline-studio-accent'

let made = 0

export function PanelEditor({ comic, page, panel, lines, onLines, edit }: {
  comic: Comic
  page: ComicPage
  panel: ComicPanel
  lines: ComicLine[]
  onLines: (lines: ComicLine[]) => void
  edit: ReturnType<typeof useComicEdits>
}) {
  const n = page.panels.indexOf(panel) + 1
  return (
    <div className="flex flex-col gap-4">
      <h2 className="font-display text-title font-semibold">{page.kind === 'cover' ? 'Cover picture' : `Panel ${n}`}</h2>
      {panel.error && (
        <p role="alert" className="rounded-[6px] border border-studio-danger p-2 text-small">
          This picture couldn’t be drawn. Draw it again, or describe it differently.
        </p>
      )}
      {page.kind !== 'cover' && <Words comic={comic} panel={panel} lines={lines} onLines={onLines} edit={edit} />}
      <Picture panel={panel} unsaved={!sameLines(lines, panel.lines)} edit={edit} />
    </div>
  )
}

function Words({ comic, panel, lines, onLines, edit }: { comic: Comic; panel: ComicPanel; lines: ComicLine[]; onLines: (l: ComicLine[]) => void; edit: ReturnType<typeof useComicEdits> }) {
  const uid = useId()
  const patch = (id: string, v: Partial<ComicLine>) => onLines(lines.map((l) => (l.id === id ? { ...l, ...v } : l)))
  const swap = (i: number, j: number) => {
    const next = [...lines]
    ;[next[i], next[j]] = [next[j], next[i]]
    onLines(next)
  }
  const changed = !sameLines(lines, panel.lines)
  const blank = lines.some((l) => !l.text.trim())
  const save = () => {
    if (blank) return
    edit.lines.mutate({ panel: panel.id, lines: edits(lines) }, { onSuccess: () => announce('The page is up to date.') })
  }
  return (
    <section aria-labelledby={`${uid}-h`} className="flex flex-col gap-2">
      <div className="flex min-h-7 items-center gap-1.5">
        <h3 id={`${uid}-h`} className="mr-auto text-body font-medium">
          Words
        </h3>
        {changed && (
          <>
            <Button type="button" size="sm" variant="ghost" onClick={() => onLines(panel.lines)}>
              Undo
            </Button>
            <Button type="button" size="sm" variant="primary" loading={edit.lines.isPending} aria-disabled={blank || undefined} onClick={save}>
              Save words
            </Button>
          </>
        )}
      </div>
      {lines.length === 0 && <p className="text-small text-studio-muted">No words in this panel.</p>}
      <ol className="flex flex-col gap-2">
        {lines.map((ln, i) => (
          <li key={ln.id} className="flex flex-col gap-1.5 rounded-[6px] border border-studio-border bg-studio-raised p-2">
            <div className="flex items-center gap-1.5">
              <select aria-label={`Line ${i + 1}, kind`} className={SELECT} value={ln.kind} onChange={(e) => patch(ln.id, { kind: e.target.value as LineKind })}>
                {LINE_KINDS.map((k) => (
                  <option key={k.value} value={k.value}>
                    {k.label}
                  </option>
                ))}
              </select>
              {hasSpeaker(ln.kind) && (
                <select aria-label={`Line ${i + 1}, who says it`} className={SELECT} value={ln.who ?? ''} onChange={(e) => patch(ln.id, { who: e.target.value || null })}>
                  <option value="">Somebody else</option>
                  {comic.cast.map((m) => (
                    <option key={m.id} value={m.id}>
                      {m.name}
                    </option>
                  ))}
                </select>
              )}
            </div>
            <Textarea aria-label={`Line ${i + 1}, words`} dir="auto" lang={comic.language} rows={2} className="min-h-0" maxLength={LINE_MAX} value={ln.text} onChange={(e) => patch(ln.id, { text: e.target.value })} aria-invalid={!ln.text.trim() || undefined} />
            <div className="flex items-center gap-1">
              <Button type="button" size="icon-sm" variant="ghost" aria-label={`Move line ${i + 1} earlier`} disabled={i === 0} onClick={() => swap(i, i - 1)}>
                <ArrowUp aria-hidden />
              </Button>
              <Button type="button" size="icon-sm" variant="ghost" aria-label={`Move line ${i + 1} later`} disabled={i === lines.length - 1} onClick={() => swap(i, i + 1)}>
                <ArrowDown aria-hidden />
              </Button>
              {ln.x !== null && (
                <Button type="button" size="sm" variant="ghost" onClick={() => patch(ln.id, { x: null, y: null })}>
                  <Undo2 aria-hidden />
                  Place it for me
                </Button>
              )}
              <Button type="button" size="icon-sm" variant="ghost" className="ml-auto" aria-label={`Remove line ${i + 1}`} onClick={() => onLines(lines.filter((l) => l.id !== ln.id))}>
                <Trash2 aria-hidden />
              </Button>
            </div>
          </li>
        ))}
      </ol>
      <div className="flex flex-wrap items-center gap-2">
        <Button type="button" size="sm" variant="ghost" disabled={lines.length >= MAX_LINES} onClick={() => onLines([...lines, { id: `new-${++made}`, kind: 'speech', who: null, name: '', text: '', x: null, y: null }])}>
          <Plus aria-hidden />
          Add a line
        </Button>
      </div>
      <p className="text-small text-studio-muted">{blank ? 'Write something in the empty line, or remove it.' : 'Drag a balloon on the page to move it, or use the arrow keys.'}</p>
      {edit.lines.isError && (
        <p role="alert" className="text-small text-studio-danger">
          {edit.lines.error.message}
        </p>
      )}
    </section>
  )
}

function Picture({ panel, unsaved, edit }: { panel: ComicPanel; unsaved: boolean; edit: ReturnType<typeof useComicEdits> }) {
  const uid = useId()
  const [scene, setScene] = useState(panel.scene)
  const [change, setChange] = useState('')
  const go = (body: { scene?: string; change?: string }) => edit.redraw.mutate({ panel: panel.id, ...body }, { onSuccess: () => announce('Drawing the panel.') })
  const drawn = panel.picture?.status === 'ready' || panel.picture?.status === 'approved'
  return (
    <section aria-labelledby={`${uid}-h`} className="flex flex-col gap-3 border-t border-studio-border pt-3">
      <h3 id={`${uid}-h`} className="text-body font-medium">
        Picture
      </h3>
      {unsaved && <p className="text-small text-studio-muted">Save or undo your words first.</p>}
      {drawn && (
        <div className="flex flex-col gap-1">
          <Label htmlFor={`${uid}-c`}>Change something in it</Label>
          <Textarea id={`${uid}-c`} rows={2} maxLength={600} value={change} onChange={(e) => setChange(e.target.value)} placeholder="Make it night, with rain" />
          <Button type="button" size="sm" className="self-start" disabled={unsaved || !change.trim()} loading={edit.redraw.isPending && !!edit.redraw.variables?.change} onClick={() => go({ change: change.trim() })}>
            Change it
          </Button>
        </div>
      )}
      <div className="flex flex-col gap-1">
        <Label htmlFor={`${uid}-s`}>What it shows</Label>
        <Textarea id={`${uid}-s`} dir="auto" rows={4} maxLength={600} value={scene} onChange={(e) => setScene(e.target.value)} />
        <Button type="button" size="sm" className="self-start" disabled={unsaved || !scene.trim()} loading={edit.redraw.isPending && !edit.redraw.variables?.change} onClick={() => go(scene.trim() === panel.scene ? {} : { scene: scene.trim() })}>
          <RotateCcw aria-hidden />
          Draw again
        </Button>
      </div>
      {edit.redraw.isError && (
        <p role="alert" className="text-small text-studio-danger">
          {edit.redraw.error.message}
        </p>
      )}
    </section>
  )
}
