import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import ProcessingStatus from '../components/ProcessingStatus.jsx'

describe('ProcessingStatus', () => {
  it('tells the author that a video is being processed', () => {
    render(<ProcessingStatus video={{ status: 'processing' }} />)
    expect(screen.getByRole('status')).toHaveTextContent('Processing')
  })

  it('explains why a video was rejected', () => {
    render(<ProcessingStatus video={{ status: 'failed', processing_error: 'The file has no video track.' }} />)
    expect(screen.getByRole('alert')).toHaveTextContent('no video track')
  })

  it('shows nothing for a published video', () => {
    const { container } = render(<ProcessingStatus video={{ status: 'ready' }} />)
    expect(container).toBeEmptyDOMElement()
  })
})
