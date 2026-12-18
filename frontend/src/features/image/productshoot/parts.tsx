import { useId } from 'react'
import { cn } from '@/lib/utils'

const chip =
  'min-h-8 rounded-[6px] border px-2.5 py-1 text-small transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-studio-accent'
const on = 'border-studio-accent bg-studio-accent/15 text-studio-text'
const off = 'border-studio-border-strong bg-studio-raised text-studio-muted hover:text-studio-text hover:border-studio-border-hover'

/** One choice from a short list, as a row of buttons (a radio group to assistive tech). */
export function Chips<T extends string | number>({
  label,
  options,
  value,
  onChange,
  name,
  hint,
  allowNone,
}: {
  label: string
  options: readonly { id: T; label: string }[]
  value: T | null
  onChange: (v: T | null) => void
  name?: (v: T) => string
  hint?: React.ReactNode
  allowNone?: boolean
}) {
  const id = useId()
  return (
    <div className="flex flex-col gap-1.5">
      <div id={id} className="section-label">
        {label}
      </div>
      <div role="radiogroup" aria-labelledby={id} className="flex flex-wrap gap-1.5">
        {options.map((o) => {
          const picked = value === o.id
          return (
            <button
              key={String(o.id)}
              type="button"
              role="radio"
              aria-checked={picked}
              onClick={() => onChange(picked && allowNone ? null : o.id)}
              className={cn(chip, picked ? on : off)}
            >
              {name ? name(o.id) : o.label}
            </button>
          )
        })}
      </div>
      {hint && <p className="text-small text-studio-muted">{hint}</p>}
    </div>
  )
}

/** One choice shown as picture cards. Same radio semantics as Chips. */
export function PictureCards<T extends string>({
  label,
  labelledBy,
  options,
  value,
  onChange,
  picture,
  allowNone,
  hint,
  className,
  tint = 'from-[#b9a48a] to-[#6f6457]',
}: {
  label?: string
  labelledBy?: string
  options: readonly { id: T; label: string; tint?: string }[]
  value: T | null
  onChange: (v: T | null) => void
  picture: (id: T) => string
  allowNone?: boolean
  hint?: React.ReactNode
  className?: string
  tint?: string
}) {
  const id = useId()
  return (
    <div className="flex flex-col gap-1.5">
      {label && (
        <div id={id} className="section-label">
          {label}
        </div>
      )}
      <div role="radiogroup" aria-labelledby={labelledBy ?? id} className={cn('grid gap-2', className)}>
        {options.map((o) => {
          const picked = value === o.id
          return (
            <button
              key={o.id}
              type="button"
              role="radio"
              aria-checked={picked}
              onClick={() => onChange(picked && allowNone ? null : o.id)}
              className={cn(
                'group relative aspect-[4/3] overflow-hidden rounded-[6px] border-2 bg-gradient-to-br text-left shadow-card focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-studio-accent',
                o.tint ?? tint,
                picked ? 'border-studio-accent' : 'border-transparent hover:border-studio-border-hover',
              )}
            >
              <img
                src={picture(o.id)}
                alt=""
                loading="lazy"
                decoding="async"
                onError={(e) => (e.currentTarget.style.display = 'none')}
                className="absolute inset-0 size-full object-cover transition-transform duration-300 group-hover:scale-105"
              />
              <span className="absolute inset-x-0 bottom-0 bg-gradient-to-t from-black/70 to-transparent px-2 pb-1.5 pt-6 text-small font-medium text-white">
                {o.label}
              </span>
              {picked && <span aria-hidden className="absolute right-1.5 top-1.5 size-3 rounded-full border-2 border-white bg-studio-accent" />}
            </button>
          )
        })}
      </div>
      {hint && <p className="text-small text-studio-muted">{hint}</p>}
    </div>
  )
}

/** Several choices, as toggle buttons. */
export function MultiChips({
  label,
  options,
  value,
  onChange,
  max,
  hint,
}: {
  label: string
  options: readonly { id: string; label: string }[]
  value: string[]
  onChange: (v: string[]) => void
  max?: number
  hint?: React.ReactNode
}) {
  const id = useId()
  const flip = (v: string) => onChange(value.includes(v) ? value.filter((x) => x !== v) : max && value.length >= max ? value : [...value, v])
  return (
    <div className="flex flex-col gap-1.5" role="group" aria-labelledby={id}>
      <div id={id} className="section-label">
        {label}
      </div>
      <div className="flex flex-wrap gap-1.5">
        {options.map((o) => (
          <button key={o.id} type="button" aria-pressed={value.includes(o.id)} onClick={() => flip(o.id)} className={cn(chip, value.includes(o.id) ? on : off)}>
            {o.label}
          </button>
        ))}
      </div>
      {hint && <p className="text-small text-studio-muted">{hint}</p>}
    </div>
  )
}

export function TabIntro({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
      <h2 className="font-display text-panel font-semibold">{title}</h2>
      <p className="text-small text-studio-muted">{children}</p>
    </div>
  )
}
