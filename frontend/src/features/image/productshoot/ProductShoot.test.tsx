import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { DEFAULT_PHOTO, photosPayload, type ShootOptions } from '@/lib/productShoot'
import { job, media, mockApi, renderAt } from '@/test/media-fixtures'
import { ProductShootPage } from './ProductShootPage'

afterEach(() => vi.unstubAllGlobals())

const OPTIONS: ShootOptions = {
  groups: [
    { id: 'beauty', label: 'Beauty' },
    { id: 'food', label: 'Food & drink' },
  ],
  scenes: [
    { id: 'marble', label: 'White marble', group: 'beauty', shot: 'studio' },
    { id: 'wood-table', label: 'Wooden table', group: 'food', shot: 'lifestyle' },
  ],
  shots: [
    { id: 'studio', label: 'Studio' },
    { id: 'close_up', label: 'Close-up' },
  ],
  backdrops: [{ id: 'white', hex: '#ffffff' }],
  shadows: [
    { id: 'soft', label: 'Soft' },
    { id: 'reflection', label: 'Reflection' },
  ],
  aspects: ['1:1', '4:5'],
  marketplaces: [
    { id: 'daraz', label: 'Daraz', aspect: '1:1', px: [1000, 1000], white: true },
    { id: 'instagram', label: 'Instagram post', aspect: '4:5', px: [1080, 1350], white: false },
  ],
  camera_moves: [
    { id: 'push_in', label: 'Push in' },
    { id: 'orbit', label: 'Orbit' },
  ],
  scene_motions: [{ id: 'mist', label: 'Mist' }],
  video_lengths: [5, 8, 10],
  video_aspects: ['9:16', '1:1'],
  wear: [
    { id: 'top', label: 'Top / shirt', framing: 'full', extra_close: null },
    { id: 'shoes', label: 'Shoes', framing: 'full', extra_close: 'feet' },
  ],
  model_picker: { gender: ['woman', 'man'], age: ['20s'], look: ['south_asian'], body: ['average'], hair: ['long_dark'], pose: ['standing'] },
  views: [{ id: 'side', label: 'Side' }],
  packaging: ['box'],
  folder_id: 'f-ps',
}

const READY = { id: 'p1', title: 'Face cream', state: 'ready', photo_id: 'g0', cutout_id: 'g1', job_id: null }

function api(extra?: (method: string, path: string) => unknown) {
  return mockApi((method, path) => {
    const more = extra?.(method, path)
    if (more !== undefined) return more
    if (path === '/product-shoot/options') return OPTIONS
    if (path === '/product-shoot/products') return [READY]
    if (path === '/product-shoot/looks') return []
    if (path === '/product-shoot/models') return []
    if (path === '/media') return { items: [] }
    const id = path.match(/^\/media\/([\w-]+)$/)?.[1]
    if (id) return { ...media(id, { title: 'Face cream' }), versions: [] }
  })
}

describe('Product Shoot rules', () => {
  it('builds the photos body without the empty bits', () => {
    expect(photosPayload({ ...DEFAULT_PHOTO, scene_id: 'marble', props: ['lemon', ' '] }, ['p1'])).toEqual({
      product_ids: ['p1'],
      mode: 'exact',
      scene_id: 'marble',
      aspect: '1:1',
      marketplaces: [],
      backdrop: 'white',
      shadow: 'soft',
      props: ['lemon'],
      match_light: true,
      takes: 2,
    })
  })
})

describe('Product Shoot page', () => {
  it('shoots the picked product in the picked scene, one set per marketplace shape', async () => {
    const calls = api((method, path) => {
      if (method === 'POST' && path === '/product-shoot/photos') return { items: [media('r1', { media_url: null })], jobs: [job('j1')] }
    })
    renderAt('/image/product-shoot', [{ path: '/image/product-shoot', element: <ProductShootPage /> }])
    const user = userEvent.setup()

    const shoot = await screen.findByRole('button', { name: /Shoot 0 photos/ })
    expect(shoot).toBeDisabled()
    await user.click(await screen.findByRole('button', { name: 'Face cream', pressed: false }))
    expect(screen.getByText('Pick a scene or describe one.')).toBeInTheDocument()
    await user.click(screen.getByRole('radio', { name: 'White marble' }))
    const made = screen.getByRole('group', { name: 'Made for' })
    await user.click(within(made).getByRole('button', { name: 'Daraz' }))
    await user.click(within(made).getByRole('button', { name: 'Instagram post' }))
    await user.click(screen.getByRole('button', { name: /Shoot 4 photos/ }))

    expect(calls.find((c) => c.method === 'POST')).toMatchObject({
      path: '/product-shoot/photos',
      body: { product_ids: ['p1'], mode: 'exact', scene_id: 'marble', marketplaces: ['daraz', 'instagram'], takes: 2 },
    })
  })

  it('makes a plain packshot without a scene', async () => {
    const calls = api((method, path) => {
      if (method === 'POST' && path === '/product-shoot/packshot') return { items: [media('k1')] }
    })
    renderAt('/image/product-shoot', [{ path: '/image/product-shoot', element: <ProductShootPage /> }])
    const user = userEvent.setup()
    await user.click(await screen.findByRole('radio', { name: 'Plain packshot' }))
    await user.click(await screen.findByRole('button', { name: 'Face cream', pressed: false }))
    await user.click(screen.getByRole('button', { name: /Make 1 packshot/ }))
    expect(calls.find((c) => c.method === 'POST')).toMatchObject({ path: '/product-shoot/packshot', body: { product_ids: ['p1'], backdrop: 'white', shadow: 'soft' } })
  })

  it('asks for consent before trying clothes on a real person', async () => {
    api()
    renderAt('/image/product-shoot?tab=model', [{ path: '/image/product-shoot', element: <ProductShootPage /> }])
    const user = userEvent.setup()
    await user.click(await screen.findByRole('radio', { name: 'A photo of a person' }))
    expect(screen.getByText('Add the person’s photo.')).toBeInTheDocument()
    expect(screen.getByRole('checkbox', { name: /I have this person’s permission/ })).not.toBeChecked()
    expect(screen.getByRole('button', { name: /Try it on/ })).toBeDisabled()
  })

  it('opens the video tab with the motion choices', async () => {
    api()
    renderAt('/image/product-shoot?tab=videos', [{ path: '/image/product-shoot', element: <ProductShootPage /> }])
    expect(await screen.findByRole('radio', { name: 'Orbit' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Make a 5-second video' })).toBeDisabled()
  })
})
