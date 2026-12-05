# React + Vite

This template provides a minimal setup to get React working in Vite with HMR and some Oxlint rules.

Currently, two official plugins are available:

- [@vitejs/plugin-react](https://github.com/vitejs/vite-plugin-react/blob/main/packages/plugin-react) uses [Oxc](https://oxc.rs)
- [@vitejs/plugin-react-swc](https://github.com/vitejs/vite-plugin-react/blob/main/packages/plugin-react-swc) uses [SWC](https://swc.rs/)

## Language selection (Srpski / English / Español)

The header has a language dropdown. The choice is stored in the browser
(`localStorage`, key `knowledge.lang`); the default is Srpski.

- `src/context/LanguageContext.jsx` provides `useLang()`, which returns
  `{ lang, setLang, t }`, and the `LANGUAGES` list shown in the dropdown.
- Components wrap every visible text in `t('English text')`. The English text
  is the lookup key, so a text with no translation is shown in English.
  Placeholders are filled from the second argument:
  `t('Answer {n} of {total}', { n, total })`.
- `src/i18n/sr.js` (Serbian, latinica) and `src/i18n/es.js` (Spanish) hold the
  translations, including the
  error messages the backend returns. `src/i18n/en.js` holds only the texts
  that use a symbolic key (`home.1` … `home.5`).
- Error messages are translated where they are displayed, with `t(error)`.
- The sidebar sends the selected language (`lang: 'sr' | 'en' | 'es'`) to
  `/api/chat` and `/api/questions/from-filter`, and Claude answers in that
  language (`ANSWER_LANGUAGES` in `backend/database/claude_client.py`).

To add a language: create `src/i18n/<code>.js`, register it in `DICTIONARIES`
and `LANGUAGES` in `LanguageContext.jsx`, and add it to `ANSWER_LANGUAGES` on
the backend.

Group names, questions, answers and document contents are user data and are
not translated.

## Sign-in pages

Sign-in is by email and password; the API is described in
`backend/README.md` ("Accounts and sign-in").

- `src/pages/Login.jsx` (`/login`) has three modes: sign in, create an
  account, and "Forgot password?" (emails a reset link). It also has the
  demo-user button, and offers to resend the confirmation link when sign-in
  is refused because the address is not confirmed.
- `src/pages/VerifyEmail.jsx` (`/verify-email?token=…`) is opened from the
  confirmation email; it confirms the address and signs the user in.
- `src/pages/ResetPassword.jsx` (`/reset-password?token=…`) is opened from
  the reset email; it sets the new password and signs the user in.
- `src/context/AuthContext.jsx` provides `useAuth()` with `user`, `login`,
  `register`, `logout`, `demoLogin`, `verifyEmail`, `resendVerification`,
  `forgotPassword` and `resetPassword`. The browser stays signed in through
  the session cookie; the token in the sign-in response is for other clients.

### Emails

The confirmation and reset emails are sent by the backend over SMTP
(`backend/mailer.py`; settings `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`,
`SMTP_PASSWORD`, `SMTP_FROM` in `backend/.env`). They are written in the
language selected in the header, which the pages send as `lang`.

- When SMTP is not configured, creating an account signs the user in at once,
  with no confirmation step, and "Forgot password?" shows
  "Email sending is not set up on this server".
- Render's free plan blocks outgoing SMTP. With the SMTP settings present
  there, creating an account fails with "Could not send the email"; sending
  from Render needs a paid instance.
- The links in the emails point to this app (`FRONTEND_URL` on the backend),
  so `FRONTEND_URL` must be the address users open in the browser.

### Other apps (mobile)

Another app signs in through the same API and keeps the `token` from the
response instead of the cookie; see "Signing in from another app (mobile)" in
`backend/README.md`. The links in the emails still open this web app.

## React Compiler

The React Compiler is not enabled on this template because of its impact on dev & build performances. To add it, see [this documentation](https://react.dev/learn/react-compiler/installation).

## Expanding the Oxlint configuration

If you are developing a production application, we recommend using TypeScript with type-aware lint rules enabled. Check out the [TS template](https://github.com/vitejs/vite/tree/main/packages/create-vite/template-react-ts) for information on how to integrate TypeScript and Oxlint's TypeScript related rules in your project.

just