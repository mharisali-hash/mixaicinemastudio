import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { mockApi, renderAt } from '@/test/media-fixtures'
import type { ErrorGroup } from '@/lib/types'
import { ErrorLogPage } from './ErrorLogPage'

const admin = { id: 'a1', email: 'a@example.com', display_name: 'A', workspace_id: 'w1', role: 'owner', admin: true, verified: true }

const group = (over: Partial<ErrorGroup> = {}): ErrorGroup => ({
  fp: 'f1', level: 'ERROR', logger: 'mixai.worker', title: 'job failed — OperationalError: database is locked',
  sample: 'job 11 failed', trace: 'Traceback (most recent call last):\n  ...', source: 'worker video-audio', count: 104,
  first_seen: '2026-11-29T04:41:38+00:00', last_seen: '2026-11-29T04:48:05+00:00', fixed_at: null, fixed_by: null,
  fixed_note: null, came_back: false, ...over,
})

describe('Admin: Error log', () => {
  it('lists grouped errors with their count, shows the trace, and marks one fixed with a note', async () => {
    const calls = mockApi((method, path, query) => {
      if (path === '/admin/errors') return { items: query.status === 'open' ? [group(), group({ fp: 'f2', title: 'came back one', came_back: true })] : [], open: 2 }
      if (method === 'POST') return {}
    })
    renderAt('/admin/errors', [{ path: '/admin/errors', element: <ErrorLogPage /> }], (qc) => qc.setQueryData(['me'], admin))
    const user = userEvent.setup()
    expect(await screen.findByText('job failed — OperationalError: database is locked')).toBeInTheDocument()
    expect(screen.getAllByText(/104×/)).toHaveLength(2)
    expect(screen.getByText('Came back')).toBeInTheDocument()

    const first = within(screen.getAllByRole('listitem')[0])
    await user.click(first.getByText('job failed — OperationalError: database is locked'))
    expect(first.getByText(/Worker: video-audio/)).toBeVisible()
    expect(first.getByText(/Traceback/)).toBeInTheDocument()
    await user.click(first.getByRole('button', { name: /Mark fixed/ }))
    const dlg = within(await screen.findByRole('dialog'))
    await user.type(dlg.getByLabelText(/What fixed it/), 'update of 29 Nov')
    await user.click(dlg.getByRole('button', { name: 'Mark fixed' }))
    await waitFor(() =>
      expect(calls.some((c) => c.method === 'POST' && c.path === '/admin/errors/f1/fixed' && (c.body as { note: string }).note === 'update of 29 Nov')).toBe(true),
    )
  })

  it('says so when nothing is open', async () => {
    mockApi((_m, path) => (path === '/admin/errors' ? { items: [], open: 0 } : undefined))
    renderAt('/admin/errors', [{ path: '/admin/errors', element: <ErrorLogPage /> }], (qc) => qc.setQueryData(['me'], admin))
    expect(await screen.findByText('No open errors')).toBeInTheDocument()
  })
})
