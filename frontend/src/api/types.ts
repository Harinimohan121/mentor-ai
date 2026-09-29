/**
 * TypeScript mirrors of the backend's Pydantic contracts.
 *
 * These describe what the API returns; nothing here is computed in the
 * browser. Two fields are marked internal: they arrive in the payload
 * because the backend serializes whole models, but they are application
 * plumbing and must never be rendered to a learner.
 *
 * Note what is absent. There is no `correct_option_id` on a question the
 * learner is about to answer, because the backend never sends one — the
 * answer key stays on the server and is reached through `assessment_id`.
 * It appears only on a QuestionOutcome, which exists after submission.
 */

export type Understanding = "struggling" | "partial" | "mastered";

export type AdaptationAction =
  | "re_explain"
  | "increase_difficulty"
  | "move_to_next"
  | "reassess";

export type VisualState = "default" | "highlighted" | "eliminated" | "found";

export type QuestionType =
  | "conceptual"
  | "application"
  | "reasoning"
  | "prediction"
  | "recall";

export type OptionId = "A" | "B" | "C" | "D";

export interface ConceptAnalysis {
  concept: string;
  /** Internal storage identity. Never display. */
  concept_id: string;
  difficulty: string;
  prerequisites: string[];
  subtopics: string[];
  learning_objective: string;
}

/** The written explanation — what Text mode shows. */
export interface ConceptExplanation {
  title: string;
  overview: string;
  why_it_matters: string;
  key_idea: string;
  how_it_works: string[];
  example: string;
  important_points: string[];
}

export interface LearningPlan {
  steps: string[];
  explanation_style: string;
  estimated_steps: number;
}

export interface VisualElement {
  value: string;
  state: VisualState;
}

export interface VisualStep {
  step: number;
  elements: VisualElement[];
  explanation: string;
}

/** The animation source — what Visual mode plays. */
export interface VisualExplanation {
  visual_type: string;
  title: string;
  description: string;
  steps: VisualStep[];
}

/**
 * The semantic lesson the frames and the video were both produced from.
 *
 * Carried alongside `visual_explanation`, which is a projection of it.
 * The browser does not draw this — the backend renders it to MP4 — but
 * it is what `POST /evaluation/lesson` takes, so the developer panel
 * needs its shape.
 */
export type LessonElementKind =
  | "array"
  | "text"
  | "pointer"
  | "label"
  | "group"
  | "arrow"
  | "code"
  | "stack"
  | "node";

export type LessonVisualState = "default" | "highlighted" | "active" | "muted";

export interface LessonElement {
  id: string;
  kind: LessonElementKind;
  value: string;
  state: LessonVisualState;
  parent_id: string | null;
  target_id: string | null;
}

export interface LessonScene {
  scene_id: string;
  purpose: "setup" | "step" | "contrast" | "result" | "recap";
  elements: LessonElement[];
  caption: string;
  narration: string;
  emphasis: "normal" | "key";
}

export interface VisualLesson {
  title: string;
  introduction: string;
  scenes: LessonScene[];
}

export interface AnswerOption {
  id: OptionId;
  text: string;
}

/** One question as the learner sees it: options, and no key. */
export interface QuestionForLearner {
  number: number;
  question: string;
  type: QuestionType;
  difficulty: string;
  options: AnswerOption[];
}

export interface LearnerAssessment {
  /** Opaque handle for the server-side assessment. Carries no meaning. */
  assessment_id: string;
  questions: QuestionForLearner[];
}

export interface LearnerContext {
  current_level: string;
  concepts_studied: string[];
  explanation_styles_used: string[];
  styles_that_led_to_mastery: string[];
  styles_that_led_to_struggling: string[];
}

export interface ConceptLearningContext {
  concept_id: string;
  concept: string;
  previous_mastery_score: number;
  previous_attempts: number;
  active_misconceptions: string[];
  resolved_misconceptions: string[];
  previous_explanation_strategies: string[];
  previous_understanding: Understanding | null;
  previous_adaptation_actions: AdaptationAction[];
}

