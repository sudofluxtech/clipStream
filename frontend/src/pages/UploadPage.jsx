import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { api, uploadToBlob } from '../api.js'
import { MAX_VIDEO_SECONDS, formatBytes, readDuration, validateVideoFile } from '../media.js'

// Upload flow (Valet Key pattern):
//  1. ask the API for a short-lived SAS upload URL
//  2. PUT the video directly to Azure Blob Storage (the API never sees the bytes)
//  3. tell the API the upload finished; a background worker then makes the thumbnail and publishes it
export default function UploadPage() {
  const navigate = useNavigate()
  const [file, setFile] = useState(null)
  const [preview, setPreview] = useState('')
  const [title, setTitle] = useState('')
  const [description, setDescription] = useState('')
  const [progress, setProgress] = useState(0)
  const [status, setStatus] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  useEffect(() => () => preview && URL.revokeObjectURL(preview), [preview])

  function chooseFile(event) {
    const selected = event.target.files?.[0] || null
    setError(selected ? validateVideoFile(selected) || '' : '')
    setFile(selected)
    setPreview(selected ? URL.createObjectURL(selected) : '')
    if (selected && !title) setTitle(selected.name.replace(/\.[^.]+$/, '').slice(0, 100))
  }

  async function handleSubmit(event) {
    event.preventDefault()
    const problem = validateVideoFile(file)
    if (problem) return setError(problem)
    if (!title.trim()) return setError('Please add a title.')

    setBusy(true)
    setError('')
    setProgress(0)
    try {
      setStatus('Reading video…')
      const duration = await readDuration(file)
      if (duration > MAX_VIDEO_SECONDS) {
        throw new Error(`Videos must be ${MAX_VIDEO_SECONDS / 60} minutes or shorter.`)
      }

      setStatus('Requesting secure upload link…')
      const urls = await api('/videos/upload-url/', {
        method: 'POST',
        body: { filename: file.name, content_type: file.type, size_bytes: file.size },
      })

      setStatus('Uploading directly to Azure Blob Storage…')
      await uploadToBlob(urls.video.upload_url, file, file.type, setProgress)

      setStatus('Saving…')
      const video = await api('/videos/', {
        method: 'POST',
        body: {
          title: title.trim(),
          description: description.trim(),
          blob_name: urls.video.blob_name,
        },
      })
      navigate(`/v/${video.id}`)
    } catch (err) {
      setError(err.message)
      setStatus('')
    } finally {
      setBusy(false)
    }
  }

  return (
    <form className="card form" onSubmit={handleSubmit}>
      <h1>Upload a video</h1>
      <p className="muted">MP4, WebM or MOV · up to 100 MB · up to 3 minutes</p>
      {error && (
        <div className="error" role="alert">
          {error}
        </div>
      )}
      <label>
        Video file
        <input type="file" accept="video/mp4,video/webm,video/quicktime" onChange={chooseFile} disabled={busy} />
      </label>
      {file && (
        <p className="muted">
          {file.name} · {formatBytes(file.size)}
        </p>
      )}
      {preview && <video className="preview" src={preview} controls muted playsInline />}
      <label>
        Title
        <input value={title} onChange={(e) => setTitle(e.target.value)} maxLength={100} required disabled={busy} />
      </label>
      <label>
        Description
        <textarea
          value={description}
          onChange={(e) => setDescription(e.target.value)}
          maxLength={500}
          rows={3}
          disabled={busy}
        />
      </label>
      {busy && (
        <div className="progress-wrap" aria-live="polite">
          <div className="muted">{status}</div>
          <progress max="100" value={progress} />
          <span className="muted">{progress}%</span>
        </div>
      )}
      <button className="button" disabled={busy || !file}>
        {busy ? 'Uploading…' : 'Publish'}
      </button>
    </form>
  )
}
