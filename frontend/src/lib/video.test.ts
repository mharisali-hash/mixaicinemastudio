import { describe, expect, it } from 'vitest'
import { DEFAULT_VIDEO_FORM, speechHint, videoBlockedReason, videoPayload } from './video'
import type { ModelInfo } from './types'

describe('speechHint', () => {
  it('warns about quoted lines the video model cannot pronounce', () => {
    expect(speechHint('She smiles and says "سمندر خاموش ہے"')).toMatch(/Urdu or Hindi/)
    expect(speechHint('He whispers “आज समंदर शांत है”')).toMatch(/Character Studio/)
  })

  it('stays quiet for English lines and unquoted script', () => {
    expect(speechHint('She says "We should go home now."')).toBeNull()
    expect(speechHint('A sign reads سمندر in the distance')).toBeNull()
    expect(speechHint('Waves at dawn')).toBeNull()
  })
})

describe('audio for lip sync', () => {
  const model = (id: string, capabilities: ModelInfo['capabilities']) =>
    ({ id, label: id === 'minimax_h3' ? 'MiniMax H3' : 'LTX-2.3', type: 'video', capabilities, available: true, max_duration_s: 15 }) as ModelInfo
  const h3 = model('minimax_h3', ['t2v', 'i2v', 'flf', 'audio', 'audio_in'])
  const ltx = model('ltx23_distilled', ['t2v', 'i2v', 'flf', 'audio'])
  const form = { ...DEFAULT_VIDEO_FORM, prompt: 'He talks to camera', imageId: 'pic', audioId: 'voice' }

  it('sends the audio only to a model that follows it', () => {
    expect(videoPayload(form, h3).audio_id).toBe('voice')
    expect(videoPayload(form, ltx).audio_id).toBeUndefined()
  })

  it('says why a model cannot take the audio', () => {
    expect(videoBlockedReason(ltx, true, false, true)).toMatch(/can't follow a sound file/)
    expect(videoBlockedReason(h3, true, false, true)).toBeNull()
  })
})
