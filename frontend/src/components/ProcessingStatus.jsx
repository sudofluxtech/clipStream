// Shown to the author while the background worker prepares a video, or if it was rejected.
export default function ProcessingStatus({ video }) {
  if (video.status === 'processing') {
    return (
      <p className="processing" role="status">
        ⏳ Processing… only you can see this video until it is ready.
      </p>
    )
  }
  if (video.status === 'failed') {
    return (
      <p className="error" role="alert">
        This video could not be published. {video.processing_error}
      </p>
    )
  }
  return null
}
