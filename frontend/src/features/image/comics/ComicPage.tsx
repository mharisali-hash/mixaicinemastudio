import { useEffect, useId, useRef, useState } from 'react'
import { Link, useParams } from 'react-router'
import { ArrowLeft, BookOpen, Download, FileText, Images, MessageCircle } from 'lucide-react'
import { ErrorState } from '@/components/studio/states'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Skeleton } from '@/components/ui/skeleton'
import { StageTimeline } from '@/features/quick/StageTimeline'
import { comicKey, useComic, useComicEdits, useContinueComic } from '@/hooks/useComics'
import { useJobAction } from '@/hooks/useJobs'
import { comicsApi, pageName, type Comic, type ComicLine, type ComicPage as Page } from '@/lib/comics'
import type { QuickStage } from '@/lib/types'
import { cn } from '@/lib/utils'
import { announce } from '@/stores/ui'
import { useQueryClient } from '@tanstack/react-query'
import { PageView } from './PageView'
import { PanelEditor } from './PanelEditor'

export function ComicPage() {
  const { id = '' } = useParams()
  const q = useComic(id)
  if (q.isPending)
    return (
      <div className="flex flex-col gap-2 p-6">
        <Skeleton className="h-10" />
        <Skeleton className="h-96" />
      </div>
    )
  if (q.isError) return <ErrorState error={q.error} onRetry={() => q.refetch()} className="m-6" />
  return <Workspace key={q.data.id} comic={q.data} />
}

function Workspace({ comic }: { comic: Comic }) {
  const [pageId, setPageId] = useState<string | null>(null)
  const [panelId, setPanelId] = useState<string | null>(null)
  // words changed but not saved yet, for the chosen panel only
  const [draft, setDraft] = useState<{ panel: string; from: ComicLine[]; lines: ComicLine[] } | null>(null)
  const edit = useComicEdits(comic.id)
  const page = comic.pages.find((p) => p.id === pageId) ?? comic.pages[0]
  const panel = page?.panels.find((q) => q.id === panelId) ?? null
  const editable = comic.status === 'done' || (comic.status !== 'running' && comic.pages.length > 0 && comic.pages.every((p) => p.drawn))
  // a save or a redraw brings new lines, and the draft made from the old ones ends there
  const lines = panel ? (draft && draft.panel === panel.id && draft.from === panel.lines ? draft.lines : panel.lines) : []
  const setLines = (next: ComicLine[]) => panel && setDraft({ panel: panel.id, from: panel.lines, lines: next })

  const was = useRef(comic.status)
  useEffect(() => {
    if (was.current === 'running' && comic.status === 'done') announce('Your comic is finished.')
    was.current = comic.status
  }, [comic.status])

  const pickPage = (p: Page) => {
    setPageId(p.id)
    setPanelId(null)
  }
  return (
    <main data-f6-region tabIndex={-1} aria-labelledby="comic-title" className="flex h-full min-h-0 flex-col focus-visible:outline-none">
      <header className="flex flex-wrap items-center gap-2 border-b border-studio-border bg-studio-panel px-3 py-2">
        <Button asChild size="sm" variant="ghost">
          <Link to="/image/comics">
            <ArrowLeft aria-hidden />
            All comics
          </Link>
        </Button>
        <h1 id="comic-title" dir="auto" lang={comic.language} className="mr-auto min-w-0 truncate font-display text-[18px] font-semibold">
          {comic.title || 'New comic'}
        </h1>
        <Downloads comic={comic} />
      </header>
      <div className="min-h-0 flex-1 overflow-y-auto">
        <div className="mx-auto flex w-full max-w-6xl flex-col gap-4 px-4 py-5 md:px-8">
          <Progress comic={comic} />
          {editable && comic.quiet && <AddSpeech edit={edit} />}
          {page && (
            <div className="grid grid-cols-[minmax(0,1fr)] gap-5 lg:grid-cols-[minmax(0,1fr)_320px]">
              <div className="flex min-w-0 flex-col gap-3">
                <Strip comic={comic} current={page.id} onPick={pickPage} />
                <PageView
                  comic={comic}
                  page={page}
                  panelId={panel?.id ?? null}
                  lines={lines}
                  editable={editable}
                  onPick={setPanelId}
                  onMove={(id, to) => setLines(lines.map((l) => (l.id === id ? { ...l, ...to } : l)))}
                />
              </div>
              {editable && (
                <aside aria-label="Change this page" className="flex flex-col gap-4 rounded-[8px] border border-studio-border bg-studio-panel p-4 lg:self-start">
                  {panel ? (
                    <PanelEditor key={`${panel.id}-${panel.picture?.id}`} comic={comic} page={page} panel={panel} lines={lines} onLines={setLines} edit={edit} />
                  ) : (
                    <p className="text-body text-studio-muted">{page.kind === 'cover' ? 'Choose the picture to change it.' : 'Choose a panel on the page to change its words or its picture.'}</p>
                  )}
                  {page.kind === 'cover' ? <CoverDetails key={`${comic.title}|${comic.settings.author}`} comic={comic} edit={edit} /> : <Layouts page={page} edit={edit} />}
                </aside>
              )}
            </div>
          )}
        </div>
      </div>
    </main>
  )
}

