import type { ModelInfo } from '@/lib/types'

// the slower model of the same family that does read a negative prompt
const SIBLING: Record<string, string> = { zimage_turbo: 'zimage_base', flux2_klein: 'chroma1_hd', qwen_image_edit_2511: 'flux2_klein_edit' }

interface Switch {
  label: string
  model: string
  speed?: string
}

/** undefined when the server didn't say (older servers): then nothing is claimed either way. */
export function readsNegative(model: ModelInfo | undefined, speedId?: string): boolean | undefined {
  if (!model) return undefined
  const speed = model.speeds?.find((s) => s.id === (speedId ?? model.default_speed))
  return speed?.negative ?? model.negative
}

/** Where "Avoid" would work instead: a slower speed of this model, else a sibling model, else any that reads it. */
export function negativeSwitch(model: ModelInfo | undefined, speedId: string | undefined, models: ModelInfo[]): Switch | null {
  if (!model || readsNegative(model, speedId) !== false) return null
  const own = model.speeds?.find((s) => s.negative && s.available !== false)
  if (own) return { label: own.label, model: model.id, speed: own.id }
  const ok = (m: ModelInfo) => m.available && m.installed !== false && m.type === model.type && m.negative
  const other = models.find((m) => m.id === SIBLING[model.id] && ok(m)) ?? models.find(ok)
  return other ? { label: other.label, model: other.id } : null
}
