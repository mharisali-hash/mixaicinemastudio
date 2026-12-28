import { useMutation, useQuery, useQueryClient, type QueryClient } from '@tanstack/react-query'
import { musicVideoApi, type MusicVideo, type MusicVideoCreate, type ShotEdit } from '@/lib/musicVideo'
import { qk } from './keys'
import { upsertJob } from './useJobs'

const POLL_MS = 3000
const LIST = ['music-videos', 'list'] as const
export const musicVideoKey = (id: string) => ['music-videos', id] as const

export function useMusicVideoOptions() {
  return useQuery({ queryKey: ['music-videos', 'options'], queryFn: musicVideoApi.options, staleTime: Infinity })
}

export function useMusicVideos() {
  return useQuery({
    queryKey: LIST,
    queryFn: musicVideoApi.list,
    refetchInterval: (q) => (q.state.data?.some((v) => v.status === 'running') ? POLL_MS * 4 : false),
  })
}

export function useMusicVideo(id: string | undefined) {
  return useQuery({
    queryKey: musicVideoKey(id ?? ''),
    queryFn: () => musicVideoApi.get(id!),
    enabled: !!id,
    refetchInterval: (q) => (q.state.data?.status === 'running' ? POLL_MS : false),
  })
}

function put(qc: QueryClient, v: MusicVideo) {
  qc.setQueryData(musicVideoKey(v.id), v)
  qc.invalidateQueries({ queryKey: LIST })
}

export function useCreateMusicVideo() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (body: MusicVideoCreate) => musicVideoApi.create(body),
    onSuccess: (v) => {
      put(qc, v)
      qc.invalidateQueries({ queryKey: qk.jobs })
    },
  })
}

export function useDeleteMusicVideo() {
  const qc = useQueryClient()
  return useMutation({ mutationFn: (id: string) => musicVideoApi.remove(id), onSuccess: () => qc.invalidateQueries({ queryKey: LIST }) })
}

export function useContinueMusicVideo(id: string) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: () => musicVideoApi.continue(id),
    onSuccess: (job) => {
      upsertJob(qc, job)
      qc.invalidateQueries({ queryKey: musicVideoKey(id) })
    },
  })
}

export function useMusicVideoEdits(id: string) {
  const qc = useQueryClient()
  const onSuccess = (v: MusicVideo) => put(qc, v)
  return {
    details: useMutation({ mutationFn: (b: { title?: string; captions?: boolean }) => musicVideoApi.patch(id, b), onSuccess }),
    shot: useMutation({ mutationFn: ({ shot, ...body }: { shot: string } & ShotEdit) => musicVideoApi.shot(id, shot, body), onSuccess }),
  }
}