function Downloads({ comic }: { comic: Comic }) {
  const { files } = comic
  if (!files.read) return null
  const link = (which: 'read' | 'booklet' | 'zip', label: string, icon: React.ReactNode, variant: 'primary' | 'secondary' = 'secondary') => (
    <Button asChild size="sm" variant={variant}>
      <a href={comicsApi.fileUrl(comic.id, which)} download>
        {icon}
        {label}
      </a>
    </Button>
  )
  return (
    <div role="group" aria-label="Download" className="flex flex-wrap items-center gap-1.5">
      {link('read', 'PDF to read', <FileText aria-hidden />, 'primary')}
      {files.booklet && link('booklet', 'Booklet to print', <BookOpen aria-hidden />)}
      {link('zip', 'All pages', <Images aria-hidden />)}
    </div>
  )
}

function Progress({ comic }: { comic: Comic }) {
  const qc = useQueryClient()
  const cancel = useJobAction('cancel')
  const go = useContinueComic(comic.id)
  const failed = comic.stages.find((s) => s.status === 'failed')
  const gaps = comic.pages.some((p) => p.panels.some((q) => q.error))
  if (comic.status === 'done' && !gaps)
    return comic.files.booklet ? (
      <p className="text-small text-studio-muted">
        <Download aria-hidden className="mr-1 inline size-3.5" />
        To print the booklet: both sides of the paper, flip on the short edge, then fold and staple in the middle.
      </p>
    ) : null
  const running = comic.status === 'running'
  return (
    <section aria-label="How far it is" className="flex flex-col gap-3">
      {!(comic.status === 'done') && <StageTimeline stages={comic.stages as unknown as QuickStage[]} />}
      <div className="flex flex-wrap items-center gap-2">
        <p role="status" className="mr-auto text-small text-studio-muted">
          {running
            ? comic.job?.message || 'Working on it'
            : failed
              ? failed.detail || 'It stopped before the end.'
              : gaps
                ? 'Some pictures couldn’t be drawn. Try them again together, or choose one on its page.'
                : 'Paused. What is finished is kept.'}
        </p>
        {running && comic.job && (
          <Button type="button" size="sm" loading={cancel.isPending} onClick={() => cancel.mutate(comic.job!.id, { onSettled: () => qc.invalidateQueries({ queryKey: comicKey(comic.id) }) })}>
            Cancel
          </Button>
        )}
        {!running && (
          <Button type="button" size="sm" variant="primary" loading={go.isPending} onClick={() => go.mutate(undefined, { onSuccess: () => announce('Carrying on with your comic.') })}>
            {failed || gaps ? 'Try again' : 'Carry on'}
          </Button>
        )}
      </div>
      {(go.isError || cancel.isError) && (
        <p role="alert" className="text-small text-studio-danger">
          {(go.error ?? cancel.error)?.message}
        </p>
      )}
    </section>
  )
}

