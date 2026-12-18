import { useId, useState } from 'react'
import { Boxes, Home, LayoutGrid, MessageSquareText, Palette, Repeat, Trash2 } from 'lucide-react'
import { ImageSourceField } from '@/components/media/ImageSourceField'
import { RefSlot } from '@/components/generate/RefSlot'
import { ErrorState } from '@/components/studio/states'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { useMediaItem } from '@/hooks/useMedia'
import { useShootRun } from '@/hooks/useProductShoot'
import { PACKAGING_LABELS, shootApi, type ShootOptions } from '@/lib/productShoot'
import { plural } from '@/lib/utils'
import { announce } from '@/stores/ui'
import { Chips, MultiChips } from './parts'
import { labelled, panel } from './shared'

function Tool({ icon, title, intro, children }: { icon: React.ReactNode; title: string; intro: string; children: React.ReactNode }) {
  const id = useId()
  return (
    <section aria-labelledby={id} className={panel}>
      <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
        <h2 id={id} className="flex items-center gap-2 font-display text-panel font-semibold">
          <span aria-hidden className="text-studio-accent-hover [&>svg]:size-4">
            {icon}
          </span>
          {title}
        </h2>
        <p className="text-small text-studio-muted">{intro}</p>
      </div>
      {children}
    </section>
  )
}

function Go({ label, blocked, pending, error }: { label: string; blocked: string | null; pending: boolean; error: unknown }) {
  return (
    <>
      {!!error && <ErrorState compact title="Couldn't start" error={error} />}
      <div className="flex flex-wrap items-center gap-3">
        <Button type="submit" variant="primary" disabled={!!blocked || pending}>
          {label}
        </Button>
        {blocked && <p className="text-small text-studio-muted">{blocked}</p>}
      </div>
    </>
  )
}

const done = (n: number, what: string) => announce(`Making ${plural(n, what)}. They appear below as they finish.`)

function ListingSet({ options, productId }: { options: ShootOptions; productId: string | null }) {
  const [group, setGroup] = useState('home')
  const [market, setMarket] = useState('daraz')
  const run = useShootRun(shootApi.listingSet)
  return (
    <form
      className="flex flex-col gap-3"
      onSubmit={(e) => {
        e.preventDefault()
        if (productId) run.mutate({ product_id: productId, group, marketplace: market }, { onSuccess: (r) => done(r.items.length + r.packshots.length, 'picture') })
      }}
    >
      <Chips label="Kind of product" options={options.groups} value={group} onChange={(v) => v && setGroup(v)} />
      <Chips label="For" options={options.marketplaces} value={market} onChange={(v) => v && setMarket(v)} />
      <Go label="Make the set" blocked={productId ? null : 'Pick a product above.'} pending={run.isPending} error={run.isError && run.error} />
    </form>
  )
}

function Views({ options }: { options: ShootOptions }) {
  const [image, setImage] = useState<string | null>(null)
  const [views, setViews] = useState<string[]>(['side', 'back'])
  const run = useShootRun(shootApi.views)
  return (
    <form
      className="flex flex-col gap-3"
      onSubmit={(e) => {
        e.preventDefault()
        if (image) run.mutate({ image_id: image, views }, { onSuccess: (r) => done(r.items.length, 'view') })
      }}
    >
      <RefSlot label="Picture" value={image} onChange={setImage} required description="A photo from this page, a product or a model wearing it." />
      <MultiChips label="Views" options={options.views} value={views} onChange={setViews} max={4} />
      <Go label={`Make ${plural(views.length, 'view')}`} blocked={!image ? 'Pick a picture.' : !views.length ? 'Pick a view.' : null} pending={run.isPending} error={run.isError && run.error} />
    </form>
  )
}

