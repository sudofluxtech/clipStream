const LABELS = {
  positive: { icon: '😊', text: 'Positive' },
  neutral: { icon: '😐', text: 'Neutral' },
  negative: { icon: '☹️', text: 'Negative' },
  mixed: { icon: '🤔', text: 'Mixed' },
}

// Shows the Azure AI Language result stored with each comment.
export default function SentimentBadge({ sentiment, score }) {
  const label = LABELS[sentiment]
  if (!label) return null
  const confidence = typeof score === 'number' ? ` ${Math.round(score * 100)}%` : ''
  return (
    <span className={`sentiment ${sentiment}`} title="Sentiment detected by Azure AI Language">
      {label.icon} {label.text}
      {confidence}
    </span>
  )
}