export type VideoStatus = "queued" | "rendering" | "ready" | "failed";

/**
 * The video of a lesson, in whatever state it is in.
 *
 * One shape for every state, so there is one thing to render and one
 * field to branch on. `video_url` is a path on the API, never a
 * filesystem path — resolve it with `videoSrc()` before giving it to a
 * <video> element.
 */
export interface LessonVideo {
  job_id: string;
  status: VideoStatus;
  video_url: string | null;
  duration_seconds: number | null;
  has_audio: boolean;
  error: string | null;
}

/** Response of POST /learn */
export interface LearningSession {
  concept: ConceptAnalysis;
  explanation: ConceptExplanation;
  plan: LearningPlan;
  visual_explanation: VisualExplanation;
  /** The semantic lesson the video and the frames both came from. */
  visual_lesson: VisualLesson | null;
  video: LessonVideo | null;
  assessment: LearnerAssessment;
  learner_context: LearnerContext;
  concept_context: ConceptLearningContext | null;
}

/** How one question went. Only ever received after submitting. */
export interface QuestionOutcome {
  number: number;
  question: string;
  options: AnswerOption[];
  selected_option_id: OptionId | null;
  correct_option_id: OptionId;
  is_correct: boolean;
  answer_explanation: string;
}

export interface AssessmentReview {
  correct_count: number;
  total_questions: number;
  outcomes: QuestionOutcome[];
  score: number;
}

export interface AssessmentResult {
  score: number;
  understanding: Understanding;
  misconceptions: string[];
  feedback: string;
}

export interface AdaptationDecision {
  action: AdaptationAction;
  reason: string;
  target_misconception: string | null;
  new_explanation_style: string | null;
  difficulty: string;
}

export interface MisconceptionRecord {
  misconception: string;
  status: "active" | "resolved";
  first_observed_attempt: number;
  last_checked_attempt: number | null;
}

export interface ConceptProgress {
  concept_id: string;
  concept: string;
  mastery_score: number;
  attempts: number;
  misconceptions: MisconceptionRecord[];
  explanation_strategies_used: string[];
}

export interface LearnerProfile {
  learner_id: string;
  current_level: string;
  concept_progress: Record<string, ConceptProgress>;
  learning_history: unknown[];
}

/**
 * Whether the teaching that follows an attempt was actually produced.
 *
 * Three outcomes, and the null on `next_visual_explanation` cannot tell
 * them apart on its own:
 *
 *   generated     a new lesson exists and is on `next_visual_explanation`
 *   not_required  the decision called for no new teaching at all
 *   unavailable   it was attempted and failed — the marked result still
 *                 stands, and only the follow-up lesson is missing
 *
 * The last two must never be rendered as the same thing.
 */
export type NextLessonStatus = "generated" | "not_required" | "unavailable";

export interface NextLessonState {
  status: NextLessonStatus;
  /** A learner-safe sentence, set only when the status is 'unavailable'. */
  reason: string | null;
}

/**
 * What changed between the lesson just taught and the one that follows.
 *
 * Inspection metadata. Two fields are marked INTERNAL by the backend and
 * are shown only in the collapsed developer panel, never as learner-
 * facing prose: telling someone "you hold misconception X" is both
 * presumptuous and unnecessary, since the next lesson already addresses
 * it.
 */
export interface AdaptationTrace {
  action: AdaptationAction;
  previous_lesson_title: string | null;
  next_lesson_title: string | null;
  previous_explanation_style: string | null;
  next_explanation_style: string | null;
  /** INTERNAL. Developer panel only. */
  targeted_misconception: string | null;
  difficulty: string | null;
  /** INTERNAL. Developer panel only. */
  active_misconceptions_before: string[];
  mastery_before: number | null;
  mastery_after: number | null;
}

