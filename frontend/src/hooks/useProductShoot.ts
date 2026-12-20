import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { shootApi, type Product } from '@/lib/productShoot'
import type { MediaItem } from '@/lib/types'

const key = {
  options: ['product-shoot', 'options'] as const,
  products: ['product-shoot', 'products'] as const,
  models: ['product-shoot', 'models'] as const,
  looks: ['product-shoot', 'looks'] as const,
}

export function useShootOptions() {
  return useQuery({ queryKey: key.options, queryFn: shootApi.options, staleTime: 5 * 60_000 })
}

export function useProducts() {
  return useQuery({
    queryKey: key.products,
    queryFn: shootApi.products,
    // a cut-out takes a few seconds; ask again until none is still cutting
    refetchInterval: (q) => ((q.state.data as Product[] | undefined)?.some((p) => p.state === 'cutting') ? 2500 : false),
  })
}

export function useShootModels() {
  return useQuery({ queryKey: key.models, queryFn: shootApi.models, refetchInterval: (q) => (q.state.data?.some((m) => m.status === 'queued' || m.status === 'generating') ? 3000 : false) })
}

const busy = (items?: MediaItem[]) => (items?.some((m) => m.status === 'queued' || m.status === 'generating') ? 3000 : false)

export function useDrafts() {
  return useQuery({ queryKey: ['product-shoot', 'drafts'], queryFn: shootApi.drafts, refetchInterval: (q) => busy(q.state.data) })
}

export function useLogos() {
  return useQuery({ queryKey: ['product-shoot', 'logos'], queryFn: shootApi.logos, refetchInterval: (q) => busy(q.state.data) })
}

export function useKitPacks(kitId: string | null) {
  return useQuery({ queryKey: ['product-shoot', 'packs', kitId], queryFn: () => shootApi.packs(kitId!), enabled: !!kitId, refetchInterval: (q) => busy(q.state.data) })
}

export function useLooks() {
  return useQuery({ queryKey: key.looks, queryFn: shootApi.looks })
}

/** Any Product Shoot run: afterwards the results folder (and the page's own lists) are asked for again. */
export function useShootRun<A, R>(fn: (a: A) => Promise<R>) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: fn,
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['media', 'list'] })
      qc.invalidateQueries({ queryKey: ['product-shoot'] })
      qc.invalidateQueries({ queryKey: ['jobs'] })
    },
  })
}
