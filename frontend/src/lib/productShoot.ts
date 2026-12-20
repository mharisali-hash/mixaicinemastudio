// Product Shoot (M25, contract v44): the page's lists come from GET /product-shoot/options
import { request } from '@/lib/api'
import type { Job, MediaItem } from '@/lib/types'

export type ShootTab = 'new' | 'photos' | 'videos' | 'model' | 'more'
export type ShootMode = 'exact' | 'free' | 'packshot'
export type ShootAspect = '1:1' | '4:5' | '3:4' | '9:16' | '16:9'

export interface Labelled {
  id: string
  label: string
}

export interface ShootOptions {
  groups: Labelled[]
  scenes: (Labelled & { group: string; shot: string })[]
  shots: Labelled[]
  backdrops: { id: string; hex: string }[]
  shadows: Labelled[]
  aspects: ShootAspect[]
  marketplaces: (Labelled & { aspect: string; px: [number, number]; white: boolean })[]
  camera_moves: Labelled[]
  scene_motions: Labelled[]
  video_lengths: number[]
  video_aspects: string[]
  wear: (Labelled & { framing: string; extra_close: string | null })[]
  model_picker: Record<'gender' | 'age' | 'look' | 'body' | 'hair' | 'pose', string[]>
  views: Labelled[]
  packaging: string[]
  folder_id: string
  new_product?: NewProductOptions
}

export interface NewProductOptions {
  feels: (Labelled & { colours: string[] })[]
  layouts: Labelled[]
  packs: Labelled[]
  show: string[]
}

export interface LogoForm {
  name: string
  what?: string
  tagline?: string
  feel: string
  palette: string[]
}

export interface PacksForm {
  kit_id: string
  product_id?: string
  what?: string
  weight?: string
  line?: string
  kinds: string[]
  show: 'beside' | 'spilling' | 'pack_only'
  takes: number
}

export interface Product {
  id: string
  title: string
  state: 'ready' | 'cutting' | 'failed'
  photo_id: string | null
  cutout_id: string | null
  job_id: string | null
}

export interface ShootBatch {
  items: MediaItem[]
  jobs: Job[]
}

export interface SavedLook {
  id: string
  name: string
  recipe: Partial<PhotoForm>
  preview_id: string | null
}

export interface PhotoForm {
  mode: ShootMode
  scene_id: string | null
  scene_text: string
  shot: string | null
  aspect: ShootAspect
  marketplaces: string[]
  backdrop: string
  shadow: string
  props: string[]
  style_id: string | null
  match_light: boolean
  takes: number
}

export const DEFAULT_PHOTO: PhotoForm = {
  mode: 'exact',
  scene_id: null,
  scene_text: '',
  shot: null,
  aspect: '1:1',
  marketplaces: [],
  backdrop: 'white',
  shadow: 'soft',
  props: [],
  style_id: null,
  match_light: true,
  takes: 2,
}

export interface PersonForm {
  gender: string
  age: string
  look: string
  body: string
  hair: string
  pose: string
}

export const DEFAULT_PERSON: PersonForm = { gender: 'woman', age: '20s', look: 'south_asian', body: 'average', hair: 'long_dark', pose: 'standing' }

// words people use for the picker values; the ids stay the API's
export const PICK_LABELS: Record<string, string> = {
  woman: 'Woman', man: 'Man', south_asian: 'South Asian', middle_eastern: 'Middle Eastern', east_asian: 'East Asian',
  african: 'African', european: 'European', latin: 'Latin American', slim: 'Slim', average: 'Average', curvy: 'Curvy',
  plus: 'Plus size', athletic: 'Athletic', long_dark: 'Long dark', short_dark: 'Short dark', wavy_brown: 'Wavy brown',
  blonde: 'Blonde', grey: 'Grey', hijab: 'Hijab', curly: 'Curly', standing: 'Standing', angle: 'Three-quarter',
  walking: 'Walking', hand_hip: 'Hand on hip',
}

export const pickLabel = (v: string) => PICK_LABELS[v] ?? v

export const PACKAGING_LABELS: Record<string, string> = {
  box: 'Box', pouch: 'Pouch', bottle: 'Bottle', jar: 'Jar', bag: 'Shopping bag', tshirt: 'T-shirt', mug: 'Mug', tin: 'Tin',
}

