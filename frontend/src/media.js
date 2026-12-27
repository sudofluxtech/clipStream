// Client-side checks for fast feedback. The API and the worker check everything again.

export const ALLOWED_VIDEO_TYPES = ['video/mp4', 'video/webm', 'video/quicktime']
export const MAX_VIDEO_BYTES = 100 * 1024 * 1024
export const MAX_VIDEO_SECONDS = 180

export function formatBytes(bytes) {
  if (!bytes && bytes !== 0) return ''
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
}

export function validateVideoFile(file) {
  if (!file) return 'Please choose a video file.'
  if (!ALLOWED_VIDEO_TYPES.includes(file.type)) return 'Only MP4, WebM or MOV videos are allowed.'
  if (file.size > MAX_VIDEO_BYTES) return `Video must be ${formatBytes(MAX_VIDEO_BYTES)} or smaller.`
  if (file.size === 0) return 'This file is empty.'
  return null
}

// Reads the duration in the browser for instant feedback. Resolves to null if the
// browser cannot tell; the worker always checks the real file again.
export function readDuration(file) {
  return new Promise((resolve) => {
    const url = URL.createObjectURL(file)
    const video = document.createElement('video')
    const finish = (seconds) => {
      clearTimeout(timer)
      URL.revokeObjectURL(url)
      resolve(Number.isFinite(seconds) ? seconds : null)
    }
    const timer = setTimeout(() => finish(null), 10000)
    video.preload = 'metadata'
    video.onloadedmetadata = () => finish(video.duration)
    video.onerror = () => finish(null)
    video.src = url
  })
}