function Colours() {
  const uid = useId()
  const [image, setImage] = useState<string | null>(null)
  const [text, setText] = useState('')
  const colours = text.split(',').map((c) => c.trim()).filter(Boolean).slice(0, 6)
  const run = useShootRun(shootApi.colours)
  return (
    <form
      className="flex flex-col gap-3"
      onSubmit={(e) => {
        e.preventDefault()
        if (image && colours.length) run.mutate({ image_id: image, colours }, { onSuccess: (r) => done(r.items.length, 'colour') })
      }}
    >
      <RefSlot label="Picture" value={image} onChange={setImage} required />
      <div className="flex max-w-xl flex-col gap-1.5">
        <Label htmlFor={`${uid}-c`}>Colours, separated by commas</Label>
        <Input id={`${uid}-c`} value={text} onChange={(e) => setText(e.target.value)} placeholder="e.g. navy blue, maroon, mint green" />
      </div>
      <Go label={colours.length ? `Make ${plural(colours.length, 'colour')}` : 'Make colours'} blocked={!image ? 'Pick a picture.' : !colours.length ? 'Name a colour or two.' : null} pending={run.isPending} error={run.isError && run.error} />
    </form>
  )
}

type Note = { text: string; x: number; y: number }

function Callouts() {
  const uid = useId()
  const [image, setImage] = useState<string | null>(null)
  const [notes, setNotes] = useState<Note[]>([])
  const [theme, setTheme] = useState<'light' | 'dark'>('light')
  const item = useMediaItem(image)
  const src = item.data?.media_url ?? item.data?.thumb_url
  const run = useShootRun(shootApi.callouts)
  const filled = notes.filter((n) => n.text.trim())
  return (
    <form
      className="flex flex-col gap-3"
      onSubmit={(e) => {
        e.preventDefault()
        if (image && filled.length) run.mutate({ image_id: image, notes: filled, theme }, { onSuccess: () => announce('Call-outs added; the new picture is below.') })
      }}
    >
      {!image ? (
        <RefSlot label="Picture" value={image} onChange={(id) => (setImage(id), setNotes([]))} required />
      ) : (
        <div className="grid gap-4 md:grid-cols-[minmax(0,22rem)_minmax(0,1fr)]">
          <div>
            {/* a click puts a point there; the label's text goes in the list beside it */}
            <button
              type="button"
              className="relative block w-full cursor-crosshair overflow-hidden rounded-[6px] border border-studio-border-strong"
              aria-label="Click the picture where a call-out should point"
              onClick={(e) => {
                if (notes.length >= 6) return
                const r = e.currentTarget.getBoundingClientRect()
                setNotes((n) => [...n, { text: '', x: (e.clientX - r.left) / r.width, y: (e.clientY - r.top) / r.height }])
              }}
            >
              {src && <img src={src} alt="" className="w-full" />}
              {notes.map((n, i) => (
                <span key={i} aria-hidden className="absolute flex size-5 -translate-x-1/2 -translate-y-1/2 items-center justify-center rounded-full bg-studio-accent text-[11px] font-bold text-studio-on-gold" style={{ left: `${n.x * 100}%`, top: `${n.y * 100}%` }}>
                  {i + 1}
                </span>
              ))}
            </button>
            <Button type="button" variant="ghost" size="sm" className="mt-1" onClick={() => (setImage(null), setNotes([]))}>
              Another picture
            </Button>
          </div>
          <div className="flex flex-col gap-2">
            {!notes.length && <p className="text-small text-studio-muted">Click the picture where each label should point (up to six).</p>}
            {notes.map((n, i) => (
              <div key={i} className="flex items-end gap-2">
                <div className="flex flex-1 flex-col gap-1">
                  <Label htmlFor={`${uid}-n${i}`}>Label {i + 1}</Label>
                  <Input id={`${uid}-n${i}`} value={n.text} maxLength={60} dir="auto" onChange={(e) => setNotes((all) => all.map((x, j) => (j === i ? { ...x, text: e.target.value } : x)))} placeholder="e.g. 100% cotton" />
                </div>
                <Button type="button" variant="ghost" size="icon" aria-label={`Remove label ${i + 1}`} onClick={() => setNotes((all) => all.filter((_, j) => j !== i))}>
                  <Trash2 aria-hidden />
                </Button>
              </div>
            ))}
            <Chips
              label="Labels"
              options={[
                { id: 'light' as const, label: 'Light' },
                { id: 'dark' as const, label: 'Dark' },
              ]}
              value={theme}
              onChange={(v) => v && setTheme(v)}
              hint="Urdu labels are written right to left, as they should be."
            />
          </div>
        </div>
      )}
      <Go label="Add the call-outs" blocked={!image ? 'Pick a picture.' : !filled.length ? 'Write at least one label.' : null} pending={run.isPending} error={run.isError && run.error} />
    </form>
  )
}

