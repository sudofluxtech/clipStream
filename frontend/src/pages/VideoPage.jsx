import { useCallback, useEffect, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { api } from '../api.js'
import { useAuth } from '../auth.jsx'
import LikeButton from '../components/LikeButton.jsx'
import ProcessingStatus from '../components/ProcessingStatus.jsx'
import SentimentBadge from '../components/SentimentBadge.jsx'

function Comments({ video, onCountChange }) {
  const { user } = useAuth()
  const [comments, setComments] = useState([])
  const [next, setNext] = useState(null)
  const [text, setText] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  const load = useCallback(
    async (url) => {
      try {
        const page = await api(url || `/videos/${video.id}/comments/`)
        setComments((current) => (url ? [...current, ...page.results] : page.results))
        setNext(page.next)
      } catch (err) {
        setError(err.message)
      }
    },
    [video.id],
  )

  useEffect(() => {
    load()
  }, [load])

  // The worker adds the sentiment shortly after a comment is posted: check a few times, then stop.
  const pending = comments.some((c) => c.sentiment === 'pending')
  useEffect(() => {
    if (!pending) return undefined
    let checks = 0
    const timer = setInterval(async () => {
      checks += 1
      if (checks >= 10) clearInterval(timer)
      try {
        const page = await api(`/videos/${video.id}/comments/`)
        const latest = new Map(page.results.map((c) => [c.id, c]))
        setComments((current) => current.map((c) => latest.get(c.id) || c))
      } catch {
        /* the next check may succeed */
      }
    }, 3000)
    return () => clearInterval(timer)
  }, [pending, video.id])

  async function submit(event) {
    event.preventDefault()
    if (!text.trim()) return
    setBusy(true)
    setError('')
    try {
      const comment = await api(`/videos/${video.id}/comments/`, { method: 'POST', body: { text: text.trim() } })
      setComments((current) => [comment, ...current])
      onCountChange(1)
      setText('')
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }

  async function remove(id) {
    try {
      await api(`/comments/${id}/`, { method: 'DELETE' })
      setComments((current) => current.filter((c) => c.id !== id))
      onCountChange(-1)
    } catch (err) {
      setError(err.message)
    }
  }

  return (
    <section className="comments">
      <h2>Comments</h2>
      {error && (
        <div className="error" role="alert">
          {error}
        </div>
      )}
      {user ? (
        <form className="comment-form" onSubmit={submit}>
          <input
            value={text}
            onChange={(e) => setText(e.target.value)}
            maxLength={500}
            placeholder="Add a comment…"
            aria-label="Comment"
          />
          <button className="button small" disabled={busy || !text.trim()}>
            Post
          </button>
        </form>
      ) : (
        <p className="muted">
          <Link to="/login">Log in</Link> to comment.
        </p>
      )}
      {comments.length === 0 && <p className="muted">No comments yet.</p>}
      <ul className="comment-list">
        {comments.map((comment) => (
          <li key={comment.id}>
            <div>
              <Link to={`/u/${comment.author}`}>@{comment.author}</Link>{' '}
              <SentimentBadge sentiment={comment.sentiment} score={comment.sentiment_score} />
            </div>
            <p>{comment.text}</p>
            {comment.can_delete && (
              <button type="button" className="link danger" onClick={() => remove(comment.id)}>
                Delete
              </button>
            )}
          </li>
        ))}
      </ul>
      {next && (
        <button className="button secondary" onClick={() => load(next)}>
          More comments
        </button>
      )}
    </section>
  )
}

export default function VideoPage() {
  const { id } = useParams()
  const navigate = useNavigate()
  const [video, setVideo] = useState(null)
  const [error, setError] = useState('')
  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState({ title: '', description: '' })

  useEffect(() => {
    setVideo(null)
    setError('')
    api(`/videos/${id}/`)
      .then(setVideo)
      .catch((err) => setError(err.status === 404 ? 'Video not found.' : err.message))
  }, [id])

  // Asynchronous request-reply: poll until the worker has finished with the video.
  const processing = video?.status === 'processing'
  useEffect(() => {
    if (!processing) return undefined
    const timer = setInterval(() => {
      api(`/videos/${id}/`)
        .then(setVideo)
        .catch(() => {})
    }, 3000)
    return () => clearInterval(timer)
  }, [processing, id])

  async function save(event) {
    event.preventDefault()
    try {
      setVideo(await api(`/videos/${id}/`, { method: 'PATCH', body: draft }))
      setEditing(false)
    } catch (err) {
      setError(err.message)
    }
  }

  async function destroy() {
    if (!window.confirm('Delete this video permanently?')) return
    try {
      await api(`/videos/${id}/`, { method: 'DELETE' })
      navigate(`/u/${video.author}`)
    } catch (err) {
      setError(err.message)
    }
  }

  if (error && !video) return <div className="error">{error}</div>
  if (!video) return <p className="muted center">Loading…</p>

  return (
    <article className="video-page">
      {error && <div className="error">{error}</div>}
      <ProcessingStatus video={video} />
      <video
        className="player"
        src={video.video_url}
        poster={video.thumbnail_url || undefined}
        controls
        autoPlay
        playsInline
      />
      {editing ? (
        <form className="card form" onSubmit={save}>
          <input value={draft.title} onChange={(e) => setDraft({ ...draft, title: e.target.value })} maxLength={100} />
          <textarea
            value={draft.description}
            onChange={(e) => setDraft({ ...draft, description: e.target.value })}
            maxLength={500}
            rows={3}
          />
          <div className="row">
            <button className="button small">Save</button>
            <button type="button" className="button small secondary" onClick={() => setEditing(false)}>
              Cancel
            </button>
          </div>
        </form>
      ) : (
        <div className="card">
          <div className="row spread">
            <h1>{video.title}</h1>
            <LikeButton video={video} onChange={setVideo} />
          </div>
          <p className="muted">
            <Link to={`/u/${video.author}`}>@{video.author}</Link> · {new Date(video.created_at).toLocaleString()}
          </p>
          {video.description && <p>{video.description}</p>}
          {video.is_flagged && (
            <p className="warning">This video was flagged by automated moderation and is only visible to you.</p>
          )}
          {(video.ai_caption || video.tags?.length > 0) && (
            <div className="ai-box" title="Generated by Azure AI Vision from the thumbnail">
              <strong>AI insights</strong>
              {video.ai_caption && <p>“{video.ai_caption}”</p>}
              <div className="tags">
                {video.tags.map((tag) => (
                  <span key={tag} className="tag">
                    #{tag}
                  </span>
                ))}
              </div>
            </div>
          )}
          {video.is_owner && (
            <div className="row">
              <button
                className="button small secondary"
                onClick={() => {
                  setDraft({ title: video.title, description: video.description })
                  setEditing(true)
                }}
              >
                Edit
              </button>
              <button className="button small danger" onClick={destroy}>
                Delete
              </button>
            </div>
          )}
        </div>
      )}
      <Comments
        video={video}
        onCountChange={(delta) => setVideo((v) => ({ ...v, comment_count: v.comment_count + delta }))}
      />
    </article>
  )
}
