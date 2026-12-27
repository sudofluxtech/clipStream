import { useEffect, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { api } from '../api.js'
import { useAuth } from '../auth.jsx'

export default function ProfilePage() {
  const { username } = useParams()
  const { user, setUser } = useAuth()
  const [profile, setProfile] = useState(null)
  const [videos, setVideos] = useState([])
  const [next, setNext] = useState(null)
  const [error, setError] = useState('')
  const [editing, setEditing] = useState(false)
  const [bio, setBio] = useState('')
  const isMe = user?.username === username

  useEffect(() => {
    setProfile(null)
    setError('')
    Promise.all([api(`/users/${encodeURIComponent(username)}/`), api(`/videos/?author=${encodeURIComponent(username)}`)])
      .then(([profileData, page]) => {
        setProfile(profileData)
        setVideos(page.results)
        setNext(page.next)
      })
      .catch((err) => setError(err.status === 404 ? 'User not found.' : err.message))
  }, [username])

  async function loadMore() {
    const page = await api(next)
    setVideos((current) => [...current, ...page.results])
    setNext(page.next)
  }

  async function saveBio(event) {
    event.preventDefault()
    try {
      const me = await api('/auth/me/', { method: 'PATCH', body: { bio } })
      setUser(me)
      setProfile((p) => ({ ...p, bio: me.bio }))
      setEditing(false)
    } catch (err) {
      setError(err.message)
    }
  }

  if (error) return <div className="error">{error}</div>
  if (!profile) return <p className="muted center">Loading…</p>

  return (
    <section>
      <div className="card profile">
        <div className="avatar" aria-hidden="true">
          {profile.username[0].toUpperCase()}
        </div>
        <div className="grow">
          <h1>@{profile.username}</h1>
          {editing ? (
            <form className="row" onSubmit={saveBio}>
              <input value={bio} onChange={(e) => setBio(e.target.value)} maxLength={300} aria-label="Bio" />
              <button className="button small">Save</button>
            </form>
          ) : (
            <p>{profile.bio || <span className="muted">No bio yet.</span>}</p>
          )}
          <p className="muted">
            {profile.video_count} videos · {profile.total_likes} likes · joined{' '}
            {new Date(profile.date_joined).toLocaleDateString()}
          </p>
          {isMe && !editing && (
            <button
              className="button small secondary"
              onClick={() => {
                setBio(profile.bio)
                setEditing(true)
              }}
            >
              Edit bio
            </button>
          )}
        </div>
      </div>
      <div className="grid">
        {videos.map((video) => (
          <Link key={video.id} to={`/v/${video.id}`} className="tile">
            {video.thumbnail_url ? (
              <img src={video.thumbnail_url} alt={video.title} loading="lazy" />
            ) : (
              <div className="tile-placeholder">▶</div>
            )}
            <span className="tile-caption">
              {video.is_flagged || video.status === 'failed' ? '⚠ ' : ''}
              {video.status === 'processing' ? '⏳ ' : ''}
              {video.title} · ♥ {video.like_count}
            </span>
          </Link>
        ))}
      </div>
      {videos.length === 0 && <p className="muted center">No videos yet.</p>}
      {next && (
        <button className="button secondary block" onClick={loadMore}>
          Load more
        </button>
      )}
    </section>
  )
}
