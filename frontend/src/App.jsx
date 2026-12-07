import { useState } from 'react'
import { Routes, Route } from 'react-router-dom'
import NavBar from './components/NavBar'
import ProtectedRoute from './components/ProtectedRoute'
import Users from './pages/Users'
import Workspace from './pages/Workspace'
import Login from './pages/Login'
import VerifyEmail from './pages/VerifyEmail'
import ResetPassword from './pages/ResetPassword'
import Groups from './pages/Groups'
import Group from './components/group/Group'
import Answers from './pages/Answers'
import AnswerForm from './pages/AnswerForm'
import Documents from './pages/Documents'
import DocumentForm from './pages/DocumentForm'
import SideBar from './components/sidebar/SideBar'
import { useLang } from './context/LanguageContext'

function Home() {
  const { t } = useLang()
  const [count, setCount] = useState(0)

  return (
    <>
      <section id="center">
        {/* <div className="hero">
          <img src={heroImg} className="base" width="170" height="179" alt="" />
          <img src={reactLogo} className="framework" alt="React logo" />
          <img src={viteLogo} className="vite" alt="Vite logo" />
        </div> */}
        <div>
          <h1>{t('Get started')}</h1>
          {/* <Chat /> */}
        </div>
        {/* <button
          type="button"
          className="counter"
          onClick={() => setCount((count) => count + 1)}
        >
          Count is {count}
        </button> */}
      </section>

      <section className="kard">

          {/* <svg className="icon" role="presentation" aria-hidden="true">
            <use href="/icons.svg#documentation-icon"></use>
          </svg> */}
          <div className="d-flex gap-4 align-items-start">
            <div className="flex-grow-1">
              <p>{t('home.1')}</p>
              <p>{t('home.3')}</p>
              <p>{t('home.4')}</p>
              <p>{t('home.5')}</p>
              <p>
                {t('home.6')}{' '}
                <a href="https://play.google.com/apps/internaltest/4700947360972122123" target="_blank" rel="noreferrer">
                  https://play.google.com/apps/internaltest/4700947360972122123
                </a>
              </p>
            </div>
            <a className="flex-shrink-0" href="https://play.google.com/apps/internaltest/4700947360972122123" target="_blank" rel="noreferrer">
              <img
                src={`${import.meta.env.BASE_URL}MolerScreenShot.jpg`}
                alt={t('Moler mobile app')}
                width="180"
                height="400"
                style={{ border: '1px solid #ccc', borderRadius: 12 }}
              />
            </a>
          </div>
      </section>


      <section id="next-steps">
      {/* <div id="social">
          <svg className="icon" role="presentation" aria-hidden="true">
            <use href="/icons.svg#social-icon"></use>
          </svg>
          <h2>Connect with us</h2>
          <p>Join the Vite community</p>
          <ul>
            <li>
              <a href="https://github.com/vitejs/vite" target="_blank">
                <svg
                  className="button-icon"
                  role="presentation"
                  aria-hidden="true"
                >
                  <use href="/icons.svg#github-icon"></use>
                </svg>
                GitHub
              </a>
            </li>
            <li>
              <a href="https://chat.vite.dev/" target="_blank">
                <svg
                  className="button-icon"
                  role="presentation"
                  aria-hidden="true"
                >
                  <use href="/icons.svg#discord-icon"></use>
                </svg>
                Discord
              </a>
            </li>
            <li>
              <a href="https://x.com/vite_js" target="_blank">
                <svg
                  className="button-icon"
                  role="presentation"
                  aria-hidden="true"
                >
                  <use href="/icons.svg#x-icon"></use>
                </svg>
                X.com
              </a>
            </li>
            <li>
              <a href="https://bsky.app/profile/vite.dev" target="_blank">
                <svg
                  className="button-icon"
                  role="presentation"
                  aria-hidden="true"
                >
                  <use href="/icons.svg#bluesky-icon"></use>
                </svg>
                Bluesky
              </a>
            </li>
          </ul>
        </div> */}
    </section >

      <div className="ticks"></div>
      <section id="spacer"></section>
    </>
  )
}

function App() {
  const [sidebarOpen, setSidebarOpen] = useState(false)

  return (
    <>
      <NavBar onToggleSidebar={() => setSidebarOpen(o => !o)} />
      <Routes>
        <Route path="/" element={<Home />} />
        <Route path="/login" element={<Login />} />
        <Route path="/verify-email" element={<VerifyEmail />} />
        <Route path="/reset-password" element={<ResetPassword />} />
        <Route path="/groups" element={<ProtectedRoute><Groups /></ProtectedRoute>} />
        <Route path="/groups/add" element={<ProtectedRoute><Group /></ProtectedRoute>} />
        <Route path="/groups/:id/edit" element={<ProtectedRoute><Group /></ProtectedRoute>} />
        <Route path="/answers" element={<ProtectedRoute><Answers /></ProtectedRoute>} />
        <Route path="/answers/add" element={<ProtectedRoute><AnswerForm /></ProtectedRoute>} />
        <Route path="/documents" element={<ProtectedRoute><Documents /></ProtectedRoute>} />
        <Route path="/users" element={<ProtectedRoute><Users /></ProtectedRoute>} />
        <Route path="/workspace" element={<ProtectedRoute><Workspace /></ProtectedRoute>} />
        <Route path="/documents/add" element={<ProtectedRoute><DocumentForm /></ProtectedRoute>} />
      </Routes>
      <SideBar open={sidebarOpen} onClose={() => setSidebarOpen(false)} />
    </>
  )
}

export default App
