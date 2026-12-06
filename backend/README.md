# Knowledge: Flask API

The backend of the Knowledge app: a company uploads documents, maintains
groups, questions and answers, and asks questions that are answered from the
uploaded documents by vector search and Claude. The React app is in
`../frontend` (see its README).

## Run locally

```
cd backend
python -m venv .venv
.venv\Scriptsctivate        # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
python app.py
```

The API listens on `http://localhost:5000`. Start the React app separately
(`yarn dev` in `../frontend`, at `http://localhost:5173`).

Sign in with the demo user (the "Sign in as Demo user" button), or create an
account.

## Settings

Settings are environment variables, read locally from `backend/.env` (not
committed) and on Render from the service's environment.

| Variable | Meaning |
| --- | --- |
| `ANTHROPIC_API_KEY` | key from console.anthropic.com; required for Claude's answers and for reading scanned PDFs |
| `MODEL` | Claude model; default `claude-fable-5-2` |
| `SECRET_KEY` | signs the session cookie, login tokens and emailed links; changing it signs everyone out |
| `FRONTEND_URL` | address of the React app; default `http://localhost:5173`. Used for CORS and for the links in emails |
| `FLASK_ENV` | `production` on Render, which makes the session cookie work across the two `onrender.com` sites |
| `DATABASE_URL` | PostgreSQL connection string; empty means the SQLite file `my.db` (see Database) |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM` | email sending (see Sending email) |
| `MOBILE_APP_ORIGINS` | extra browser origins allowed to call the API (see CORS note) |
| `ANSWER_LANGUAGE` | language of Claude's answers when the client sends none; default Serbian (latinica) |

`ANTHROPIC_API_KEY` is read only by the backend. The React app never sees it;
never put it in a variable prefixed with `VITE_`, since those are bundled into
the browser code.

## What the API does

All routes are under `/api` and, apart from sign-in, need a signed-in user.

- **Groups** (`/api/groups`): a tree of groups; questions and documents
  belong to a group.
- **Questions** (`/api/questions`) and **answers** (`/api/answers`): the
  maintained questions and answers, and which answers are assigned to which
  question.
- **Documents** (`/api/documents`): upload of PDF and text files. The text is
  extracted on the server; a scanned PDF is read by Claude.
- **Search** (`/api/questions/search`, `/api/documents/search`,
  `/api/questions/ask`, `/api/questions/from-filter`,
  `/api/questions/<id>/candidate-answers`): what the search sidebar uses.
- **Chat** (`/api/chat`): Claude answers a question from a document.
- **Accounts** (`/api/auth/...`): see Accounts and sign-in.

Errors are always JSON: `{"error": "..."}`.

## Data loaded at first start

With an empty database the app creates:

- the demo user;
- the groups in `database/import/groups.json` (child groups nested under
  `"children"`, or listed with `"parent_id"`);
- the documents named in `SEED_DOCUMENT_FILES` in `database/db.py`, read
  from `database/import/`.

The demo user and the groups are created only while their table is empty.
The documents are checked one by one at every start: a file in
`SEED_DOCUMENT_FILES` that is not a document yet (compared by file name) is
loaded, so a file added to the list later also arrives in a database that
already has documents. A seed document deleted in the app therefore comes
back at the next start; remove it from the list to keep it out.

## Deploy on Render

`../render.yaml` is a Render Blueprint with three parts: this API
(`claude-flask-react-api`), the React static site (`claude-flask-react-1`) and
the PostgreSQL database (`claude-flask-react-db`), all in Frankfurt.

1. In Render choose New > Blueprint and select the repository, or sync the
   existing Blueprint after a change to `render.yaml`.
2. Enter the values Render asks for: `ANTHROPIC_API_KEY`, and the `SMTP_*`
   values if email should be sent.
3. Later pushes to `main` deploy automatically.

### Creating the PostgreSQL database on Render

The database is created by Render, not with SQL; the app creates its tables
at its first start.

Through the Blueprint (the usual way):

1. Push `render.yaml` to `main`.
2. In the Render dashboard open Blueprints, select the Blueprint and click
   Manual Sync.
3. Approve the changes Render lists: the new database
   `claude-flask-react-db` and the `DATABASE_URL` variable on the API.
4. Wait until the database is Available and the API has redeployed.

By hand, if the Blueprint is not used:

1. New > Postgres; name `claude-flask-react-db`, region Frankfurt (the same
   as the API), plan Free.
2. When it is Available, copy its Internal Database URL.
3. On the `claude-flask-react-api` service, under Environment, set
   `DATABASE_URL` to that value and save.

Use the internal URL: it works only between Render services in the same
region and is faster than the external one.

To check: sign in as the demo user and confirm the groups and seed documents
are there, create a group, deploy the API again, and confirm the group is
still there.

### Limits of the free plans

- The API sleeps after about 15 minutes without requests; the next request
  takes up to a minute.
- The free PostgreSQL database is deleted 30 days after it is created unless
  it is upgraded, has no backups, and only one is allowed per workspace.
- Outgoing SMTP is blocked, so emails cannot be sent (see Sending email).
- Memory is 512 MB, which is too little for search (see below).

### Known problem: search answers 502 on the free plan

The first search (`/api/questions/search`, `/api/documents/search` and the
other sidebar requests) loads the embedding model. With PyTorch that takes
the process from about 80 MB to about 490 MB, the free instance has 512 MB,
and Render stops the process; the browser sees `502 Bad Gateway`. Sign-in and
the lists are not affected, because they do not load the model. Render shows
"Ran out of memory" in the service's events when this is the cause.

Two ways to fix it, neither done yet:

- replace `sentence-transformers` (PyTorch) with `fastembed`, which runs the
  same `all-MiniLM-L6-v2` model with far less memory;
- move the API to a paid instance with more memory (which also allows SMTP).

## Database

The app uses PostgreSQL when the `DATABASE_URL` environment variable is set,
and otherwise the SQLite file `backend/my.db`.

- **Locally:** leave `DATABASE_URL` empty to keep using `my.db`. To try
  PostgreSQL locally, set it to a connection string such as
  `postgresql://user:password@localhost:5432/knowledge`.
