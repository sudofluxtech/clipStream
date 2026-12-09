import { Link, Navigate, Route, Routes, useLocation } from 'react-router-dom'
import NavBar from './components/NavBar.jsx'
import { useAuth } from './auth.jsx'
import FeedPage from './pages/FeedPage.jsx'
import LoginPage from './pages/LoginPage.jsx'
import RegisterPage from './pages/RegisterPage.jsx'
import UploadPage from './pages/UploadPage.jsx'
import VideoPage from './pages/VideoPage.jsx'
import ProfilePage from './pages/ProfilePage.jsx'

function RequireAuth({ children }) {
  const { user, loading } = useAuth()
  const location = useLocation()
  if (loading) return <p className="muted center">Loading…</p>
  if (!user) return <Navigate to="/login" replace state={{ from: location.pathname }} />
  return children
}

function NotFound() {
  return (
    <div className="card center">
      <h1>Page not found</h1>
      <Link to="/">Back to the feed</Link>
    </div>
  )
}

export default function App() {
  return (
    <>
      <NavBar />
      <main className="container">
        <Routes>
          <Route path="/" element={<FeedPage />} />
          <Route path="/login" element={<LoginPage />} />
          <Route path="/register" element={<RegisterPage />} />
          <Route
            path="/upload"
            element={
              <RequireAuth>
                <UploadPage />
              </RequireAuth>
            }
          />
          <Route path="/v/:id" element={<VideoPage />} />
          <Route path="/u/:username" element={<ProfilePage />} />
          <Route path="*" element={<NotFound />} />
        </Routes>
      </main>
    </>
  )
}
