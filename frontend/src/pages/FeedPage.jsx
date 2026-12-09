import { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { api } from '../api.js'
import { useAuth } from '../auth.jsx'
import VideoCard from '../components/VideoCard.jsx'

export default function FeedPage() {
  const { user } = useAuth()
  const [videos, setVideos] = useState([])
  const [next, setNext] = useState(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  const load = useCallback(async (url) => {
    setLoading(true)
    setError('')
    try {
      const page = await api(url || '/videos/')
      setVideos((current) => (url ? [...current, ...page.results] : page.results))
      setNext(page.next)
    } catch (err) {
      setError(err.message)
    } finally {
      setLoading(false)
    }
  }, [])

  // Reload when the signed-in user changes so "liked_by_me" is correct.
  useEffect(() => {
    load()
  }, [load, user?.id])

  const updateVideo = (updated) => setVideos((list) => list.map((v) => (v.id === updated.id ? updated : v)))

  return (
    <section className="feed">
      {error && (
        <div className="error" role="alert">
          {error} <button onClick={() => load()}>Retry</button>
        </div>
      )}
      {!loading && !error && videos.length === 0 && (
        <div className="card center">
          <h2>No videos yet</h2>
          <p className="muted">Be the first to share a clip.</p>
          <Link to={user ? '/upload' : '/register'} className="button">
            {user ? 'Upload a video' : 'Create an account'}
          </Link>
        </div>
      )}
      {videos.map((video) => (
        <VideoCard key={video.id} video={video} onChange={updateVideo} />
      ))}
      {loading && <p className="muted center">Loading…</p>}
      {!loading && next && (
        <button className="button secondary block" onClick={() => load(next)}>
          Load more
        </button>
      )}
    </section>
  )
}
