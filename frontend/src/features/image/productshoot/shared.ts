export const panel = 'flex flex-col gap-4 rounded-[8px] border border-studio-border-strong bg-studio-panel p-3 shadow-card md:p-4'

export const labelled = (ids: readonly string[], names: Record<string, string> = {}) =>
  ids.map((id) => ({ id, label: names[id] ?? id.charAt(0).toUpperCase() + id.slice(1).replace(/_/g, ' ') }))

// sample pictures live in public/product-shoot/<kind>/<id>.webp; a missing one just leaves the tint showing
export const sample = (kind: 'scene' | 'shot' | 'shadow') => (id: string) => `/product-shoot/${kind}/${id}.webp`
