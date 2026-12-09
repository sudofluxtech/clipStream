import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it } from 'vitest'
import { AuthContext } from '../auth.jsx'
import NavBar from '../components/NavBar.jsx'

function renderWithUser(user) {
  const value = { user, loading: false, login: () => {}, register: () => {}, logout: () => {}, setUser: () => {} }
  return render(
    <AuthContext.Provider value={value}>
      <MemoryRouter>
        <NavBar />
      </MemoryRouter>
    </AuthContext.Provider>,
  )
}

describe('NavBar', () => {
  it('shows login and sign-up links to anonymous visitors', () => {
    renderWithUser(null)
    expect(screen.getByText('Log in')).toBeInTheDocument()
    expect(screen.getByText('Sign up')).toBeInTheDocument()
  })

  it('shows upload and profile links to signed-in users', () => {
    renderWithUser({ username: 'alice' })
    expect(screen.getByText('+ Upload')).toBeInTheDocument()
    expect(screen.getByText('@alice')).toBeInTheDocument()
  })
})
