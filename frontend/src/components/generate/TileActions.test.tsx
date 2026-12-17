import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { media } from '@/test/media-fixtures'
import type { TileHandlers } from './TileMenu'
import { TileActions } from './TileActions'

const handlers = () =>
  ({ open: vi.fn(), details: vi.fn(), regenerate: vi.fn(), upscale: vi.fn(), remove: vi.fn(), edit: vi.fn(), img2img: vi.fn(), animate: vi.fn(),
     onUseAsRef: vi.fn(), favourite: vi.fn(), move: vi.fn(), rename: vi.fn(), reuse: vi.fn(), refLabel: 'Use as reference' }) as TileHandlers

describe('tile hover buttons', () => {
  it('a video shows Delete without opening the menu', async () => {
    const h = handlers()
    const item = media('v', { title: 'Sunset drive', kind: 'video' })
    render(<TileActions item={item} state="ready" handlers={h} fav={false} />)
    await userEvent.setup().click(screen.getByRole('button', { name: 'Delete Sunset drive' }))
    expect(h.remove).toHaveBeenCalledWith(item)
  })

  it('an audio track shows Rename; a picture keeps both in the menu', async () => {
    const h = handlers()
    const track = media('a', { title: 'warm acoustic folk', kind: 'audio' })
    const { unmount } = render(<TileActions item={track} state="ready" handlers={h} fav={false} />)
    await userEvent.setup().click(screen.getByRole('button', { name: 'Rename warm acoustic folk' }))
    expect(h.rename).toHaveBeenCalledWith(track)
    unmount()
    render(<TileActions item={media('p', { title: 'Tree' })} state="ready" handlers={h} fav={false} />)
    expect(screen.queryByRole('button', { name: 'Delete Tree' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Rename Tree' })).not.toBeInTheDocument()
  })
})
