import { useState } from 'react'
import { Trash2 } from 'lucide-react'
import { ConfirmDialog } from '@/components/ui/alert-dialog'
import { cn } from '@/lib/utils'
import { useToasts } from '@/stores/toasts'
import { announce } from '@/stores/ui'
import { TILE_BTN } from './TileActions'

const ROW_BTN =
  'inline-flex size-8 shrink-0 items-center justify-center rounded-[6px] text-studio-muted transition-colors duration-150 hover:bg-studio-danger/10 hover:text-studio-danger focus-visible:outline-2 focus-visible:outline-studio-accent [&_svg]:size-4'

/**
 * A trash button that sits on a card next to (never inside) its link, with the confirm step.
 * `overlay` is the dark pill used over a picture; `row` the quiet one for list rows.
 */
export function CardDelete({
  name,
  description,
  onDelete,
  look = 'row',
  className,
}: {
  name: string
  description: React.ReactNode
  onDelete: () => Promise<unknown>
  look?: 'overlay' | 'row'
  className?: string
}) {
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  return (
    <>
      <button
        type="button"
        className={cn(look === 'overlay' ? TILE_BTN : ROW_BTN, className)}
        onClick={() => setOpen(true)}
        disabled={busy}
        aria-label={`Delete ${name}`}
        title="Delete"
      >
        <Trash2 aria-hidden />
      </button>
      <ConfirmDialog
        open={open}
        onOpenChange={setOpen}
        title={`Delete “${name}”?`}
        description={description}
        confirmLabel="Delete"
        tone="danger"
        onConfirm={() => {
          setBusy(true)
          onDelete()
            .then(() => announce(`Deleted ${name}.`))
            // a render still running answers 409 with a sentence worth showing as it is
            .catch((e: Error) => useToasts.getState().push({ tone: 'failed', title: `Couldn't delete ${name}`, detail: e.message }))
            .finally(() => setBusy(false))
        }}
      />
    </>
  )
}
