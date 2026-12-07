# Knowledge: React app

The browser side of the Knowledge app, built with React and Vite. It talks to
the Flask API in `../backend` (see its README for the API, the database, email
and deployment).

## Run locally

```
cd frontend
yarn
yarn dev
```

The app opens at `http://localhost:5173` and expects the API at
`http://localhost:5000`. To use another API address, set `VITE_SERVER_URL`
before `yarn dev` or `yarn build`; the value is fixed into the built files.

`yarn build` writes the site to `dist/`, which is what Render publishes.
`yarn lint` runs Oxlint.

## Pages

- **Home** (`/`): a short description of the app.
- **Groups** (`/groups`): the tree of groups with their questions; a
  question's assigned answers are edited here.
- **Answers** (`/answers`) and **Documents** (`/documents`): lists with add,
  edit and delete; documents are uploaded as PDF or text files.
- **Users** (`/users`): the list of all accounts with their workspace, for
  administrators only (`user.is_admin`; see "Administrators" in
  `backend/README.md`). The menu entry is shown only to them.
- **Workspace** (`/workspace`, opened from the first line of the user menu,
  which reads "Create a workspace" for a user without one): the workspace's
  owner and members. A user in no workspace creates one here (name and
  members, `POST /api/workspace`). The owner edits the list here
  (add, remove, rename; "joined" or "invited" per member) and saves it with
  **Save** (`PUT /api/workspace/members`); a member sees it read-only.
- **Clean database…** (in the user menu, administrators only): after a
  confirmation it calls `POST /api/admin/clean_db`, which deletes the
  questions, answers, documents and groups of every user, removes the
  accounts except the demo user and the administrators, and imports the
  starting data again, then reloads the page.
- **Search** (the magnifier in the header): opens the right-hand sidebar,
  where a typed question is first matched against the saved questions and
  their answers; only when there is no saved answer does Claude answer from
  the documents, and that answer is saved (see Search sidebar).

Everything except Home and the sign-in pages needs a signed-in user.

## Search sidebar

`src/components/sidebar/SideBar.jsx`. What happens with the typed text:

1. One second after typing stops, the text is sent to
   `/api/questions/search` and the matching saved questions are listed under
   the box. The match is by meaning, so a listed question need not contain
   the typed words.
2. Choosing a question shows its candidate answers one at a time, with
   **Fixed** and **Not Fixed** buttons and the related document. **Ask
   Claude** next to them is for when none of the offered answers fits (it
   does step 5).
3. If no saved question matches but a document does, the typed text is saved
   as a new question (`/api/questions/from-filter`) and its answers are shown.
4. **Ask** saves the text as a question exactly as typed
   (`/api/questions/ask`) and looks for answers.
5. If a question has no candidate answers, Claude answers it from the
   closest documents (`/api/questions/<id>/claude-answer`). An answer found
   in a document is saved, so it is then shown like any saved answer and the
   same question costs nothing the next time. An answer from Claude's general
   knowledge is shown as "Claude's answer" and not saved.
6. A question asked here starts in the group "Uncategorized". When a
   document answers it, it moves to that document's group, where the Groups
   page then lists it.

Under the box the sidebar shows what the Claude calls of the current search
cost, in dollars and tokens, summed from the `usage` the API returns for
steps 3 and 5. Nothing is shown when Claude was not called.

The search box is `src/components/common/AsyncAutocomplete.jsx` (Tom Select),
also used for the "Filter by name" boxes on the Answers page and in the answer
picker. It lists exactly what the server returned for the current text, in the
server's order: Tom Select's own filtering by the typed text is switched off
(`score`), because it would hide matches found by meaning, and the previous
results are cleared on each new search.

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
  `/api/questions/<id>/claude-answer` and `/api/questions/from-filter`, and Claude answers in that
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
- In "create an account" mode, ticking **Create a workspace** adds the
  workspace name and a list of members (name and email, with "Add member"
  and a remove button per row; empty rows are ignored). Someone who was
  listed as a member signs up without ticking it and joins that workspace;
  if they tick it, the API refuses ("A workspace member cannot create a
  workspace"). The rules are in `backend/README.md` ("Workspaces").
- The user menu in the header shows the workspace name and the user's role
  (owner or member), from `user.workspace`; the line opens the Workspace
  page, where the owner changes the members later.
- `src/pages/VerifyEmail.jsx` (`/verify-email?token=…`) is opened from the
  confirmation email; it confirms the address and signs the user in.
- `src/pages/ResetPassword.jsx` (`/reset-password?token=…`) is opened from
  the reset email; it sets the new password and signs the user in.
- `src/context/AuthContext.jsx` provides `useAuth()` with `user`, `login`,
  `register`, `logout`, `demoLogin`, `verifyEmail`, `resendVerification`,
  `forgotPassword` and `resetPassword`. The browser stays signed in through
  the session cookie; the token in the sign-in response is for other clients.

### Emails

The confirmation and reset emails, and the invitations to a new workspace's
members, are sent by the backend over SMTP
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