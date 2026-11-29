import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Bug, Check, Copy, RotateCcw } from 'lucide-react'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Label } from '@/components/ui/label'
import { Textarea } from '@/components/ui/textarea'
import { ChipGroup } from '@/components/studio/chip'
import { EmptyState, ErrorState } from '@/components/studio/states'
import { useMe } from '@/hooks/useAuth'
import { api } from '@/lib/api'
import type { ErrorGroup } from '@/lib/types'
import { cn } from '@/lib/utils'
import { useToasts } from '@/stores/toasts'
import { AdminPage, when } from './shared'

type Status = 'open' | 'fixed' | 'all'
const STATUSES: { value: Status; label: string }[] = [
  { value: 'open', label: 'Open' },
  { value: 'fixed', label: 'Fixed' },
  { value: 'all', label: 'All' },
]
const KEY = ['admin-errors'] as const

// "worker image-audio" reads better as "Image worker"; the API is just the app
const where = (source: string) =>
  source === 'api' ? 'App (API)' : source.startsWith('worker ') ? `Worker: ${source.slice(7).replace(/,/g, ', ')}` : source

function ErrorRow({ g, onFix, onReopen, busy }: { g: ErrorGroup; onFix: () => void; onReopen: () => void; busy: boolean }) {
  const push = useToasts((s) => s.push)
  const text = [g.title, '', `${g.count}× · first ${g.first_seen} · last ${g.last_seen} · ${g.source} · ${g.logger}`, '', g.sample, '', g.trace]
    .filter((x, i, a) => x || a[i - 1])
    .join('\n')
  return (
    <li className={cn('rounded-[8px] border bg-studio-raised', g.came_back ? 'border-studio-danger/60' : 'border-studio-border')}>
      <details>
        <summary className="flex cursor-pointer list-none flex-wrap items-start gap-2 p-3 focus-visible:outline-none focus-visible:ring-[3px] focus-visible:ring-inset focus-visible:ring-studio-gold/50">
          <Badge tone={g.level === 'WARNING' ? 'warning' : 'danger'}>{g.level === 'WARNING' ? 'Warning' : 'Error'}</Badge>
          {g.came_back && <Badge tone="danger">Came back</Badge>}
          <span className="min-w-0 flex-1 basis-64 break-words text-body font-medium">{g.title}</span>
          <span className="whitespace-nowrap text-small tabular-nums text-studio-muted">
            {g.count.toLocaleString('en-GB')}× · last {when(g.last_seen)}
          </span>
        </summary>
        <div className="flex flex-col gap-2 border-t border-studio-border p-3">
          <p className="text-small text-studio-muted">
            {where(g.source)} · first seen {when(g.first_seen)}
            {g.fixed_at && ` · marked fixed ${when(g.fixed_at)} by ${g.fixed_by}`}
          </p>
          {g.fixed_note && <p className="text-small">Fix note: {g.fixed_note}</p>}
          <pre className="max-h-80 overflow-auto whitespace-pre-wrap break-words rounded-[6px] bg-studio-panel p-2 font-mono text-small">{g.trace || g.sample}</pre>
          <div className="flex flex-wrap gap-2">
            <Button
              size="sm"
              variant="secondary"
              onClick={() =>
                void navigator.clipboard
                  .writeText(text)
                  .then(() => push({ title: 'Copied', detail: 'Paste it to whoever is fixing it.', tone: 'done' }))
                  .catch(() => push({ title: "Couldn't copy", detail: 'Select the text and copy it instead.', tone: 'failed' }))
              }
            >
              <Copy aria-hidden /> Copy details
            </Button>
            {g.fixed_at ? (
              <Button size="sm" variant="ghost" onClick={onReopen} disabled={busy}>
                <RotateCcw aria-hidden /> Reopen
              </Button>
            ) : (
              <Button size="sm" onClick={onFix} disabled={busy}>
                <Check aria-hidden /> Mark fixed
              </Button>
            )}
          </div>
        </div>
      </details>
    </li>
  )
}

