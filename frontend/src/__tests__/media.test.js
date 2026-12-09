import { describe, expect, it } from 'vitest'
import { MAX_VIDEO_BYTES, formatBytes, validateVideoFile } from '../media.js'

const fakeFile = (type, size) => ({ name: 'clip', type, size })

describe('validateVideoFile', () => {
  it('accepts an MP4 within the size limit', () => {
    expect(validateVideoFile(fakeFile('video/mp4', 1024))).toBeNull()
  })

  it('rejects unsupported types', () => {
    expect(validateVideoFile(fakeFile('application/pdf', 1024))).toMatch(/MP4, WebM or MOV/)
  })

  it('rejects files over the size limit', () => {
    expect(validateVideoFile(fakeFile('video/webm', MAX_VIDEO_BYTES + 1))).toMatch(/or smaller/)
  })

  it('requires a file', () => {
    expect(validateVideoFile(null)).toMatch(/choose/)
  })
})

describe('formatBytes', () => {
  it('formats megabytes', () => {
    expect(formatBytes(5 * 1024 * 1024)).toBe('5.0 MB')
  })
})
