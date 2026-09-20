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
  visual_lesson: unknown | null;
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

/** Response of POST /learn/respond */
export interface AdaptationOutcome {
  review: AssessmentReview;
  result: AssessmentResult;
  decision: AdaptationDecision;
  learner: LearnerProfile;
  next_visual_explanation: VisualExplanation | null;
  /** Null whenever the decision produced no new teaching content. */
  next_video: LessonVideo | null;
}

/** Request body of POST /learn */
export interface LearnRequest {
  learner_id: string;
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
 * the pending assessment, so the client hands back the session objects it
 * was given, unmodified. The assessment is named by handle rather than
 * sent back, because the browser was never given its answer key.
 */
export interface RespondRequest {
  learner_id: string;
  concept: ConceptAnalysis;
  plan: LearningPlan;
  visual_explanation: VisualExplanation;
  submission: AssessmentSubmission;
}
