import { render, screen } from '@testing-library/react'
import { createMemoryRouter, RouterProvider } from 'react-router'
import { describe, expect, it } from 'vitest'
import { RouteError } from './RouteError'

const mount = (fail: () => never) =>
  render(
    <RouterProvider
      router={createMemoryRouter([{ errorElement: <RouteError />, children: [{ path: '/', lazy: async () => fail() }] }])}
    />,
  )

describe('RouteError', () => {
  it('reads a lazy page that came back empty after a deploy as an update', async () => {
    mount(() => {
      throw new TypeError("Cannot read properties of undefined (reading 'AdminLayout')")
    })
    expect(await screen.findByRole('heading', { name: 'Jafat AI Studio was just updated' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Reload' })).toBeInTheDocument()
  })

  it('reads a missing chunk the same way', async () => {
    mount(() => {
      throw new TypeError('Failed to fetch dynamically imported module: https://jafat.ai/assets/x.js')
    })
    expect(await screen.findByRole('heading', { name: 'Jafat AI Studio was just updated' })).toBeInTheDocument()
  })

  it('keeps any other crash plain, with a way home', async () => {
    mount(() => {
      throw new Error('boom')
    })
    expect(await screen.findByRole('heading', { name: 'This page hit a problem' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Go to Home' })).toHaveAttribute('href', '/')
  })
})