/** Admin → Error log: what went wrong in the app and the workers, grouped, newest first. "Came back" ones lead:
 * they were marked fixed and happened again. */
export function ErrorLogPage() {
  const { data: me } = useMe()
  const qc = useQueryClient()
  const push = useToasts((s) => s.push)
  const [status, setStatus] = useState<Status>('open')
  const [fixing, setFixing] = useState<ErrorGroup | null>(null)
  const [note, setNote] = useState('')
  const list = useQuery({
    queryKey: [...KEY, status],
    queryFn: () => api.admin.errors(status),
    enabled: !!me?.admin,
    refetchInterval: 30_000,
    placeholderData: (prev) => prev,
  })
  const done = () => void qc.invalidateQueries({ queryKey: KEY })
  const fix = useMutation({
    mutationFn: ({ fp, note }: { fp: string; note: string }) => api.admin.errorFixed(fp, note),
    onSuccess: () => {
      setFixing(null)
      setNote('')
      push({ title: 'Marked fixed', detail: "If it happens again it comes back here marked 'Came back'.", tone: 'done' })
      done()
    },
  })
  const reopen = useMutation({ mutationFn: (fp: string) => api.admin.errorReopen(fp), onSuccess: done })
  const rows = list.data?.items ?? []
  return (
    <AdminPage
      id="errors-title"
      title="Error log"
      intro="Errors from the app and the workers, collected automatically. The same problem is one row with a count. Mark it fixed once it's dealt with; if it happens again it comes back here."
    >
      <ChipGroup label="Show" options={STATUSES} value={status} onChange={(v) => v && setStatus(v)} allowEmpty={false} />
      {list.data && status !== 'open' && list.data.open > 0 && (
        <p className="text-small text-studio-muted">{list.data.open} still open.</p>
      )}
      {list.isError ? (
        <ErrorState title="Couldn't load the error log" error={list.error} onRetry={() => list.refetch()} />
      ) : list.isPending ? (
        <p role="status" className="text-body text-studio-muted">
          Loading…
        </p>
      ) : rows.length === 0 ? (
        <EmptyState icon={<Bug />} title={status === 'open' ? 'No open errors' : 'Nothing here'}>
          {status === 'open' ? 'Everything is running cleanly. New errors show up here as they happen.' : 'Errors you mark fixed are kept here for 90 days.'}
        </EmptyState>
      ) : (
        <ul aria-label="Errors" className="flex flex-col gap-2">
          {rows.map((g) => (
            <ErrorRow key={g.fp} g={g} busy={fix.isPending || reopen.isPending} onFix={() => setFixing(g)} onReopen={() => reopen.mutate(g.fp)} />
          ))}
        </ul>
      )}
      <Dialog open={!!fixing} onOpenChange={(o) => !o && !fix.isPending && setFixing(null)}>
        <DialogContent aria-describedby="fix-desc">
          <DialogHeader>
            <DialogTitle>Mark this error fixed?</DialogTitle>
            <DialogDescription id="fix-desc">It leaves the open list. If it happens again it comes back, marked "Came back".</DialogDescription>
          </DialogHeader>
          <form
            className="flex flex-col gap-3"
            onSubmit={(e) => {
              e.preventDefault()
              if (fixing) fix.mutate({ fp: fixing.fp, note })
            }}
          >
            <div className="flex flex-col gap-1.5">
              <Label htmlFor="fix-note">What fixed it (optional)</Label>
              <Textarea id="fix-note" rows={3} maxLength={1000} value={note} onChange={(e) => setNote(e.target.value)} placeholder="e.g. the update of 29 Nov" />
            </div>
            {fix.error && <p role="alert" className="text-small text-studio-danger">{fix.error.message}</p>}
            <DialogFooter>
              <Button type="button" variant="secondary" onClick={() => setFixing(null)}>
                Cancel
              </Button>
              <Button type="submit" loading={fix.isPending}>
                Mark fixed
              </Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>
    </AdminPage>
  )
}
