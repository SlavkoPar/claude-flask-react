import { Navbar, Nav, NavDropdown, Container } from 'react-bootstrap'
import { Link, NavLink } from 'react-router-dom'
import { useAuth } from '../context/AuthContext'
import { useTheme } from '../context/ThemeContext'
import { useLang, LANGUAGES } from '../context/LanguageContext'

export default function NavBar({ onToggleSidebar }) {
  const { t, lang, setLang } = useLang()
  const { user, logout, demoLogin } = useAuth()
  const { theme, toggleTheme } = useTheme()

  return (
    <Navbar expand="md" className="mb-3 shadow-sm" data-bs-theme={theme}>
      <Container>
        <Navbar.Brand as={Link} to="/">Knowledge</Navbar.Brand>
        <Navbar.Toggle aria-controls="main-nav" />
        <Navbar.Collapse id="main-nav">
          <Nav className="me-auto">
            {user && <Nav.Link as={NavLink} to="/groups">{t('Groups')}</Nav.Link>}
            <Nav.Link as={NavLink} to="/groups">{t('Questions')}</Nav.Link>
            {user && <Nav.Link as={NavLink} to="/answers">{t('Answers')}</Nav.Link>}
            {user && <Nav.Link as={NavLink} to="/documents">{t('Documents')}</Nav.Link>}
            {user?.is_admin && <Nav.Link as={NavLink} to="/users">{t('Users')}</Nav.Link>}
          </Nav>
          <Nav className="align-items-center gap-2">
            <NavDropdown
              title={LANGUAGES.find(l => l.code === lang)?.label}
              align="end"
              id="language-menu"
              aria-label={t('Language')}
            >
              {LANGUAGES.map(l => (
                <NavDropdown.Item key={l.code} active={l.code === lang} onClick={() => setLang(l.code)}>
                  {l.label}
                </NavDropdown.Item>
              ))}
            </NavDropdown>
            {user === undefined ? null : user ? (
              <NavDropdown title={user.name} align="end" id="user-menu">
                {user.workspace && (
                  <>
                    <NavDropdown.Header>
                      {t('Workspace')}: {user.workspace.name}
                      {' '}({t(user.workspace.role === 'owner' ? 'owner' : 'member')})
                    </NavDropdown.Header>
                    <NavDropdown.Divider />
                  </>
                )}
                <NavDropdown.Item onClick={toggleTheme}>
                  {theme === 'dark' ? t('Light theme') : t('Dark theme')}
                </NavDropdown.Item>
                <NavDropdown.Item onClick={logout}>{t('Sign out')}</NavDropdown.Item>
              </NavDropdown>
            ) : (
              <>
                <Nav.Link as={NavLink} to="/login">{t('Sign in')}</Nav.Link>
                <Nav.Link onClick={demoLogin}>{t('Sign in as Demo user')}</Nav.Link>
              </>
            )}
            {user && (
              <button
                type="button"
                className="hamburger-btn"
                aria-label={t('Search')}
                title={t('Search')}
                onClick={onToggleSidebar}
              >
                <svg
                  xmlns="http://www.w3.org/2000/svg"
                  width="1em"
                  height="1em"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="2"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  aria-hidden="true"
                >
                  <circle cx="11" cy="11" r="7" />
                  <line x1="20" y1="20" x2="16" y2="16" />
                </svg>
              </button>
            )}
          </Nav>
        </Navbar.Collapse>
      </Container>
    </Navbar>
  )
}
