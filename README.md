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

The thresholds and rules behind those decisions are **heuristic decision rules
used to adapt the learner experience**. They are not validated educational
measurements, and nothing here has been shown to improve learning outcomes —
that would need a controlled study, which this project has not run.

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

### Frontend — React + Vite, port 5173

```bash
cd frontend
npm install
npm run dev
```

Then open **http://localhost:5173**.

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
.venv/Scripts/python tests/test_lesson_video.py
.venv/Scripts/python tests/test_narration.py
.venv/Scripts/python tests/test_video_jobs.py
.venv/Scripts/python tests/test_reliability.py
.venv/Scripts/python tests/test_evaluation.py
```

562 tests, none of which call Gemini. The agents are stubbed, and
`tests/no_gemini.py` replaces the one function every route to the API passes
through, so a test that reaches for the live model fails with *Real Gemini
calls are forbidden during tests* rather than spending quota.

```bash
cd frontend
npm run build      # type-checks and builds
npm test           # 63 tests
```

The frontend suite runs on Node's own test runner and adds no dependency.
Most of it is plain functions — what each `next_lesson.status` means, when
to stop polling a video job, how a submission is assembled. The rest renders
real components to HTML with `react-dom/server`, which is how the three
next-lesson states are checked to actually reach the page as three
different things. Effects do not run under static rendering, so timers and
playback are covered by the pure tests rather than claimed here.

## Layout

```
backend/
  main.py                    HTTP layer: routes and request/response models
  app/
    agents/                  one file per agent, none of which know each other
    models/                  the contracts agents pass between them
    orchestration/           the only place agents are sequenced
    services/                Gemini client, learner model, pending assessments,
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

What the browser does own is presentation and continuity. It keeps the
learner id in `localStorage`, so a refresh is the same person and the
backend's profile keeps building rather than silently starting over. It
renders a **Learning Journey** — concept, attempt, understanding, decision,
what came of it — generated entirely from the response, and a collapsed
**Details** panel carrying the identifiers, the adaptation trace and the
lesson checks, for demonstrating that the adaptation is real rather than
decorative. Two values the backend marks INTERNAL, the targeted
misconception and the open misconceptions, appear only there: telling a
learner "you hold misconception X" is presumptuous when the next lesson is
already built to address it.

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
