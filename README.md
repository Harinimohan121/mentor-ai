# Mentor

**A Multi-Agent AI Platform for Adaptive Visual Learning.**

You describe what you want to understand, in your own words. Mentor works out
what concept that is, plans how to teach it to *you*, explains it as a
step-by-step visualization, checks whether it landed, and changes its approach
based on your answer.

```
your request
   ↓  Concept Analysis      what do you actually need to learn?
   ↓  Concept Explanation   what does that concept mean?
   ↓  Learning Planner      how should this learner be taught it?
   ↓  Visual Explanation    what does that plan look like, animated?
   ↓  Assessment            up to five questions — did it land?
   ↓  Adaptation            what should change next?
   ↓  Learner Model         what is worth remembering about this learner?
   ↺  teach again, differently
```

You choose how to learn it. **Text** is the written explanation — what it
is, why it matters, the key idea, how it works, a worked example. **Visual**
plays the same concept as an animation you can pause, step through and
replay. Then the same five questions either way.

The learner model records assessment evidence and concept-specific learning
history. The adaptation logic uses that evidence to decide whether to
re-explain or increase difficulty, and the next learning plan and visual
lesson are generated accordingly — so a second session on the same concept
resumes rather than restarts, and a new concept is pitched using what was
learned about *how* this person learns, without carrying over what they knew
about an unrelated topic.

Each learner signs in, and what Mentor learns about them is kept. Progress is
stored per user and per concept, so coming back to a concept resumes it and a
new concept starts clean. A completed assessment is recorded once and stays
recorded once, whatever the browser, the network or the server does afterwards.

The thresholds and rules behind those decisions are **heuristic decision rules
used to adapt the learner experience**. They are not validated educational
measurements, and nothing here has been shown to improve learning outcomes —
that would need a controlled study, which this project has not run.
**Adding authentication and a database changes where the evidence is kept. It
says nothing about whether the teaching works.**

## The stack

| | |
|---|---|
| **Authentication** | Supabase Auth |
| **Database** | Supabase PostgreSQL |
| **ORM** | SQLAlchemy 2.x |
| **Driver** | psycopg 3 |
| **Migrations** | Alembic |
| **API** | FastAPI, verifying Supabase JWTs locally |
| **Model** | Gemini, behind one client module |
| **Frontend** | React + Vite, `@supabase/supabase-js` |

Mentor issues no tokens and stores no passwords. Signup, login, sessions and
credentials all belong to Supabase Auth; this project's half of the contract
is to decide whether to believe a token it is handed. It does that locally,
against the project's published public keys — so there is no per-request call
to Supabase, and **no service-role key anywhere in the project**. Nothing in
Mentor needs the ability to act as another user, so the credential that would
allow it is never configured and never read.

## Running it

Two services. Both need to be running.

### Backend — FastAPI, port 8000

```bash
cd backend
python -m venv .venv
.venv/Scripts/pip install -r requirements.txt     # Windows
# .venv/bin/pip install -r requirements.txt       # macOS / Linux

cp .env.example .env        # then add your Gemini API key
.venv/Scripts/python -m uvicorn main:app --reload --port 8000
```

`backend/.env`:

```
GEMINI_API_KEY=your-key-here
GEMINI_MODEL=gemini-3.5-flash-lite

# Optional. 'silent' (the default) renders lessons without narration;
# 'system' narrates with the machine's own voice, if pyttsx3 is installed.
TTS_PROVIDER=silent
```

