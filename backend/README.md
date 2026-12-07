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

The first search downloads the embedding model (about 470 MB, once, into the
Hugging Face cache in your user folder) and builds the search indexes, so it
takes a minute or more; later searches answer at once. The process then uses
about 825 MB of memory.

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
| `ADMIN_EMAILS` | email addresses of the administrators, comma-separated (see Administrators) |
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
  `/api/questions/<id>/candidate-answers`,
  `/api/questions/<id>/claude-answer`): what the search sidebar uses.
- **Chat** (`/api/chat`): Claude answers a message, optionally from one
  document's file. The search sidebar no longer uses it (it uses
  `claude-answer`); the route is kept for other clients.
- **Accounts** (`/api/auth/...`): see Accounts and sign-in.

Errors are always JSON: `{"error": "..."}`.

### What a search costs

Only the requests that call Claude cost money, and each reports what it
used: `/api/questions/from-filter`, `/api/questions/<id>/claude-answer` and
`/api/chat` add
`"usage": {"model", "input_tokens", "output_tokens", "cost_usd"}` to their
answer (`from-filter` also when it answers `404`, since Claude was still
called). The other search requests use the local embedding model and cost
nothing.

`cost_usd` is tokens times the list price in `PRICES_PER_MILLION_TOKENS` in
`database/claude_client.py` (for `claude-fable-5-2`: $8 per million input
tokens, $40 per million output tokens, as of November 2026). Update the table
when prices or `MODEL` change; for a model not in it, `cost_usd` is `null`.

Measured with the four seed documents: a new question costs about $0.06 to
$0.11 (`from-filter`), and an answer Claude writes from the documents about
$0.04 to $0.06 (`claude-answer`). A question that is already saved, with its
answers, costs nothing.

### Saved questions first, Claude second

The search is built to pay for an answer once:

1. The typed text is first matched against the saved questions
   (`/api/questions/search`); a saved question shows its saved answers
   (`candidate-answers`): the assigned ones, and others whose text is close
   to the question.
2. Only a question with no such answer goes to Claude:
   `POST /api/questions/<id>/claude-answer` (body: `lang`) gives Claude the
   three documents closest to the question and returns
   `{"reply", "saved", "answer_id", "document_id", "group_id", "usage"}`.
3. If a document has the answer (`"saved": true`), the reply is stored as an
   answer and assigned to the question, so the next time it is a normal
   candidate answer, can be marked Fixed or Not Fixed, and costs nothing.
   If no document has it, Claude says so and answers from general knowledge;
   that reply is returned but not stored.
4. The question's group is recognized from the document: a question asked in
   the sidebar starts in "Uncategorized", and when a document answers it
   (here or in `/api/questions/from-filter`) it moves to that document's
   group. A question in any other group is not moved, so a group chosen by
   hand stays. `group_id` in the reply is the question's group after the call.

Matching uses the embedding model
`paraphrase-multilingual-MiniLM-L12-v2` (`database/vector_store.py`), which
handles 50+ languages, Serbian included: a question finds text of the same
meaning in another language, and unrelated text is clearly far away. Its
limit, measured: it puts questions that differ in one word
("kada prskati jabuke" / "kada orezivati jabuke") very close together. That
is why a close saved question is offered in the list and never taken
automatically, why Claude gets three documents and not one, and why the
sidebar has an "Ask Claude" button for when the offered answer does not fit.
The cutoffs (`QUESTION_MATCH_MAX_DISTANCE`, `DOCUMENT_MATCH_MAX_DISTANCE`,
`ANSWER_MATCH_MAX_DISTANCE` in `database/db.py`) were measured for this model;
measure again if the model changes.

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
- Memory is 512 MB, which is far too little for search (see below).

### Known problem: search answers 502 on the free plan

The first search (`/api/questions/search`, `/api/documents/search` and the
other sidebar requests) loads the embedding model. With PyTorch and the
multilingual model that takes the process from about 80 MB to about 825 MB
(1 GB at the peak, measured on Windows), the free instance has 512 MB, and
Render stops the process; the browser sees `502 Bad Gateway`. Sign-in and
the lists are not affected, because they do not load the model. Render shows
"Ran out of memory" in the service's events when this is the cause.

Two ways to fix it, neither done yet:

- move the API to a paid instance with 2 GB of memory (which also allows
  SMTP);
