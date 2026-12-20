import { useId } from 'react'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { negativeSwitch, readsNegative } from '@/lib/negative'
import type { ModelInfo } from '@/lib/types'

interface Props {
  value: string
  onChange: (v: string) => void
  model?: ModelInfo
  speedId?: string
  models: ModelInfo[]
  onSwitch?: (model: string, speed?: string) => void
}

export function NegativeField({ value, onChange, model, speedId, models, onSwitch }: Props) {
  const uid = useId()
  const skipped = !!value.trim() && readsNegative(model, speedId) === false
  const swap = skipped ? negativeSwitch(model, speedId, models) : null
  return (
    <div>
      <Label htmlFor={`${uid}-neg`} className="mb-1.5">
        Avoid (negative prompt)
      </Label>
      <Input
        id={`${uid}-neg`}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        placeholder="e.g. text, watermark, extra fingers, blur"
        aria-describedby={skipped ? `${uid}-why` : undefined}
      />
      {skipped && (
        <p id={`${uid}-why`} className="mt-1.5 flex flex-wrap items-center gap-2 text-small text-studio-warning" role="status">
          {model?.label} is a fast model that skips this list.
          {swap && onSwitch && (
            <Button type="button" size="sm" variant="outline" onClick={() => onSwitch(swap.model, swap.speed)}>
              Use {swap.label}
            </Button>
          )}
        </p>
      )}
    </div>
  )
}