/** The body for POST /product-shoot/photos; empty bits left out. */
export function photosPayload(f: PhotoForm, productIds: string[]) {
  return {
    product_ids: productIds,
    mode: f.mode === 'packshot' ? 'exact' : f.mode,
    ...(f.scene_id ? { scene_id: f.scene_id } : {}),
    ...(f.scene_text.trim() ? { scene_text: f.scene_text.trim() } : {}),
    ...(f.shot ? { shot: f.shot } : {}),
    aspect: f.aspect,
    marketplaces: f.marketplaces,
    ...(f.style_id ? { style_id: f.style_id } : {}),
    backdrop: f.backdrop,
    shadow: f.shadow === 'reflection' && f.mode === 'free' ? 'soft' : f.shadow,
    props: f.props.filter((p) => p.trim()),
    match_light: f.match_light,
    takes: f.takes,
  }
}

const base = '/product-shoot'
export const shootApi = {
  options: () => request<ShootOptions>('GET', `${base}/options`),
  products: () => request<Product[]>('GET', `${base}/products`),
  product: (id: string) => request<Product>('GET', `${base}/products/${id}`),
  addProduct: (sourceId: string, title?: string) => request<Product>('POST', `${base}/products`, { source_id: sourceId, ...(title ? { title } : {}) }),
  removeProduct: (id: string) => request<void>('DELETE', `${base}/products/${id}`),
  photos: (body: ReturnType<typeof photosPayload>) => request<ShootBatch>('POST', `${base}/photos`, body),
  packshot: (body: { product_ids: string[]; marketplaces: string[]; aspect: string; backdrop: string; shadow: string }) =>
    request<{ items: MediaItem[] }>('POST', `${base}/packshot`, body),
  video: (body: { image_id: string; camera: string; scene_motion?: string | null; note?: string; duration_s: number; aspect: string }) =>
    request<MediaItem & { job?: Job }>('POST', `${base}/videos`, body),
  suggestMotion: (imageId: string) => request<{ camera: string[]; scene_motion: string | null; why: string }>('GET', `${base}/suggest-motion/${imageId}`),
  models: () => request<MediaItem[]>('GET', `${base}/models`),
  makeModel: (body: PersonForm & { count: number; name?: string }) => request<ShootBatch>('POST', `${base}/models`, body),
  onModel: (body: { person_ids: string[]; product_ids: string[]; category: string; consent: boolean; where?: string; note?: string; takes: number }) =>
    request<ShootBatch>('POST', `${base}/on-model`, body),
  views: (body: { image_id: string; views: string[]; pose?: string }) => request<ShootBatch>('POST', `${base}/views`, body),
  colours: (body: { image_id: string; colours: string[] }) => request<ShootBatch>('POST', `${base}/colours`, body),
  room: (body: { room_id: string; product_id: string; where?: string; size_cm?: number; takes: number }) => request<ShootBatch>('POST', `${base}/room`, body),
  packaging: (body: { design_id: string; kinds: string[]; aspect: string }) => request<ShootBatch>('POST', `${base}/packaging`, body),
  listingSet: (body: { product_id: string; group: string; marketplace: string }) =>
    request<ShootBatch & { packshots: MediaItem[] }>('POST', `${base}/listing-set`, body),
  callouts: (body: { image_id: string; notes: { text: string; x: number; y: number }[]; language?: string; theme: 'light' | 'dark' }) =>
    request<MediaItem>('POST', `${base}/callouts`, body),
  drafts: () => request<MediaItem[]>('GET', `${base}/new`),
  newProduct: (body: { what: string; look?: string; count: number }) => request<ShootBatch>('POST', `${base}/new`, body),
  logos: () => request<MediaItem[]>('GET', `${base}/logos`),
  exactLogos: (body: LogoForm) => request<MediaItem[]>('POST', `${base}/logos/exact`, body),
  designedLogos: (body: LogoForm & { count: number }) => request<ShootBatch>('POST', `${base}/logos/designed`, body),
  saveBrand: (body: LogoForm & { logo_id: string; kit_id?: string }) => request<{ kit_id: string; logo_id: string }>('POST', `${base}/brand`, body),
  packs: (kitId: string) => request<MediaItem[]>('GET', `${base}/packs?kit_id=${encodeURIComponent(kitId)}`),
  makePacks: (body: PacksForm) => request<ShootBatch>('POST', `${base}/packs`, body),
  looks: () => request<SavedLook[]>('GET', `${base}/looks`),
  saveLook: (body: { name: string; recipe: Partial<PhotoForm>; from_media_id?: string }) => request<SavedLook>('POST', `${base}/looks`, body),
  removeLook: (id: string) => request<void>('DELETE', `${base}/looks/${id}`),
}