function AddSpeech({ edit }: { edit: ReturnType<typeof useComicEdits> }) {
  return (
    <section aria-label="Speech bubbles" className="flex flex-wrap items-center gap-x-3 gap-y-2 rounded-[8px] border border-studio-border bg-studio-panel px-4 py-3">
      <p className="mr-auto min-w-0 text-body">Some pages have little speech. Bubbles can be added without drawing the pictures again.</p>
      <Button type="button" size="sm" variant="primary" loading={edit.speech.isPending} onClick={() => edit.speech.mutate(undefined, { onSuccess: () => announce('Writing the speech.') })}>
        <MessageCircle aria-hidden />
        Add speech bubbles
      </Button>
      {edit.speech.isError && (
        <p role="alert" className="basis-full text-small text-studio-danger">
          {edit.speech.error.message}
        </p>
      )}
    </section>
  )
}

function Strip({ comic, current, onPick }: { comic: Comic; current: string; onPick: (p: Page) => void }) {
  if (comic.pages.length < 2) return null
  return (
    <nav aria-label="Pages">
      <ol dir={comic.rtl ? 'rtl' : 'ltr'} className="flex gap-2 overflow-x-auto p-1">
        {comic.pages.map((p) => {
          const on = p.id === current
          return (
            <li key={p.id} className="shrink-0">
              <button
                type="button"
                aria-current={on ? 'page' : undefined}
                onClick={() => onPick(p)}
                className={cn('flex w-14 flex-col items-center gap-1 rounded-[4px] text-[12px] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-studio-accent', on ? 'text-studio-text' : 'text-studio-muted hover:text-studio-text')}
              >
                <span className={cn('block w-full overflow-hidden rounded-[3px] border-2 bg-studio-raised', on ? 'border-studio-accent' : 'border-studio-border')} style={{ aspectRatio: comic.aspect }}>
                  {p.image_url && <img src={p.image_url} alt="" loading="lazy" className="size-full object-cover" />}
                </span>
                {p.kind === 'cover' ? 'Cover' : p.n}
                {p.kind !== 'cover' && <span className="sr-only">{pageName(p)}</span>}
              </button>
            </li>
          )
        })}
      </ol>
    </nav>
  )
}

function Layouts({ page, edit }: { page: Page; edit: ReturnType<typeof useComicEdits> }) {
  if (page.layouts.length < 2) return null
  return (
    <section aria-label="Page layout" className="flex flex-col gap-2 border-t border-studio-border pt-3">
      <h2 className="text-body font-medium">Page layout</h2>
      <div className="flex flex-wrap gap-1.5">
        {page.layouts.map((key, i) => (
          <Button
            key={key}
            type="button"
            size="sm"
            variant={key === page.layout ? 'primary' : 'secondary'}
            aria-pressed={key === page.layout}
            disabled={edit.layout.isPending}
            loading={edit.layout.isPending && edit.layout.variables?.layout === key}
            onClick={() => key !== page.layout && edit.layout.mutate({ page: page.id, layout: key }, { onSuccess: () => announce('New layout.') })}
          >
            Layout {i + 1}
          </Button>
        ))}
      </div>
      {edit.layout.isError && (
        <p role="alert" className="text-small text-studio-danger">
          {edit.layout.error.message}
        </p>
      )}
    </section>
  )
}

function CoverDetails({ comic, edit }: { comic: Comic; edit: ReturnType<typeof useComicEdits> }) {
  const uid = useId()
  const [title, setTitle] = useState(comic.title)
  const [author, setAuthor] = useState(comic.settings.author)
  const same = title.trim() === comic.title && author.trim() === comic.settings.author
  return (
    <form
      className="flex flex-col gap-2 border-t border-studio-border pt-3"
      onSubmit={(e) => {
        e.preventDefault()
        if (title.trim() && !same) edit.details.mutate({ title: title.trim(), author: author.trim() }, { onSuccess: () => announce('The cover is up to date.') })
      }}
    >
      <Label htmlFor={`${uid}-t`}>Title</Label>
      <Input id={`${uid}-t`} dir="auto" lang={comic.language} maxLength={120} value={title} onChange={(e) => setTitle(e.target.value)} />
      <Label htmlFor={`${uid}-a`}>Author name</Label>
      <Input id={`${uid}-a`} dir="auto" maxLength={80} value={author} onChange={(e) => setAuthor(e.target.value)} />
      <Button type="submit" size="sm" className="self-start" disabled={same || !title.trim()} loading={edit.details.isPending}>
        Save the cover
      </Button>
      {edit.details.isError && (
        <p role="alert" className="text-small text-studio-danger">
          {edit.details.error.message}
        </p>
      )}
    </form>
  )
}
