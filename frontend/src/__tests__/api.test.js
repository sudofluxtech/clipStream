import { describe, expect, it } from 'vitest'
import { ApiError, extractMessage } from '../api.js'

describe('extractMessage', () => {
  it('uses the DRF detail field', () => {
    expect(extractMessage({ detail: 'Not found.' })).toBe('Not found.')
  })

  it('formats field errors', () => {
    expect(extractMessage({ email: ['An account with this email already exists.'] })).toBe(
      'email: An account with this email already exists.',
    )
  })

  it('omits the non_field_errors label', () => {
    expect(extractMessage({ non_field_errors: ['Bad input.'] })).toBe('Bad input.')
  })
})

describe('ApiError', () => {
  it('falls back to the status code', () => {
    expect(new ApiError(500, null).message).toBe('Request failed (500)')
  })
})
