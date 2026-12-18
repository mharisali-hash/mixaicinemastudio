import { Check, Loader2, Trash2, TriangleAlert } from 'lucide-react'
import { RefSlot } from '@/components/generate/RefSlot'
import { ErrorState } from '@/components/studio/states'
import { Button } from '@/components/ui/button'
import { useMediaItem } from '@/hooks/useMedia'
import { useProducts, useShootRun } from '@/hooks/useProductShoot'
import { shootApi, type Product } from '@/lib/productShoot'
import { cn } from '@/lib/utils'
import { announce } from '@/stores/ui'

function ProductTile({ p, picked, onToggle, onRemove }: { p: Product; picked: boolean; onToggle: () => void; onRemove: () => void }) {
  // the cut-out version once it's done; the photo itself while it's still cutting
  const shown = useMediaItem(p.id)
  const src = shown.data?.thumb_url ?? shown.data?.media_url
  const ready = p.state === 'ready'
  return (
    <li className="relative">
      <button
        type="button"
        aria-pressed={picked}
        disabled={!ready}
        onClick={onToggle}
        aria-label={`${p.title}${ready ? '' : p.state === 'cutting' ? ', still being cut out' : ', the cut-out failed'}`}
        className={cn(
          'block size-24 overflow-hidden rounded-[6px] border-2 bg-[conic-gradient(#2a2a2a_25%,#333_0_50%,#2a2a2a_0_75%,#333_0)] bg-[length:16px_16px] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-studio-accent',
          picked ? 'border-studio-accent' : 'border-studio-border-strong',
          !ready && 'opacity-70',
        )}
      >
        {src && <img src={src} alt="" className="size-full object-contain" />}
        <span className="absolute left-1 top-1 rounded-[4px] bg-black/60 p-0.5" aria-hidden>
          {p.state === 'cutting' ? <Loader2 className="size-3.5 animate-spin" /> : p.state === 'failed' ? <TriangleAlert className="size-3.5 text-studio-danger" /> : picked ? <Check className="size-3.5 text-studio-accent-hover" /> : null}
        </span>
      </button>
      <Button type="button" variant="ghost" size="icon-sm" onClick={onRemove} aria-label={`Remove ${p.title}`} className="absolute -right-1 -top-1 bg-studio-panel">
        <Trash2 aria-hidden className="size-3.5" />
      </Button>
      <p className="mt-1 w-24 truncate text-small text-studio-muted">{p.title}</p>
    </li>
  )
}

/** The products this workspace has added, each cut out once. Pick one or more to shoot. */
export function ProductStrip({ picked, onPicked, max = 10 }: { picked: string[]; onPicked: (ids: string[]) => void; max?: number }) {
  const products = useProducts()
  const add = useShootRun((id: string) => shootApi.addProduct(id))
  const remove = useShootRun((id: string) => shootApi.removeProduct(id))
  const list = products.data ?? []
  const toggle = (id: string) => onPicked(picked.includes(id) ? picked.filter((x) => x !== id) : max === 1 ? [id] : [...picked, id].slice(-max))

  return (
    <section aria-labelledby="ps-products" className="flex flex-col gap-2">
      <div className="flex flex-wrap items-baseline gap-x-3">
        <h2 id="ps-products" className="section-label">
          Your products
        </h2>
        <p className="text-small text-studio-muted">
          {max === 1 ? 'Pick one.' : 'Pick one or more.'} We cut each one out once; your own photo stays as it is.
        </p>
      </div>
      <ul className="flex flex-wrap items-start gap-3">
        {list.map((p) => (
          <ProductTile
            key={p.id}
            p={p}
            picked={picked.includes(p.id)}
            onToggle={() => toggle(p.id)}
            onRemove={() =>
              remove.mutate(p.id, {
                onSuccess: () => {
                  onPicked(picked.filter((x) => x !== p.id))
                  announce(`${p.title} removed from your products.`)
                },
              })
            }
          />
        ))}
        <li>
          <RefSlot
            label="Add a product"
            value={null}
            description="A clear photo of one product, whole in frame."
            onChange={(id) =>
              id &&
              add.mutate(id, {
                onSuccess: (p) => {
                  onPicked(max === 1 ? [p.id] : [...picked, p.id].slice(-max))
                  announce('Cutting the product out. It is ready in a few seconds.')
                },
              })
            }
          />
        </li>
      </ul>
      {add.isError && <ErrorState compact title="Couldn't add that product" error={add.error} />}
      {products.isError && <ErrorState compact title="Couldn't load your products" error={products.error} onRetry={() => products.refetch()} />}
    </section>
  )
}