A key comes from [Google AI Studio](https://aistudio.google.com/apikey). Check
the free-tier request limit for whichever model you pick — one lesson costs
about five model calls, and submitting an assessment costs two or three more.

### Supabase — once, before either of the above

1. Create a project at [supabase.com](https://supabase.com).
2. **Authentication → Sign In / Providers → Email**: leave Email enabled. For
   development, turning *Confirm email* off makes signup return a session
   immediately; leaving it on is also supported and the sign-up screen shows
   a "check your email" state rather than pretending the login worked.
3. **Project Settings → API**: copy the Project URL and the publishable
   (anon) key.
4. **Project Settings → Database → Connection string → Session pooler**: copy
   that URL.
5. Put all three in `backend/.env` (see `backend/.env.example`):
   `DATABASE_URL`, `SUPABASE_URL`, `SUPABASE_ANON_KEY`.
6. Put the two public ones in `frontend/.env.local` (see
   `frontend/.env.example`): `VITE_SUPABASE_URL`, `VITE_SUPABASE_ANON_KEY`.
   **The database URL never goes here** — Vite inlines every `VITE_` variable
   into the bundle it serves to the browser.
7. Use the **same project** in both files. Different projects means the
   frontend gets tokens one project signed and the backend checks them against
   another project's keys, and every request is a 401.
8. Create the schema:

```bash
cd backend
.venv/Scripts/python -m pip install -r requirements.txt
.venv/Scripts/alembic upgrade head
```

The migration is create-only: it adds eight tables to the `public` schema and
touches nothing that was already there, in particular nothing under `auth`,
which is Supabase's. To read the SQL before running it:
`.venv/Scripts/alembic upgrade head --sql`.

Then start the backend, start the frontend, create an account, sign in, and
ask Mentor something. Running with no `DATABASE_URL` is still supported — the
learner model falls back to memory and behaves exactly as it did before this
phase — and the backend logs a warning saying so.

### Frontend — React + Vite, port 5173

```bash
cd frontend
npm install
npm run dev
```

Then open **http://localhost:5173**.

The first screen is a landing page that explains Mentor before asking for
anything: what it does, the stages a request passes through (ask → concept
analysis → explanation & plan → visual lesson → assessment → adaptation), and a
small binary-search lesson animated the way the rendered videos animate — the
cell being discussed highlighted with a ring and a glow, ruled-out cells fading,
`low` / `mid` / `high` gliding into place. Signed out, it leads to the signup or
sign-in form; signed in, to the question box. The **MENTOR** wordmark in the
header returns to it. The demo steps itself unless the visitor prefers reduced
motion, in which case it waits and the step dots move it on by hand. Its steps
live in `src/lib/landingDemo.ts`, and a test checks they are a correct binary
search.

The frontend expects the API at `http://127.0.0.1:8000`. To point it elsewhere,
copy `frontend/.env.example` to `frontend/.env` and set `VITE_MENTOR_API_URL`.
If you move the frontend off port 5173, add its origin to `CORS_ORIGINS` in
`backend/.env` or the browser will block the calls.

## Tests

```bash
cd backend
.venv/Scripts/python tests/test_learner_context.py
.venv/Scripts/python tests/test_learner_model.py
.venv/Scripts/python tests/test_assessment_and_explanation.py
.venv/Scripts/python tests/test_visual_lesson.py
.venv/Scripts/python tests/test_video_renderer.py
.venv/Scripts/python tests/test_video_motion.py
.venv/Scripts/python tests/test_video_alignment.py
.venv/Scripts/python tests/test_renderer_audit.py
.venv/Scripts/python tests/test_learning_jobs.py
.venv/Scripts/python tests/test_profile.py
.venv/Scripts/python tests/test_lesson_video.py
.venv/Scripts/python tests/test_narration.py
.venv/Scripts/python tests/test_video_jobs.py
.venv/Scripts/python tests/test_reliability.py
.venv/Scripts/python tests/test_evaluation.py
```

785 tests across nineteen scripts (the list above is the core; `for f in
tests/test_*.py` below runs them all), none of which call Gemini **and none of which touch a database**. The agents are stubbed, and
`tests/no_gemini.py` replaces the one function every route to the API passes
through, so a test that reaches for the live model fails with *Real Gemini
calls are forbidden during tests* rather than spending quota.

`tests/no_database.py` is the same idea for persistence, and exists for the
same reason: a `.env` on a developer's machine has a live Supabase URL in it,
and without the guard `python tests/test_video_jobs.py` would quietly write to
a real project. Emptying `settings.database_url` closes every route at once —
`is_configured()` reads it on every call, `session_scope()` becomes a no-op
without it, and both stores stay in memory.

The database is exercised by one file, which opts in explicitly and skips
cleanly when `DATABASE_URL` is unset:

```bash
.venv/Scripts/python tests/test_persistence.py   # 37 tests, real PostgreSQL
```

Those are the only tests that need a connection, and every learner they create
is a fresh UUID they delete afterwards. Nothing in the suite truncates a table
or resets a schema.

```bash
cd frontend
npm run build      # type-checks and builds
npm test           # 179 tests
```

The frontend suite runs on Node's own test runner and adds no dependency.
Most of it is plain functions — what each `next_lesson.status` means, when
to stop polling a video job, how a submission is assembled. The rest renders
real components to HTML with `react-dom/server`, which is how the three
next-lesson states are checked to actually reach the page as three
different things. Effects do not run under static rendering, so timers and
playback are covered by the pure tests rather than claimed here.

### Running the suites

There is no pytest, and that is deliberate rather than an omission: the
project's tests are plain assertion scripts with a runner at the bottom of
each file, which is why they can be run one at a time while working on one
thing. A `conftest.py` exists so `pytest` would also work if it were
installed, but nothing depends on it.

```bash
cd backend
for f in tests/test_*.py; do .venv/Scripts/python "$f"; done   # everything
.venv/Scripts/python tests/test_auth.py                        # just one
```

```bash
cd frontend
npm test          # node --test, no framework, no jsdom
npm run build     # tsc -b && vite build
npm run lint
```

## Layout

```
backend/
  main.py                    HTTP layer: routes and request/response models
  alembic/                   migrations; the schema's only source of truth
  app/
    agents/                  one file per agent, none of which know each other
    auth/                    who is asking — JWT verification, and nothing else
    db/                      where state lives — ORM tables and repositories
    models/                  the contracts agents pass between them
    orchestration/           the only place agents are sequenced
    services/                Gemini client, learner model, assessment store,
                             and the video renderer
  tests/
frontend/
  src/
    api/                     the only place the browser calls the API
    components/              one per stage of the learning experience
    lib/                     the decisions worth testing without a DOM
    test/                    Node's test runner; no framework, no jsdom
```

The frontend is a client and nothing more. It does not identify concepts, mark
answers, track mastery or decide what to teach next — all of that is the
backend's, and duplicating any of it in the browser would just create a second
version that drifts.

The assessment makes that literal. The browser is never sent the correct
answers: the generated question set stays in memory on the server and the
client is given an opaque handle to it, so marking is something only the
backend can do. That memory is not a database — restart the server and any
unanswered assessment is gone, along with every learner profile.

What the browser does own is presentation. Continuity is no longer its job:
the anonymous `localStorage` learner id is gone, and a refresh is the same
person because Supabase restores the session, not because the browser
remembered a UUID it made up. It
renders a **Learning Journey** — concept, attempt, understanding, decision,
what came of it — generated entirely from the response, and a collapsed
**Details** panel carrying the identifiers, the adaptation trace and the
lesson checks, for demonstrating that the adaptation is real rather than
decorative. Two values the backend marks INTERNAL, the targeted
misconception and the open misconceptions, appear only there: telling a
learner "you hold misconception X" is presumptuous when the next lesson is
already built to address it.

## Authentication

```
learner
   ↓  Supabase Auth              signup, login, session, password
   ↓  access token (ES256)
   ↓  Authorization: Bearer …
   ↓  FastAPI                    verified locally against the project's JWKS
   ↓  authenticated user id
   ↓  PostgreSQL                 every query scoped to that id
```

What a token has to satisfy before it is believed:

| | |
|---|---|
| signature | against the project's published key, by key id |
| `alg` | on a fixed allow-list. The token names its own algorithm, so the name is checked rather than used — `none` is refused by not being on the list, along with everything else |
| `iss` | this project's auth endpoint, `{SUPABASE_URL}/auth/v1` |
| `aud` | `authenticated` — an access token, not one issued for something else |
| `exp` | not expired; `iat` required |
| `sub` | present, and a UUID, because that value keys every row |

Algorithm confusion is impossible here rather than merely unlikely: the
symmetric branch reads `SUPABASE_JWT_SECRET`, a different and separately
configured value, so the published verification key is never reachable as an
HMAC secret. An unknown key id refetches the key set — that is how rotation
works without a restart — but no more than once a minute, so a caller sending
made-up key ids cannot turn each request into an outbound fetch.

**The browser no longer says who it is.** It used to: a learner id was
generated in the browser, kept in `localStorage` and sent in the request body,
which meant the caller chose whose progress a request read and wrote. That
field is gone from `LearnRequest` and `RespondRequest` — not ignored, absent —
and the learner identity is the Supabase user id taken from the verified
token. There is no second identifier and no mapping table, because a second
identifier is a second thing that can disagree.

Every protected query is scoped to that id. An assessment handle is looked up
against the authenticated user, and naming somebody else's gets the same
refusal as naming one that never existed — telling the two apart would turn
the error into an oracle.

Which routes are public is asserted from the route table in `test_auth.py`,
so a new route cannot quietly become one:

```
public      GET  /                     a health check should not need a credential
            GET  /videos/{filename}    see below
protected   everything else
```

`/videos` is the deliberate exception, and the wording matters:

> Finished educational video artifacts are publicly retrievable by their
> opaque content URL, because they are learner-independent artifacts. Private
> learner state and video-job metadata remain authenticated.

**The URL is not an authentication boundary and is not described as one.** A
`<video>` element cannot send an `Authorization` header, so protecting this
route would mean pulling whole files through JavaScript into blob URLs, which
breaks range requests and therefore seeking. What stands in its place is a
property of the artifact, and `tests/test_video_privacy.py` holds it to that
rather than leaving it as a claim in prose:

- a video id is computed from the lesson and nothing else — its title, and a
  SHA-256 of its serialization
- `VisualLesson` has no field that can hold a learner id, an email or an
  assessment id, so the content cannot carry one
- the renderer, the layout module, the composer and the storage layer never
  mention a learner; `request_lesson_video` takes one and
  `build_lesson_video` does not, which is where the boundary is
- two learners asking for the same lesson get one job, one file and one render

One thing that is true and worth stating plainly: an *adapted* lesson is
planned against a misconception the learner demonstrated, so its teaching is
shaped by their attempt. What it contains is an explanation of the concept —
no identifier, no answer, no score — and the file is named by a digest of
itself. That is a reasonable thing to serve from an opaque URL; it is not the
same claim as "nobody else could ever read it", and this project does not make
that claim.

## Persistence

Eight tables. Three of their constraints are load-bearing rather than tidy:

| Table | Holds |
|---|---|
| `learners` | one row per Supabase user; the primary key **is** the auth user id |
| `concept_progress` | mastery and attempts, `unique(user_id, concept_id)` |
| `misconceptions` | the full lifecycle — active, resolved, which attempt checked it |
| `explanation_strategies` | styles already tried, per learner per concept |
| `learning_history` | one append-only row per evaluated attempt |
| `assessments` | the generated question set, answer key included, server-side |
| `assessment_submissions` | one row per sitting — **the idempotency record** |
| `video_jobs` | job metadata, `unique(job_id, user_id)` |

`unique(user_id, concept_id)` is why returning to Binary Search updates the
record that exists instead of forking a second one, and why Heaps gets its own
row untouched by it.

**The rules did not move.** The mastery blend, the misconception lifecycle and
the level stepping are still plain arithmetic over Pydantic models in
`services/learner_model.py`, and still testable without a database. What
changed is a store behind them — in-memory or PostgreSQL, installed once at
startup — so a rule about mastery can still be checked with no connection
string in sight.

### One transaction, and where it is

```
mark and judge          two Gemini calls, NO transaction open
        ↓
commit                  learner update + submission record, ONE transaction
        ↓
build the next lesson    Gemini and a render, NO transaction open
        ↓
attach the response      a second, short transaction
```

A model taking twenty seconds must not hold a database connection while it
does, so the transaction is as narrow as the fact it records. The learner
update and the record saying the sitting was answered are written together
because they are one fact: committing either without the other is what
"attempts counted twice" and "mastery moved with nothing to show for it" both
look like.

A failure after the commit is not a lost submission. The record carries the
marked evidence, so replaying it returns a real result with
`next_lesson.status = "unavailable"` — which is exactly what that status was
built to mean.

### Answered once, and still once after a restart

The primary key on `assessment_submissions.assessment_id` is the claim, made
inside the committing transaction. Two simultaneous submissions cannot both
win: the loser's insert is refused, its learner update is rolled back with it,
and it replays the winner's outcome. A restart between the two does not reopen
the question, because the claim is a row rather than a dictionary entry.

Because the handle is that table's primary key, whoever inserts the row owns
it — so the row has to be unreachable by anybody else. It is refused twice:
the repository checks that the assessment was issued to the caller before
inserting, and the foreign key names the *pair* `(assessment_id, user_id)`, so
the database will not accept a submission against an assessment belonging to
someone else. Without the second of those, reaching the claim with a borrowed
handle would take its owner's row and lock them out of their own assessment
permanently.

### When Gemini is slow or unavailable

Mentor depends on one external model, and it is not always there: during
validation it returned `504 DEADLINE_EXCEEDED` on several consecutive lesson
requests, and a one-word probe answered in 9 seconds and then timed out on the
identical request. The application is built to fail cleanly when that happens.

**One retry boundary.** The Gemini client retries `429` and `503` — four
attempts, 1s/2s/4s backoff — and nothing above it retries anything. `504` is
deliberately not retried: it arrives after the provider has spent its whole
~60s deadline, so an automatic retry would double a one-minute wait inside a
request that makes five such calls in sequence.

**Every failure is named once, at that boundary** (`services/llm_errors.py`),
and reaches the browser as Mentor's own contract rather than the provider's
exception:

| code | HTTP | meaning | retry offered |
|---|---|---|---|
| `UPSTREAM_TEMPORARY` | 503 | timeout, 5xx, dropped connection | yes |
| `UPSTREAM_QUOTA` | 503 | rate limit or quota exhausted | no — "try again later" |
| `UPSTREAM_INVALID_OUTPUT` | 502 | the call worked; the lesson broke its contract | yes |
| `CONFIGURATION` | 500 | no key, rejected key, unknown model | no |
| `INVALID_REQUEST` | 422 | a submission that doesn't match its assessment | no |
| `INTERNAL` | 500 | anything unrecognised — a bug, not blamed on the model | yes |

The body is `{"detail": {"code", "message", "retryable"}}`. The message is a
fixed sentence; provider payloads, keys and paths stay in the server log under
the request's correlation id.

**A failed lesson leaves nothing behind.** Every model call in `/learn` runs
before anything is stored, and the video is requested last. It used to be
requested before the assessment was generated, so an assessment call that
timed out left a render running for a lesson nobody received. The worst a
failed `/learn` leaves now is an empty learner profile. A failed grading call
in `/learn/respond` happens before the commit, so the attempt isn't counted
and resubmitting is a first submission.

**A lesson request answers at once.** `/learn` runs five model calls in
sequence — 25 seconds in the last live run, well over a minute on a bad day —
and returned nothing until the end. The browser now uses `POST /learn/jobs`,
which answers `202` with a job handle in milliseconds (23 ms measured) and runs
the same pipeline on an in-process worker, the same pattern as video jobs: no
broker, no queue service. `GET /learn/jobs/{id}` reports the stage the
orchestrator has actually reached — each is recorded at the moment it begins —
and the whole session once it is ready. The loading screen lists all six:
*Analyzing your request* (`analyzing`), *Building your explanation*
(`explaining`), *Planning your learning path* (`planning`), *Creating the visual
lesson* (`visualizing`), *Preparing your assessment* (`assessing`) and
*Finalizing your lesson* (`finishing`), and shows *Starting…* until the first
poll answers. The loading screen marks a
stage done or in progress only because the backend said so; before the first
answer it marks nothing.

Only the feedback is fast. The lesson takes exactly as long as Gemini takes.

A job belongs to the learner who started it (anyone else gets `404`). An
identical request while one is running returns the same job, so a double click
cannot start a second pipeline; a different request supersedes the first.
Going Home aborts the poll and calls `POST /learn/jobs/{id}/cancel`, which stops
the pipeline at its next stage boundary — the model call in flight finishes,
the ones after it don't happen — and a job stopped before its last stage stores
no assessment and starts no video. Jobs live in memory, so a restart loses the
ones in progress; the browser reports that as an interrupted lesson and offers
to start again. `POST /learn` still exists and still returns a whole session
in one request.

**The browser only listens to its latest request.** Each lesson request and
each submission goes through a gate: starting another request, or pressing
Home, invalidates every earlier one, and a result arriving afterwards is
dropped unread. A lesson abandoned a minute ago cannot reappear over the
question box, and a late failure cannot overwrite a newer success. Home is
available while a lesson is being prepared. The loading screen describes what
Mentor does without claiming any stage is finished, says so when a wait is
unusually long, and gives up after three minutes with a clear message rather
than looking frozen.

### Getting around: Back, Home and Profile

Back and Home are different controls that go to different places.

- **Back**, above a lesson being read or watched, returns to that lesson's
  text / video choice. It changes which view is on screen and nothing else:
  the lesson, its assessment, answers ticked so far, a marked result and the
  video job all stay, and nothing is requested — no Gemini call, no new job.
  The video's poll keeps following the same job, the choice marks the view
  the learner came from and says how many answers are kept, and choosing
  Video again resumes playback where it stopped.
- **Home**, in the header, leaves the lesson for the question box and cancels
  anything still being prepared.
- **Profile**, in the header, opens over whatever is on screen; its own Back
  returns there. A lesson still being prepared carries on underneath.

Navigation is still one piece of state in `App.tsx` — no router.

### The profile page

`GET /profile` returns the signed-in learner's progress, concept by concept.
The identity is the verified token's; there is no id in the path, query or
body. It reads the learner model's store — PostgreSQL when `DATABASE_URL` is
set — through the same repository the adaptive loop writes, adds no table and
writes nothing: looking at a profile never creates a learner row.

Each concept shows `mastery_score × 100` as a percentage, the number of
assessments behind it and any active misconceptions. The page calls it what it
is — the learner model's estimate of what the learner has shown in their
assessments, weighted toward the most recent — and not completion. A concept
never assessed has no row and is not listed, so a new learner sees "No learning
progress yet" and a *Start a lesson* button instead of a list of zeros.
Concepts flow into a two-column grid where there is room and one column on a
phone. The page fetches on every visit, so it shows what the last assessment
left in the database.

### Verifying signup by hand

Signup is the one part of the authentication flow that cannot be exercised by
an automated test here. With *Confirm email* enabled — Supabase's default —
every signup sends a mail, and a project on the free tier exhausts its
transactional email quota after a couple of attempts, answering `429 email
rate limit exceeded`. That is a quota, not a defect, and it is not worked
around by weakening anything: the states signup can reach are covered by
`src/test/session.test.ts` and `src/test/authRender.test.ts`.

To check it end to end yourself:

1. Open the frontend, choose **Sign up**, and use an address you can read.
2. Expect the **Check your email** screen — signup succeeded and returned no
   session, which is correct, not a failure.
3. Open the link in the mail, then come back and **Sign in**.
4. Ask Mentor something, answer the assessment, and sign out.
5. Sign in again: the concept you attempted should be resumed rather than
   restarted, and the Details panel should show the same `user_id`.

With *Confirm email* turned off — Authentication → Sign In / Providers →
Email — step 2 becomes an immediate sign-in and no mail is sent. That is a
reasonable setting for development. It is a project-level toggle, so the
automated tests do not change it.

## Rendering a lesson to video

**Mentor does not use generative video AI.** No model produces a frame, a
pixel or a second of footage. AI agents write a *semantic lesson
specification* — what is on screen, what it means, and what to say about
it — and that specification is then rendered deterministically into an
MP4, with the narration text synthesized into speech and synchronized to
the visuals.

The difference matters: the same lesson renders to the same video every
time, and every colour, coordinate and transition is the renderer's,
not a model's guess.

```
User
 ↓  FastAPI
 ↓  Multi-Agent Orchestrator
 ↓    Concept Analysis      which concept?
 ↓    Concept Explanation   what does it mean?
 ↓    Learning Planner      how should THIS learner be taught it?
 ↓    Visual Explanation    what is on screen, scene by scene?
 ↓  VisualLesson ─────────────────────────────┐
 ↓  Video Job (background)                    │  semantic, no geometry,
 ↓    ├── Video Renderer   frames             │  no timing, no colours
 ↓    ├── TTS              narration → speech │
 ↓    └── Video Composer   mux                │
 ↓  Video Storage ────────────────────────────┘
 ↓  Frontend Player
 ↓  Assessment → Learner Model → Adaptation → a new lesson, a new video
```

Who owns what:

| Layer | Owns |
|---|---|
| **AI agents** | concept, explanation, plan, scenes, captions, narration text, pedagogical adaptation |
| **Renderer** | geometry, colour, type, animation, transitions, frame rate, encoding |
| **TTS** | turning narration text into audio, and how long that audio runs |
| **Composer** | lining audio up with the visual timeline and muxing |
| **Storage** | where a finished video lives and how a browser reaches it |

Three deterministic layers, each ignorant of the next:

```
VisualLesson      what is on screen and what to say about it — semantic
                  only: no coordinates, colours, fonts or durations
     ↓
video_layout      deterministic geometry and timing. Pure functions, no
                  Pillow and no ffmpeg, so layout is tested as arithmetic
     ↓
video_renderer    deterministic frame drawing and MP4 encoding
```

Nothing upstream can influence how the video looks. The Visual Explanation
Agent has never heard of a renderer, and the renderer never calls Gemini.

### Narration

Each scene carries a `caption` (short, on screen) and a `narration` (a
full spoken sentence). They are deliberately different things and are
never swapped: the caption is read at a glance while watching, the
narration is heard.

Speech goes through one boundary, so no provider name appears anywhere
else in the codebase. `TTS_PROVIDER` in `backend/.env` selects it:

- `silent` *(default)* — correctly timed silence. Lessons render without
  sound, which is a degraded but complete lesson.
- `system` — the operating system's own voice via `pyttsx3`. No key, no
  quota, no network. Falls back to `silent` if unavailable.

**Scene timing follows the measured audio**, not a character count. A
scene holds for as long as its narration actually takes to say, which is
why speech is synthesized *before* the frames are laid out.

### Re-teaching is planned, not repeated

When an attempt does not land, the Adaptation Agent decides what should change
and the **Learning Planner is asked again** — with the learner's record as it
stands *after* that attempt. It is told which misconception to target and
which approach has just failed, and the concept history already lists the
styles tried and how each went. The Visual Explanation Agent then implements
the new plan.

The renderer is never part of this. It receives a `VisualLesson` and has no
access to mastery, misconceptions or learner history; a test enforces that by
reading its imports.

Every adaptation carries a `trace` — the action taken, the style before and
after, the misconception targeted, mastery before and after — so what changed
and on what evidence can be inspected rather than taken on trust.

### Failure consistency

The learner model is committed before the next lesson is generated, which
leaves a window where the evidence is recorded and the generation that follows
fails. Rather than returning a 500 for a submission that in fact succeeded,
the outcome says explicitly what happened:

```
next_lesson.status = generated     a new lesson and video were produced
                   | not_required  the decision called for no new teaching
                   | unavailable   it was attempted and failed
```

The assessment result is valid and committed in all three, and the frontend
renders all three differently. `not_required` is good news and says so;
`unavailable` shows the backend's own learner-safe sentence and offers to
start the concept again. It does not offer to resubmit, because resubmitting
the same handle replays the recorded outcome by design and would return the
same empty result every time — asking for the concept again builds a fresh
lesson and records nothing, which is a retry that can actually work.

A sitting is answered once: the assessment handle is its identity, so a
retry replays the recorded outcome instead of marking a second attempt.

### Evaluation

Mentor includes deterministic structural and artifact-level checks for lesson
validity, video validity, adaptation traces and job consistency. These are
engineering and evaluation infrastructure, **not proof of pedagogical
effectiveness**.

```python
from app.services.evaluation import evaluate_visual_lesson, evaluate_video_file

report = evaluate_visual_lesson(lesson)
report.passed        # nothing failed; warnings do not fail a report
report.checks        # named observations, each pass / warn / fail
report.metrics       # counts, never a score
```

There is deliberately no overall quality number. A lesson with five scenes and
valid references is not "87/100", and inventing a figure would dress an
assertion up as a measurement. `POST /evaluation/lesson` runs the same checks
over a posted lesson; it touches no learner data and is not part of the
learning flow.

### Observability

Workflow events go to the `mentor.events` logger, tagged with a per-request
correlation id so one learner's journey — lesson, video job, assessment,
adaptation, next video — can be read back as one sequence:

```
INFO:  LEARNING_REQUEST_STARTED correlation_id='0089ad00eaa9' learner_id='L001'
INFO:  CONCEPT_ANALYZED         correlation_id='0089ad00eaa9' concept_id='binary_search'
INFO:  VIDEO_JOB_READY          correlation_id='0089ad00eaa9' has_audio=True render_seconds=11.4
```

API keys, prompts, model responses, narration text, learner answers and file
paths are dropped rather than redacted. The correlation id never reaches the
renderer: a video must depend on its lesson and nothing else.

Every response also carries it on `X-Correlation-Id`, named in
`Access-Control-Expose-Headers` so a browser can actually read it — a
cross-origin caller only sees the safelisted headers otherwise, and the id
would have been sent to clients that could never look at it.

### Asynchronous rendering

`/learn` does not wait for an encode. It returns the finished lesson plus
a queued video job, and the browser polls:

```
POST /learn            → lesson + { job_id, status: "queued" }
GET  /video-jobs/{id}  → queued → rendering → ready | failed
GET  /videos/{id}.mp4  → the finished file
```

**PostgreSQL persists job metadata; it does not make a running Python
process survive anything.** The encode runs in this process's thread pool, and
a restart kills it exactly as it always did — storing a row that says
"rendering" does not keep a thread alive. So jobs left `queued` or `rendering`
at startup are marked `failed`, which is both true and a transition the state
machine already allows, and the learner is told their video did not arrive
rather than watching a status that can never change again. Finished MP4 files
need no reconciling: a file on disk outlives the process that wrote it, and
the job runner already prefers one that exists.

A job is identified by a digest of the lesson it renders, so asking twice
is the same job — polling, retrying or reloading cannot start a second
render of identical work. `GET /video-jobs` reports and never starts work,
so polling it is free of side effects. The browser polls every 1.5 seconds,
stops the moment a job is ready or failed, tolerates a few unreachable
polls before giving up, and cancels on unmount. Giving up is a decision the
browser made, not a verdict on the job, so it says so and offers to keep
waiting — except for a job the server has no record of, where waiting
cannot help. Rendering writes to a temporary path and
publishes on success, so a URL never points at a file still being
written. A video that fails costs the learner the video and nothing
else: the explanation, plan, visual lesson and assessment are untouched.

**Element ids are the animation mechanism.** An id names one thing for the
whole lesson, so the renderer can compare consecutive scenes and know what
happened to each object:

```
same id in both scenes   → one object → it MOVES between the two computed
                           positions, and its state is interpolated with it
id only in the new scene → entering  → fades in where it lands
id only in the old scene → leaving   → fades out where it was
```

That last rule is why a scene may hold fewer elements than the one before
it: an array shrinking from seven cells to three is four elements leaving,
not an error.

Rendering is callable on its own and is not wired into `/learn`:

```python
from app.services.video_renderer import render_visual_lesson

path = render_visual_lesson(lesson)   # backend/generated_videos/<slug>.mp4
```

Nine element kinds are drawn — `array`, `text`, `pointer`, `label`, `arrow`,
`group`, `code`, `stack`, `node` — each by one function in the `DRAWERS`
registry. ffmpeg does not need to be installed; `imageio-ffmpeg` brings its
own.

### Everything the lesson describes is in the frame

Videos render on a **white** ground. Every colour pair a state uses is checked
by a test against WCAG contrast (4.5:1 for text on its fill), and the four
states differ in lift and border weight as well as colour, so they survive a
monochrome projector.

Layout fits content to the canvas rather than the other way round. Before this,
a band was laid out at its natural size whatever it held, which broke in the
most common case: a binary-search array of twelve values breached the margin,
thirteen ran off both edges, and ten stack frames ran under the caption. Now:

| | |
|---|---|
| rows of cells or nodes | scaled down until the row fits inside the margins; type scales with the cell |
| stacks | scaled to the stage height; annotations go **beside** a stack item, since under it is the item below |
| text | wrapped with the real font at layout time, so a block's reserved height is the height it draws in (capped at four lines, with a visible `…`) |
| code | up to twelve lines, then a visible `… N more lines` |
| groups | clamped to the stage, with room reserved for their label |
| a scene too tall for the stage | the whole scene shrinks by one factor, so side-by-side things keep their relative sizes |
| several annotations on one target | a row each; an arrow's shaft moves off-centre so it doesn't cross their words |

Layout still imports nothing but `dataclasses` and the lesson models. Text
measurement is passed in by the renderer, so geometry remains testable as
arithmetic. `tests/test_video_completeness.py` checks, for arrays up to 40
cells, stacks up to 24 and every other kind, that every box lands inside the
frame.

### Motion: the picture follows the explanation

Before, each scene was drawn once and that one frame was held for the whole of
its narration — five to ten seconds of a still picture while a voice explained
it — and the only movement was a 0.45 s linear fade between scenes. It read as
a slideshow.

`app/services/video_motion.py` now decides what moves and when. Like layout, it
is arithmetic only (no Pillow), and every effect is a pure function of the
scene and a frame number, so a lesson still renders byte-identically every time.

| moment | what happens |
|---|---|
| between scenes (0.8 s) | persisting elements move and recolour on an ease-in-out curve instead of at constant speed |
| elements entering | they cascade in one after another rather than switching on together; the whole cascade is capped so a long row still finishes on time |
| pointers and arrows entering | they wait until what they point at is mostly there, then a pointer rises into place and an arrow **draws itself** toward its target |
| the first scene | builds itself on screen over 1.2 s instead of being there on frame one |
| an element becomes the focus | an element newly `highlighted` or `active` sends out a ring (0.9 s) as its scene begins — the moment the narration starts talking about it. An element that stays in focus across scenes rings once, not every time |
| while the scene is narrated | the focused element glows on a 1.6 s cycle, and every pointer or arrow aimed at it leans toward it in time with the glow |
| a scene with nothing in focus | holds still: motion is for directing attention, not decoration |

What still holds: a finished transition is byte-identical to the settled frame,
the first frame of a hold equals the settled frame, `frame_count` is unchanged
(the narration track is timed against it), and the renderer stays
learner-agnostic. The VisualLesson contract did not change — the motion reads
the `state`, `target_id` and kind the agents already write.

Cost: an animated hold would be about 300 frames drawn from scratch, so frames
that are the same picture share a key (`hold_phase`) and the repeating glow is
drawn once per scene (24 steps) and reused. A 24-second narrated fixture lesson
covering all nine element kinds renders to a finished MP4 in about 18 s.
`tests/test_video_motion.py` (24 tests) covers the cascade order, the arrow
draw-in, the ring only on a newly focused element, the glow's period and reuse,
still scenes staying still, determinism and the frame count.

### Alignment: what a real lesson exposed, and where each fix lives

Checked against frames of real Gemini binary-search videos, not only fixtures.
Each defect was fixed in the layer that caused it:

| defect | cause | fixed in |
|---|---|---|
| pointer names at two heights in one row (`mid` 10px above `low`, swapping between scenes) | every element took its own state's lift, annotations included, while the pointer's tick stayed anchored to the target | drawing — annotations take no lift |
| `low, high, mid` cut to `low, hig…` | a pointer's name was fitted to one line as wide as its cell | layout — annotation text is wrapped with the real font into one cell pitch, and rows under a target stack by real pixel height; the scene reserves exactly that |
| an arrow's shaft through a wrapped pointer's words | a fixed one-third offset for the shaft | layout — one rule sets both the shaft's channel and the width the words may wrap into |
| a group's outline through the pointer names under its array | group bounds counted only the members' own boxes | layout — what points at a member is framed with it |
| the array 53px higher in one scene than the others | each scene centred on its own height | layout — consecutive scenes sharing content start at the same height |
| a shrunk row drawn full size for the length of a transition | interpolation dropped `scale` and wrapped lines | interpolation |
| `Index 0` / `Index 6` labels in full-width rows far below their cells | the live lesson attached them with `parent_id` (a cell, not a group) and no `target_id` | layout — an annotation parented by a content element is attached to it |
| a highlighted phrase's glow drawn around the full 1136px row | the glow used the layout row, not the words | attention drawing — the glow hugs the measured lines |

`tests/test_video_alignment.py` covers these, with two fixtures: the real lesson
captured live during this work (`fixtures/binary_search_gemini_live.json`), and
an earlier one rebuilt from frames of its video
(`fixtures/binary_search_reconstructed.json` — a reconstruction, labelled as
one, because its JSON was not kept).

### The renderer audit

Passing tests are not the same as good frames, so the renderer was also
audited against `fixtures/renderer_audit.json`, a lesson built to break it:
a fourteen-value row with seven pointer names, several on one cell; a linked
list with a five-digit node; a deep call stack with names beside its frames; an
over-long listing; groups around part of a row, around nodes and around
nothing; and a scene with every band at once. Rendering it found:

| defect | fixed in |
|---|---|
| every band reserved the scene's deepest annotation stack, so a crowded scene shrank to fit empty space and still ran past the caption rule | layout — each band reserves only for its own annotations; a stack reserves none (its names sit beside it) |
| full scenes sat flush against the title band | layout — `stage_padding` keeps clear space at the stage's top and bottom |
| a group's padding ran its outline through the neighbouring non-member cell | layout — group sides stop halfway to the nearest non-member |
| an empty group drawn over the groups and names above it | layout — empty groups get measured room below everything |
| `99999` cut to `999…` in a fixed node; a long stack frame cut by a fixed width | layout — nodes and stack items size to their content, within caps |
| a long name held to one cell pitch even with free space beside it | layout — an annotation may widen into space its neighbours aren't using |
| an arrow sharing a node with `current` ran through the word | layout — the shaft starts clear of the widest word and angles in to the target (`anchor_x`) |
| an active stack frame rose into the frame above | drawing — a stack item's lift is capped at half its gap |
| names beside a stack floated far from their frame; a pointer there was an upward tick aimed at nothing | layout + drawing — beside names hug their frame; a beside pointer points at it |

The agent prompt also now states two conventions it previously left
implicit: a stack is listed in push order (first item at the bottom), and a
label names its subject with `target_id`. The contract's fields are unchanged.

`tests/test_renderer_audit.py` asserts each of these generically, and runs the
general rules over every fixture — including two real Gemini lessons captured
live. Fifteen of its eighteen original checks fail against the renderer before
this audit.