- replace `sentence-transformers` (PyTorch) with a lighter runtime such as
  `fastembed`, if it offers this model; whether that fits in 512 MB has not
  been measured.

The first search after a deploy also downloads the model (about 470 MB) and
embeds every row again, so it takes a minute or more.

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
- **Search indexes** (`database/faiss_<table>.<embedding model>.index`) are
  files, not database rows. When they are missing (after a deploy on Render,
  or after the embedding model was changed) they are rebuilt from the rows on
  the first search. Index files of an earlier model
  (`faiss_documents.index` and the like) are no longer read and can be
  deleted.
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
`{"user": {"id", "name", "email", "workspace", "is_admin"}, "token": "...", "token_expires_in": 2592000}`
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

- The new user becomes the workspace's **owner**. A user owns at most one.
- A signed-in user who is in no workspace can create one later:
  `POST /api/workspace` with `{"name", "members": [{"name", "email"}], "lang"}`
  answers `201` with the workspace (as `GET /api/workspace`), or `409` "You
  are already in a workspace". The checks are the same as at sign-up.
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
- `PUT /api/workspace/members` with `{"members": [{"name", "email"}], "lang"}`
  replaces the list of members, for the owner only (`403` "Only the workspace
  owner can change the members" for anyone else). Members left off the list
  are removed, new ones are added and names are updated; the same checks
  apply as at sign-up, and nothing changes if one fails. A new member without
  an account gets the invitation, if the owner's address is confirmed. The
  answer is the same as for `GET /api/workspace`. A removed member keeps
  their account and can be listed in another workspace.

Tables: `workspaces` (`name`, `owner_id`) and `workspace_members`
(`workspace_id`, `name`, `email`, `user_id`, empty until the member has an
account).

A workspace does not yet limit what its users see: groups, questions, answers
and documents are still shared by all users of the app. The workspace's name
cannot be changed after sign-up.

### Administrators

An administrator is an account whose email address is listed in the
`ADMIN_EMAILS` setting (comma-separated, upper or lower case does not matter):

```
ADMIN_EMAILS=first@example.com,second@example.com
```

- Set it in `backend/.env` locally and in the service's environment on
  Render; the API reads it at start, so restart (or redeploy) after a change.
- The person creates the account in the normal way; nothing is stored in the
  database, so removing the address from the setting removes the right.
- The address must be confirmed. Where email is not set up (as on Render's
  free plan) every new account counts as confirmed, so whoever first
  registers with an address in `ADMIN_EMAILS` becomes an administrator:
  create the administrator's account before sharing the app's address.
- The sign-in response and `GET /api/auth/me` carry `"is_admin": true`.
- `GET /api/admin/users` returns every account:
  `[{"id", "name", "email", "email_verified", "created_at", "workspace":
  {"name", "role"} | null}]`. Anyone else gets `403`.

`POST /api/admin/clean_db` is also for administrators only (`401` without
sign-in, `403` for anyone else). It deletes all history, questions, answers,
documents and groups of every user, removes the user accounts with the
workspaces they own (kept: the demo user, account 1 and the addresses in
`ADMIN_EMAILS`; a removed member stays on a kept workspace's list as
"invited" and can sign up again), recreates
the groups from `database/import/groups.json`, deletes the search indexes and
imports every PDF and text file in `database/import/` as a document. There is
no undo. To call it, sign in first and send the token:

```
curl -X POST http://localhost:5000/api/auth/login -H "Content-Type: application/json" -d "{\"email\": \"you@example.com\", \"password\": \"...\"}"
curl -X POST http://localhost:5000/api/admin/clean_db -H "Authorization: Bearer <token from the first answer>"
```

On the machine that runs the backend the same can be done without signing
in: `.venv\Scripts\python.exe scripts\clean_db.py` in `backend`.

### Signing in from another app (mobile)

A client that cannot use the session cookie keeps the `token` from the
sign-in response and sends it on every request:

```
Authorization: Bearer <token>
```

A token is valid for 30 days. Changing the password, or changing `SECRET_KEY`,
invalidates every token issued before; logout does not.

### Sending email

Three emails exist: the confirmation link, the password reset link, and the
invitation to a workspace's members (see Workspaces). They are sent by
`mailer.py` over SMTP, configured with environment variables:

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
