import { useId } from 'react'
import { cn } from '@/lib/utils'

/** A row of radio buttons that look like chips; arrow keys come free with the native inputs. */
export function Chips<V extends string | number>({ legend, value, options, onChange, className }: { legend: string; value: V; options: { value: V; label: string }[]; onChange: (v: V) => void; className?: string }) {
  const name = useId()
  return (
    <fieldset className="flex flex-col gap-1">
      <legend className="section-label mb-1">{legend}</legend>
      <div className={cn('flex flex-wrap gap-1.5', className)}>
        {options.map((o) => (
          <label
            key={o.value}
            className={cn(
              'flex min-h-9 min-w-10 cursor-pointer items-center justify-center rounded-[6px] border px-3 text-center text-small has-focus-visible:outline-2 has-focus-visible:outline-offset-1 has-focus-visible:outline-studio-accent',
              o.value === value ? 'border-studio-accent bg-studio-accent-soft font-medium text-studio-text' : 'border-studio-border-strong bg-studio-raised text-studio-muted hover:border-studio-border-hover hover:text-studio-text',
            )}
          >
            <input type="radio" name={name} value={o.value} checked={o.value === value} onChange={() => onChange(o.value)} className="sr-only" />
            {o.label}
          </label>
        ))}
      </div>
    </fieldset>
  )
}
