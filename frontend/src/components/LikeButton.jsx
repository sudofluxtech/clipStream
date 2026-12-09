import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { api } from '../api.js'
import { useAuth } from '../auth.jsx'

// Optimistic UI: update immediately, then reconcile with the server's count.
export default function LikeButton({ video, onChange }) {
  const { user } = useAuth()
  const navigate = useNavigate()
  const [busy, setBusy] = useState(false)

  async function toggle() {
    if (!user) {
      navigate('/login')
      return
    }
    if (busy) return
    setBusy(true)
    const liked = !video.liked_by_me
    onChange({ ...video, liked_by_me: liked, like_count: video.like_count + (liked ? 1 : -1) })
    try {
      const result = await api(`/videos/${video.id}/like/`, { method: liked ? 'POST' : 'DELETE' })
      onChange({ ...video, liked_by_me: result.liked, like_count: result.like_count })
    } catch {
      onChange(video) // roll back
    } finally {
      setBusy(false)
    }
  }

  return (
    <button
      type="button"
      className={`like ${video.liked_by_me ? 'liked' : ''}`}
      onClick={toggle}
      disabled={busy}
      aria-pressed={video.liked_by_me}
      aria-label={video.liked_by_me ? 'Unlike' : 'Like'}
    >
      {video.liked_by_me ? '♥' : '♡'} {video.like_count}
    </button>
  )
}