- **On Render:** `render.yaml` declares the database `claude-flask-react-db`
  and passes its connection string to the API as `DATABASE_URL`, so users,
  groups, questions, answers and documents survive deploys and restarts.
- **Tables** are created at startup (`init_db()` in `database/db.py`) in
  either database; an empty database also gets the demo user, the groups from
  `database/import/groups.json` and the seed documents.
- **Queries** in `database/db.py` are written once, in SQLite form;
  `database/pg.py` converts each statement for PostgreSQL (placeholders,
  `datetime('now')`, auto-increment ids, case-insensitive `LIKE`).
- **Search indexes** (`database/faiss_*.index`) are files, not database rows.
  When they are missing (after a deploy on Render) they are rebuilt from the
  rows on the first search.
- Nothing copies data from `my.db` into PostgreSQL; the PostgreSQL database
  starts with the seed data only.

## Accounts and sign-in

Sign-in is by email and password (Google sign-in was removed). All routes take
and return JSON.

| Route | Body | Result |
| --- | --- | --- |
| `POST /api/auth/register` | `name`, `email`, `password` (8+ characters), `lang`; optionally `workspace_name` and `members` (see Workspaces) | `201 {"verification_required": true, "email"}`; a confirmation link is emailed |
| `POST /api/auth/verify-email` | `token` (from the emailed link), `lang` | confirms the address and signs in; emails the invitations to the workspace's members |
| `POST /api/auth/resend-verification` | `email`, `lang` | `{"ok": true}`; sends the confirmation link again |
| `POST /api/auth/login` | `email`, `password` | signs in; `403` with `verification_required` if the address is not confirmed |
| `POST /api/auth/forgot-password` | `email`, `lang` | `{"ok": true}`; emails a reset link if the account exists |
| `POST /api/auth/reset-password` | `token` (from the emailed link), `password` | sets the password and signs in |
| `POST /api/auth/demo-login` | none | signs in as the demo user |
| `GET /api/auth/me` | none | `{"user": {...}}`, or `401` |
| `POST /api/auth/logout` | none | clears the session cookie |

