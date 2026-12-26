import { useMutation, useQuery, useQueryClient, type QueryClient } from '@tanstack/react-query'
import { comicsApi, type Comic, type ComicCreate, type LineEdit } from '@/lib/comics'
import { qk } from './keys'
import { upsertJob } from './useJobs'

const POLL_MS = 2500
const LIST = ['comics', 'list'] as const
export const comicKey = (id: string) => ['comics', id] as const

export function useComicOptions() {
  return useQuery({ queryKey: ['comics', 'options'], queryFn: comicsApi.options, staleTime: Infinity })
}

export function useComics() {
  return useQuery({
    queryKey: LIST,
    queryFn: comicsApi.list,
    refetchInterval: (q) => (q.state.data?.some((c) => c.status === 'running') ? POLL_MS * 4 : false),
  })
}

export function useComic(id: string | undefined) {
  return useQuery({
    queryKey: comicKey(id ?? ''),
    queryFn: () => comicsApi.get(id!),
    enabled: !!id,
    refetchInterval: (q) => (q.state.data?.status === 'running' ? POLL_MS : false),
  })
}

function put(qc: QueryClient, c: Comic) {
  qc.setQueryData(comicKey(c.id), c)
  qc.invalidateQueries({ queryKey: LIST })
}

export function useCreateComic() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (body: ComicCreate) => comicsApi.create(body),
    onSuccess: (c) => {
      put(qc, c)
      qc.invalidateQueries({ queryKey: qk.jobs })
    },
  })
}

export function useDeleteComic() {
  const qc = useQueryClient()
  return useMutation({ mutationFn: (id: string) => comicsApi.remove(id), onSuccess: () => qc.invalidateQueries({ queryKey: LIST }) })
}

export function useContinueComic(id: string) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: () => comicsApi.continue(id),
    onSuccess: (job) => {
      upsertJob(qc, job)
      qc.invalidateQueries({ queryKey: comicKey(id) })
    },
  })
}

/** Every edit answers with the whole comic, already lettered again. */
export function useComicEdits(id: string) {
  const qc = useQueryClient()
  const onSuccess = (c: Comic) => put(qc, c)
  return {
    details: useMutation({ mutationFn: (b: { title?: string; author?: string }) => comicsApi.patch(id, b), onSuccess }),
    layout: useMutation({ mutationFn: (v: { page: string; layout: string }) => comicsApi.layout(id, v.page, v.layout), onSuccess }),
    lines: useMutation({ mutationFn: (v: { panel: string; lines: LineEdit[] }) => comicsApi.lines(id, v.panel, v.lines), onSuccess }),
    speech: useMutation({ mutationFn: () => comicsApi.speech(id), onSuccess }),
    redraw: useMutation({
      mutationFn: ({ panel, ...body }: { panel: string; scene?: string; change?: string }) => comicsApi.redraw(id, panel, body),
      onSuccess,
    }),
  }
}
