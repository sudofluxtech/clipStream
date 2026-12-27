import { useEffect, useRef } from 'react'
import { Link } from 'react-router-dom'
import LikeButton from './LikeButton.jsx'
import ProcessingStatus from './ProcessingStatus.jsx'

// Feed item. Like TikTok, a video plays (muted) when mostly visible and pauses
// when scrolled away; preload="metadata" avoids downloading every video up front.
export default function VideoCard({ video, onChange }) {
  const ref = useRef(null)

  useEffect(() => {
    const element = ref.current
    if (!element || !('IntersectionObserver' in window)) return undefined
    const observer = new IntersectionObserver(
      ([entry]) => {
        if (entry.isIntersecting && entry.intersectionRatio >= 0.6) element.play().catch(() => {})
        else element.pause()
      },
      { threshold: [0, 0.6, 1] },
    )
    observer.observe(element)
    return () => observer.disconnect()
  }, [])

  return (
    <article className="video-card">
      <ProcessingStatus video={video} />
      <video
        ref={ref}
        src={video.video_url}
        poster={video.thumbnail_url || undefined}
        controls
        muted
        loop
        playsInline
        preload="metadata"
      />
      <div className="video-meta">
        <div>
          <Link to={`/v/${video.id}`} className="title">
            {video.title}
          </Link>
          <div className="muted">
            <Link to={`/u/${video.author}`}>@{video.author}</Link> · {new Date(video.created_at).toLocaleDateString()}
          </div>
          {video.tags?.length > 0 && (
            <div className="tags">
              {video.tags.map((tag) => (
                <span key={tag} className="tag">
                  #{tag}
                </span>
              ))}
            </div>
          )}
        </div>
        <div className="actions">
          <LikeButton video={video} onChange={onChange} />
          <Link to={`/v/${video.id}`} className="comment-link" aria-label="Comments">
            💬 {video.comment_count}
          </Link>
        </div>
      </div>
    </article>
  )
}
