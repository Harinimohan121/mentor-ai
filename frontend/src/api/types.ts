/**
 * TypeScript mirrors of the backend's Pydantic contracts.
 *
 * These describe what the API returns; nothing here is computed in the
 * browser. Two fields are marked internal: they arrive in the payload
 * because the backend serializes whole models, but they are application
 * plumbing and must never be rendered to a learner.
 */

export type Understanding = "struggling" | "partial" | "mastered";

export type AdaptationAction =
  | "re_explain"
  | "increase_difficulty"
  | "move_to_next"
  | "reassess";

export type VisualState = "default" | "highlighted" | "eliminated" | "found";

export type QuestionType = "conceptual" | "application" | "recall";

export interface ConceptAnalysis {
  concept: string;
  /** Internal storage identity. Never display. */
  concept_id: string;
  difficulty: string;
  prerequisites: string[];
  subtopics: string[];
  learning_objective: string;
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

export interface VisualExplanation {
  visual_type: string;
  title: string;
  description: string;
  steps: VisualStep[];
}

export interface AssessmentQuestion {
  question: string;
  type: QuestionType;
  difficulty: string;
  /** Internal bookkeeping for misconception tracking. Never display. */
  misconception_target: string | null;
}

export interface Assessment {
  questions: AssessmentQuestion[];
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

/** Response of POST /learn */
export interface LearningSession {
  concept: ConceptAnalysis;
  plan: LearningPlan;
  visual_explanation: VisualExplanation;
  assessment: Assessment;
  learner_context: LearnerContext;
  concept_context: ConceptLearningContext | null;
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
  result: AssessmentResult;
  decision: AdaptationDecision;
  learner: LearnerProfile;
  next_visual_explanation: VisualExplanation | null;
}

/** Request body of POST /learn */
export interface LearnRequest {
  learner_id: string;
  prompt: string;
}

/**
 * Request body of POST /learn/respond.
 *
 * The backend is stateless per request apart from the learner model, so
 * the client hands back the session objects it was given, unmodified.
 * Note `question` and `answer` are singular: the API grades one answer
 * per call, and each call records one attempt.
 */
export interface RespondRequest {
  learner_id: string;
  concept: ConceptAnalysis;
  plan: LearningPlan;
  visual_explanation: VisualExplanation;
  question: AssessmentQuestion;
  answer: string;
}
