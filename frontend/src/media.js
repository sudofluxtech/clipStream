// Client-side media helpers: validation (fast feedback; the server re-checks)
// and thumbnail capture from a video frame (no server-side processing needed).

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

export function captureThumbnail(file, atSecond = 1) {
  return new Promise((resolve, reject) => {
    const url = URL.createObjectURL(file)
    const video = document.createElement('video')
    const cleanup = () => URL.revokeObjectURL(url)
    const timer = setTimeout(() => {
      cleanup()
      reject(new Error('Timed out reading the video'))
    }, 15000)

    video.preload = 'metadata'
    video.muted = true
    video.playsInline = true
    video.src = url
    video.onloadedmetadata = () => {
      const duration = Number.isFinite(video.duration) ? video.duration : atSecond * 2
      video.currentTime = Math.min(atSecond, duration / 2)
    }
    video.onseeked = () => {
      const scale = Math.min(1, 720 / (video.videoWidth || 720))
      const canvas = document.createElement('canvas')
      canvas.width = Math.round((video.videoWidth || 720) * scale)
      canvas.height = Math.round((video.videoHeight || 1280) * scale)
      canvas.getContext('2d').drawImage(video, 0, 0, canvas.width, canvas.height)
      canvas.toBlob(
        (blob) => {
          clearTimeout(timer)
          cleanup()
          if (blob) resolve({ blob, duration: Number.isFinite(video.duration) ? video.duration : null })
          else reject(new Error('Could not create a thumbnail'))
        },
        'image/jpeg',
        0.8,
      )
    }
    video.onerror = () => {
      clearTimeout(timer)
      cleanup()
      reject(new Error('This browser cannot read the video file'))
    }
  })
}