"Signs in" means the response is
`{"user": {"id", "name", "email", "workspace"}, "token": "...", "token_expires_in": 2592000}`
and the session cookie is set. `workspace` is
`{"id", "name", "role": "owner" | "member"}`, or `null` for a user without one.

- The confirmation link is valid for 24 hours; the reset link for 1 hour and
  works once. Both open pages of the React app (`/verify-email`,
  `/reset-password` under `FRONTEND_URL`).
- `lang` (`sr`, `en` or `es`) selects the language of the email; default `sr`.
- Accounts that existed before email confirmation was added, and the demo
  user, count as confirmed.
- `register`, `resend-verification` and `forgot-password` do not reveal
  whether an email address has an account.

### Workspaces

A user can create a workspace while signing up, and list its members:

```
POST /api/auth/register
{"name": "...", "email": "...", "password": "...", "lang": "sr",
 "workspace_name": "Voćari",
 "members": [{"name": "Mika", "email": "mika@example.com"}]}
```

- The new user becomes the workspace's **owner**. Sign-up is the only place a
  workspace is created, and a user owns at most one.
- A **member** is a name and an email address (at most 20 per workspace). The
  person joins when they create an account with that address; if they already
  have an account, they are in the workspace at once.
- **A member cannot create a workspace:** a sign-up that sends
  `workspace_name` from an address listed as a member answers `403`
  "A workspace member cannot create a workspace". Without `workspace_name`
  the same sign-up succeeds and the user joins the workspace that lists them.
- An address can be in one workspace only. Listing a member who is already in
  another one (as member or owner) answers `409`; the response's `detail`
  names the address. Other member errors (`400`): missing name, invalid
  email, the same address twice.
- When email is set up, each member without an account gets an invitation
  with a link to the sign-in page, sent when the owner confirms their own
  address. Without email nobody is notified; tell the members yourself.
- `GET /api/workspace` returns the signed-in user's workspace:
  `{"workspace": {"id", "name", "role", "owner": {"name", "email"},
  "members": [{"name", "email", "joined"}]}}`, or `{"workspace": null}`.

Tables: `workspaces` (`name`, `owner_id`) and `workspace_members`
(`workspace_id`, `name`, `email`, `user_id`, empty until the member has an
account).

A workspace does not yet limit what its users see: groups, questions, answers
and documents are still shared by all users of the app. Members cannot be
added or removed after sign-up.

### Signing in from another app (mobile)

A client that cannot use the session cookie keeps the `token` from the
sign-in response and sends it on every request:

```
Authorization: Bearer <token>
```

A token is valid for 30 days. Changing the password, or changing `SECRET_KEY`,
invalidates every token issued before; logout does not.

### Sending email

Email is sent by `mailer.py` over SMTP, configured with environment variables:

| Variable | Meaning |
| --- | --- |
| `SMTP_HOST` | SMTP server, e.g. `smtp.gmail.com` |
| `SMTP_PORT` | default 587; port 465 uses SSL, other ports STARTTLS |
| `SMTP_USER`, `SMTP_PASSWORD` | login (for Gmail, an app password) |
| `SMTP_FROM` | sender address (`MAIL_FROM` is accepted as another name) |

If `SMTP_HOST` or the sender address is missing, email is off: `register`
signs the user in at once without confirmation, and `forgot-password` answers
`503`.

Render's free plan blocks outgoing SMTP (ports 25, 465, 587), so sending from
Render needs a paid instance; on the free plan every send fails and
`register` answers `502`.

## CORS note

The API accepts browser requests from `FRONTEND_URL` only. A hybrid mobile app
whose web view has its own origin is added with `MOBILE_APP_ORIGINS`, a
comma-separated list, e.g. `capacitor://localhost,http://localhost`. A native
mobile app is not subject to CORS and needs no entry.
