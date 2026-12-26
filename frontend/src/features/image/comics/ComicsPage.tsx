import { Link } from 'react-router'
import { BookOpen } from 'lucide-react'
import { CardDelete } from '@/components/generate/CardDelete'
import { EmptyState, ErrorState } from '@/components/studio/states'
import { Skeleton } from '@/components/ui/skeleton'
import { useComics, useDeleteComic } from '@/hooks/useComics'
import type { ComicStatus } from '@/lib/comics'
import { NewComicForm } from './NewComicForm'

const STATUS: Record<ComicStatus, string> = { running: 'Being made', failed: 'Stopped', done: 'Finished', idle: 'Paused' }

export function ComicsPage() {
  const list = useComics()
  const remove = useDeleteComic()
  return (
    <main data-f6-region tabIndex={-1} aria-labelledby="comics-h" className="relative h-full overflow-y-auto focus-visible:outline-none">
      <div className="mx-auto grid w-full max-w-6xl grid-cols-[minmax(0,1fr)] gap-6 px-4 py-6 md:px-8 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
        <div className="flex flex-col gap-2">
          <h1 id="comics-h" className="font-display text-[22px] font-semibold">
            Comics
          </h1>
          <p className="text-body text-studio-muted">One idea becomes a whole comic book: pages to share, and a PDF to read or to print as a booklet.</p>
          <NewComicForm />
        </div>
        <section aria-labelledby="comics-mine" className="flex flex-col gap-2">
          <h2 id="comics-mine" className="font-display text-title font-semibold">
            Your comics
          </h2>
          {list.isPending && <Skeleton className="h-24" />}
          {list.isError && <ErrorState error={list.error} onRetry={() => list.refetch()} />}
          {list.data?.length === 0 && (
            <EmptyState icon={<BookOpen />} title="No comics yet">
              Your first one appears here as soon as it starts.
            </EmptyState>
          )}
          <ul className="flex flex-col gap-2">
            {list.data?.map((c) => (
              <li key={c.id} className="flex items-center gap-1">
                <Link
                  to={`/image/comics/${c.id}`}
                  className="flex min-w-0 flex-1 items-center gap-3 rounded-[6px] border border-studio-border bg-studio-raised p-2 hover:border-studio-border-hover focus-visible:outline-2 focus-visible:outline-studio-accent"
                >
                  <span className="flex aspect-[148/210] w-12 shrink-0 overflow-hidden rounded-[3px] bg-studio-panel">{c.cover_url && <img src={c.cover_url} alt="" loading="lazy" className="size-full object-cover" />}</span>
                  <span className="min-w-0 flex-1">
                    <span dir="auto" lang={c.language} className="block truncate text-body font-medium">
                      {c.title || 'Untitled'}
                    </span>
                    <span className="block text-small text-studio-muted">
                      {STATUS[c.status]} · {c.pages} {c.pages === 1 ? 'page' : 'pages'}
                    </span>
                  </span>
                </Link>
                {c.status !== 'running' && (
                  <CardDelete name={c.title || 'Untitled'} description="The comic is deleted. Its finished pages stay in your Library, in the Comics folder." onDelete={() => remove.mutateAsync(c.id)} />
                )}
              </li>
            ))}
          </ul>
        </section>
      </div>
    </main>
  )
}
