import { Link, NavLink, useNavigate } from 'react-router-dom'
import { useAuth } from '../auth.jsx'

export default function NavBar() {
  const { user, logout } = useAuth()
  const navigate = useNavigate()

  function handleLogout() {
    logout()
    navigate('/')
  }

  return (
    <header className="navbar">
      <Link to="/" className="brand">
        ▶ ClipStream
      </Link>
      <nav>
        <NavLink to="/" end>
          Feed
        </NavLink>
        {user ? (
          <>
            <NavLink to="/upload" className="button small">
              + Upload
            </NavLink>
            <NavLink to={`/u/${user.username}`}>@{user.username}</NavLink>
            <button type="button" className="link" onClick={handleLogout}>
              Log out
            </button>
          </>
        ) : (
          <>
            <NavLink to="/login">Log in</NavLink>
            <NavLink to="/register" className="button small">
              Sign up
            </NavLink>
          </>
        )}
      </nav>
    </header>
  )
}
