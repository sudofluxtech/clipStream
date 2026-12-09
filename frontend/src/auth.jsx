import { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react'
import { api, getTokens, setTokens } from './api.js'

export const AuthContext = createContext(null)

export function AuthProvider({ children }) {
  const [user, setUser] = useState(null)
  const [loading, setLoading] = useState(true)

  const loadMe = useCallback(async () => {
    if (!getTokens()) {
      setUser(null)
      return null
    }
    try {
      const me = await api('/auth/me/')
      setUser(me)
      return me
    } catch {
      setTokens(null)
      setUser(null)
      return null
    }
  }, [])

  useEffect(() => {
    loadMe().finally(() => setLoading(false))
    const onLogout = () => setUser(null)
    window.addEventListener('auth:logout', onLogout)
    return () => window.removeEventListener('auth:logout', onLogout)
  }, [loadMe])

  const login = useCallback(
    async (username, password) => {
      const tokens = await api('/auth/token/', { method: 'POST', body: { username, password }, auth: false })
      setTokens(tokens)
      return loadMe()
    },
    [loadMe],
  )

  const register = useCallback(
    async (username, email, password) => {
      await api('/auth/register/', { method: 'POST', body: { username, email, password }, auth: false })
      return login(username, password)
    },
    [login],
  )

  const logout = useCallback(() => {
    setTokens(null)
    setUser(null)
  }, [])

  const value = useMemo(
    () => ({ user, loading, login, register, logout, setUser }),
    [user, loading, login, register, logout],
  )
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
}

export function useAuth() {
  const context = useContext(AuthContext)
  if (!context) throw new Error('useAuth must be used inside <AuthProvider>')
  return context
}