function Room({ productId }: { productId: string | null }) {
  const uid = useId()
  const [room, setRoom] = useState<string | null>(null)
  const [where, setWhere] = useState('')
  const [size, setSize] = useState('')
  const run = useShootRun(shootApi.room)
  return (
    <form
      className="flex flex-col gap-3"
      onSubmit={(e) => {
        e.preventDefault()
        if (room && productId)
          run.mutate({ room_id: room, product_id: productId, takes: 2, ...(where.trim() ? { where: where.trim() } : {}), ...(Number(size) > 0 ? { size_cm: Number(size) } : {}) }, { onSuccess: (r) => done(r.items.length, 'picture') })
      }}
    >
      <div className="grid gap-4 md:grid-cols-[16rem_minmax(0,1fr)]">
        <ImageSourceField label="Room photo" value={room} onChange={setRoom} required aspectClass="aspect-[4/3]" />
        <div className="flex flex-col gap-3">
          <div className="flex flex-col gap-1.5">
            <Label htmlFor={`${uid}-w`}>Where in the room (optional)</Label>
            <Input id={`${uid}-w`} value={where} maxLength={200} onChange={(e) => setWhere(e.target.value)} placeholder="e.g. on the wall above the sofa" />
          </div>
          <div className="flex w-40 flex-col gap-1.5">
            <Label htmlFor={`${uid}-s`}>Real width, cm (optional)</Label>
            <Input id={`${uid}-s`} inputMode="numeric" value={size} onChange={(e) => setSize(e.target.value.replace(/\D/g, '').slice(0, 4))} placeholder="e.g. 60" />
          </div>
        </div>
      </div>
      <Go label="Place it in the room" blocked={!productId ? 'Pick a product above.' : !room ? 'Add a photo of the room.' : null} pending={run.isPending} error={run.isError && run.error} />
    </form>
  )
}

function Packaging({ options }: { options: ShootOptions }) {
  const [design, setDesign] = useState<string | null>(null)
  const [kinds, setKinds] = useState<string[]>(['box'])
  const run = useShootRun(shootApi.packaging)
  return (
    <form
      className="flex flex-col gap-3"
      onSubmit={(e) => {
        e.preventDefault()
        if (design && kinds.length) run.mutate({ design_id: design, kinds, aspect: '1:1' }, { onSuccess: (r) => done(r.items.length, 'mockup') })
      }}
    >
      <RefSlot label="Logo or label" value={design} onChange={setDesign} required description="Your logo or label artwork." />
      <MultiChips label="On" options={labelled(options.packaging, PACKAGING_LABELS)} value={kinds} onChange={setKinds} />
      <Go label={`Make ${plural(kinds.length, 'mockup')}`} blocked={!design ? 'Add your logo or label.' : !kinds.length ? 'Pick one or more.' : null} pending={run.isPending} error={run.isError && run.error} />
    </form>
  )
}

export function MoreTab({ options, productId }: { options: ShootOptions; productId: string | null }) {
  return (
    <div className="flex flex-col gap-4">
      <Tool icon={<LayoutGrid />} title="Listing set" intro="One click: the plain main picture, two scenes and a close-up for your product page.">
        <ListingSet options={options} productId={productId} />
      </Tool>
      <Tool icon={<Repeat />} title="Other views" intro="The same shot from the side, the back or at an angle.">
        <Views options={options} />
      </Tool>
      <Tool icon={<Palette />} title="Colours" intro="The same picture in your other colours.">
        <Colours />
      </Tool>
      <Tool icon={<MessageSquareText />} title="Call-outs" intro="Labels pointing at features, in English or Urdu.">
        <Callouts />
      </Tool>
      <Tool icon={<Home />} title="In a room" intro="See the product in your customer's room, or your own.">
        <Room productId={productId} />
      </Tool>
      <Tool icon={<Boxes />} title="Packaging mockups" intro="Your logo or label on a box, bottle, bag and more.">
        <Packaging options={options} />
      </Tool>
    </div>
  )
}
