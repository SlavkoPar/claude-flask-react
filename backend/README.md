# Claude + Flask + React Setup

## Backend (Flask)

```
cd backend
python -m venv venv
source venv/bin/activate      # Windows: venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env
```

Edit `.env` and paste your real key from console.anthropic.com:

```
ANTHROPIC_API_KEY=sk-ant-...
```

Run it:

```
python app.py
```

This starts the server at `http://localhost:5000` with two endpoints:

- `POST /api/chat` — returns the full reply as JSON: `{ "reply": "..." }`
- `POST /api/chat/stream` — streams the reply as plain text chunks

Both expect: `{ "messages": [{ "role": "user", "content": "Hello" }] }`

## Frontend (React)

Drop `frontend-src/Chat.jsx` into your React app's `src/` folder, then use it:

```jsx
import Chat from "./Chat";

function App() {
  return <Chat />;
}

export default App;
```

If you don't have a React app yet:

```
npm create vite@latest my-app -- --template react
cd my-app
npm install
```

Then copy `Chat.jsx` into `my-app/src/` and import it in `App.jsx` as above.

Run it:

```
npm run dev
```

## Why the key lives only in the backend

`ANTHROPIC_API_KEY` is read by Flask from `.env` on the server. The React app
never sees it — it only talks to your own `/api/chat` endpoint. This is the
correct pattern; never expose this key in frontend code or env vars prefixed
with `VITE_`/`REACT_APP_`, since those get bundled into the browser bundle.

## Accounts and sign-in

Sign-in is by email and password (Google sign-in was removed). All routes take
and return JSON.

| Route | Body | Result |
| --- | --- | --- |
| `POST /api/auth/register` | `name`, `email`, `password` (8+ characters), `lang` | `201 {"verification_required": true, "email"}`; a confirmation link is emailed |
| `POST /api/auth/verify-email` | `token` (from the emailed link) | confirms the address and signs in |
| `POST /api/auth/resend-verification` | `email`, `lang` | `{"ok": true}`; sends the confirmation link again |
| `POST /api/auth/login` | `email`, `password` | signs in; `403` with `verification_required` if the address is not confirmed |
| `POST /api/auth/forgot-password` | `email`, `lang` | `{"ok": true}`; emails a reset link if the account exists |
| `POST /api/auth/reset-password` | `token` (from the emailed link), `password` | sets the password and signs in |
| `POST /api/auth/demo-login` | none | signs in as the demo user |
| `GET /api/auth/me` | none | `{"user": {...}}`, or `401` |
| `POST /api/auth/logout` | none | clears the session cookie |

"Signs in" means the response is
`{"user": {"id", "name", "email"}, "token": "...", "token_expires_in": 2592000}`
and the session cookie is set.

- The confirmation link is valid for 24 hours; the reset link for 1 hour and
  works once. Both open pages of the React app (`/verify-email`,
  `/reset-password` under `FRONTEND_URL`).
- `lang` (`sr`, `en` or `es`) selects the language of the email; default `sr`.
- Accounts that existed before email confirmation was added, and the demo
  user, count as confirmed.
- `register`, `resend-verification` and `forgot-password` do not reveal
  whether an email address has an account.

### Signing in from another app (mobile)

A client that cannot use the session cookie keeps the `token` from the
sign-in response and sends it on every request:

```
Authorization: Bearer <token>
```

A token is valid for 30 days. Changing the password, or changing `SECRET_KEY`,
invalidates every token issued before; logout does not.

### Sending email

Email is sent by `mailer.py`, configured with environment variables:

| Variable | Meaning |
| --- | --- |
| `MAIL_FROM` | sender address; always required (`SMTP_FROM` is accepted as another name) |
| `BREVO_API_KEY` | send through the Brevo HTTP API; the sender can be a single address confirmed at brevo.com, e.g. a Gmail address (used on Render) |
| `RESEND_API_KEY` | send through the Resend HTTP API; the sender must be on a domain verified at resend.com |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD` | send through SMTP; port 465 uses SSL, other ports STARTTLS (default 587) |

When several are set, the first in the table is used. Render's free plan
blocks outgoing SMTP (ports 25, 465, 587), so on Render use one of the HTTP
APIs; SMTP works locally and on paid Render instances.

If no sender address is set, or none of `BREVO_API_KEY`, `RESEND_API_KEY` and
`SMTP_HOST` is set, email is off: `register` signs the user in at once without
confirmation, and `forgot-password` answers `503`.

## CORS note

The API accepts browser requests from `FRONTEND_URL` only. A hybrid mobile app
whose web view has its own origin is added with `MOBILE_APP_ORIGINS`, a
comma-separated list, e.g. `capacitor://localhost,http://localhost`. A native
mobile app is not subject to CORS and needs no entry.

## Streaming (optional)

To use `/api/chat/stream` from React, read the response body as a stream
instead of `res.json()`:

```js
const res = await fetch(`${BACKEND_URL}/api/chat/stream`, {
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify({ messages: newMessages }),
});

const reader = res.body.getReader();
const decoder = new TextDecoder();
let result = "";

while (true) {
  const { done, value } = await reader.read();
  if (done) break;
  result += decoder.decode(value);
  // update state with `result` as it grows
}
```