/** Response of POST /learn/respond */
export interface AdaptationOutcome {
  review: AssessmentReview;
  result: AssessmentResult;
  decision: AdaptationDecision;
  learner: LearnerProfile;
  next_visual_explanation: VisualExplanation | null;
  /** The semantic lesson `next_visual_explanation` was projected from. */
  next_visual_lesson: VisualLesson | null;
  /** Null whenever the decision produced no new teaching content. */
  next_video: LessonVideo | null;
  /** Why `next_visual_explanation` is or is not present. */
  next_lesson: NextLessonState;
  trace: AdaptationTrace | null;
}

/** One named, deterministic observation from POST /evaluation/lesson. */
export type CheckSeverity = "pass" | "warn" | "fail";

export interface EvaluationCheck {
  name: string;
  severity: CheckSeverity;
  detail: string;
}

/**
 * Response of POST /evaluation/lesson.
 *
 * Note what is absent: there is no score, percentage or rating, because
 * the backend deliberately produces none. `passed` is simply "nothing
 * failed"; warnings are things worth a human's attention that are not
 * defects.
 */
export interface LessonEvaluation {
  subject: string;
  passed: boolean;
  summary: string;
  checks: EvaluationCheck[];
  metrics: Record<string, number | string>;
}

/**
 * Request body of POST /learn.
 *
 * There is no learner id here, and its absence is the contract rather
 * than an omission. It used to be a field the browser filled in, which
 * meant the caller chose whose progress a request read and wrote. The
 * backend now derives that from the verified access token, so there is
 * nothing to send.
 */
export interface LearnRequest {
  prompt: string;
}

export interface SubmittedAnswer {
  number: number;
  selected_option_id: OptionId | null;
}

/**
 * Every answer from one sitting, sent together.
 *
 * One submission is one learning attempt. The backend records a single
 * attempt from it however many questions it holds, which is why the
 * learner answers the whole set before anything is sent.
 */
export interface AssessmentSubmission {
  assessment_id: string;
  answers: SubmittedAnswer[];
}

/**
 * Request body of POST /learn/respond.
 *
 * The backend is stateless per request apart from the learner model and
 * the stored assessment, so the client hands back the session objects it
 * was given, unmodified. The assessment is named by handle rather than
 * sent back, because the browser was never given its answer key — and
 * that handle is looked up against the authenticated user, so naming
 * somebody else's gets the same refusal as naming one that never
 * existed.
 */
export interface RespondRequest {
  concept: ConceptAnalysis;
  plan: LearningPlan;
  visual_explanation: VisualExplanation;
  submission: AssessmentSubmission;
}

/** Where a lesson being prepared has got to, as the backend reports it. */
export type LearningStage =
  | "analyzing"
  | "explaining"
  | "planning"
  | "visualizing"
  | "assessing"
  | "finishing";

export type LearningJobStatus =
  | "queued"
  | "working"
  | "ready"
  | "failed"
  | "cancelled";

/**
 * Response of POST /learn/jobs and GET /learn/jobs/{id}.
 *
 * `stage` and `stages_completed` are reported by the orchestrator as
 * each stage genuinely begins, so they can be shown as progress without
 * inventing any. `session` is present only once the job is ready.
 */
export interface LearningJob {
  job_id: string;
  status: LearningJobStatus;
  stage: LearningStage | null;
  stages_completed: LearningStage[];
  elapsed_seconds: number;
  session: LearningSession | null;
  failure: { code: string; message: string; retryable: boolean } | null;
}

/** One concept on the profile page, as GET /profile returns it. */
export interface ProfileConcept {
  concept_id: string;
  concept: string;
  /** The learner model's mastery estimate, 0..1. */
  mastery_score: number;
  attempts: number;
  active_misconceptions: number;
}

/** Response of GET /profile. Only ever the signed-in learner's. */
export interface LearnerProfileView {
  email: string | null;
  current_level: string | null;
  total_attempts: number;
  concepts: ProfileConcept[];
}
