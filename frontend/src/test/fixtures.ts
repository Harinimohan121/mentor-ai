/**
 * Payloads shaped exactly like the ones the backend returns.
 *
 * Written from the Pydantic models rather than from memory: every field
 * here exists on the corresponding backend model, and nothing here is a
 * field the frontend wishes existed. A fixture that drifts from the real
 * contract would make these tests pass while the application breaks,
 * which is the one failure mode a fixture must not have.
 *
 * Deliberately generic. No test in this suite depends on binary search,
 * or on any other concept — the whole point of the pipeline is that it
 * works for whatever the Concept Analysis Agent came back with.
 */

import type { Session } from "@supabase/supabase-js";

import type {
  AdaptationOutcome,
  AdaptationTrace,
  AssessmentReview,
  ConceptAnalysis,
  LearnerAssessment,
  LessonVideo,
  QuestionOutcome,
  Understanding,
  VisualExplanation,
} from "../api/types";

export function makeConcept(over: Partial<ConceptAnalysis> = {}): ConceptAnalysis {
  return {
    concept: "Hash Tables",
    concept_id: "hash-tables",
    difficulty: "intermediate",
    prerequisites: ["Arrays"],
    subtopics: ["Hashing", "Collisions"],
    learning_objective: "Explain how a hash table finds a value in constant time.",
    ...over,
  };
}

/** A learner-facing question set: no key, exactly as /learn sends it. */
export function makeAssessment(count = 5): LearnerAssessment {
  return {
    assessment_id: "as_7f3c91",
    questions: Array.from({ length: count }, (_, index) => ({
      number: index + 1,
      question: `Question ${index + 1}?`,
      type: "conceptual" as const,
      difficulty: "intermediate",
      options: [
        { id: "A" as const, text: "First option" },
        { id: "B" as const, text: "Second option" },
        { id: "C" as const, text: "Third option" },
        { id: "D" as const, text: "Fourth option" },
      ],
    })),
  };
}

export function makeVideo(over: Partial<LessonVideo> = {}): LessonVideo {
  return {
    job_id: "hash-tables-lesson-0123456789abcdef",
    status: "queued",
    video_url: null,
    duration_seconds: null,
    has_audio: false,
    error: null,
    ...over,
  };
}

export function makeExplanation(
  over: Partial<VisualExplanation> = {},
): VisualExplanation {
  return {
    visual_type: "array",
    title: "Buckets and keys",
    description: "Where a key lands, and what happens when two land together.",
    steps: [
      {
        step: 1,
        elements: [{ value: "12", state: "default" }],
        explanation: "Start with an empty table.",
      },
      {
        step: 2,
        elements: [{ value: "12", state: "highlighted" }],
        explanation: "Hash the key to a bucket.",
      },
    ],
    ...over,
  };
}

export function makeTrace(over: Partial<AdaptationTrace> = {}): AdaptationTrace {
  return {
    action: "re_explain",
    previous_lesson_title: null,
    next_lesson_title: "Pigeonholes: another way in",
    previous_explanation_style: "example-driven and visual",
    next_explanation_style: "analogy-based",
    targeted_misconception: "Believes every key gets its own bucket",
    difficulty: "beginner",
    active_misconceptions_before: ["Believes every key gets its own bucket"],
    mastery_before: 0.4,
    mastery_after: 0.2,
    ...over,
  };
}

function makeReview(correct: number, total: number): AssessmentReview {
  const outcomes: QuestionOutcome[] = Array.from({ length: total }, (_, index) => ({
    number: index + 1,
    question: `Question ${index + 1}?`,
    options: [
      { id: "A", text: "First option" },
      { id: "B", text: "Second option" },
    ],
    selected_option_id: index < correct ? "A" : "B",
    correct_option_id: "A",
    is_correct: index < correct,
    answer_explanation: "Because the bucket is chosen by the hash, not the order.",
  }));

  return {
    correct_count: correct,
    total_questions: total,
    outcomes,
    score: Number((correct / total).toFixed(4)),
  };
}

interface OutcomeOptions {
  understanding?: Understanding;
  correct?: number;
  total?: number;
}

/**
 * A full /learn/respond response.
 *
 * Defaults to the case the whole adaptation loop exists for: a weak
 * attempt, a re_explain, and a generated follow-up lesson with its own
 * video job.
 */
export function makeOutcome(
  over: Partial<AdaptationOutcome> = {},
  options: OutcomeOptions = {},
): AdaptationOutcome {
  const total = options.total ?? 5;
  const correct = options.correct ?? 1;
  const understanding = options.understanding ?? "struggling";

  return {
    review: makeReview(correct, total),
    result: {
      score: Number((correct / total).toFixed(4)),
      understanding,
      misconceptions: ["Believes every key gets its own bucket"],
      feedback: "You have the idea of a lookup, but not yet what a collision is.",
    },
    decision: {
      action: "re_explain",
      reason: "Four of five answers missed what happens on a collision.",
      target_misconception: "Believes every key gets its own bucket",
      new_explanation_style: "analogy-based",
      difficulty: "beginner",
    },
    learner: {
      learner_id: "L001",
      current_level: "beginner",
      concept_progress: {
        "hash-tables": {
          concept_id: "hash-tables",
          concept: "Hash Tables",
          mastery_score: 0.2,
          attempts: 1,
          misconceptions: [],
          explanation_strategies_used: ["example-driven and visual"],
        },
      },
      learning_history: [],
    },
    next_visual_explanation: makeExplanation(),
    next_visual_lesson: null,
    next_video: makeVideo(),
    next_lesson: { status: "generated", reason: null },
    trace: makeTrace(),
    ...over,
  };
}

/**
 * A Supabase auth session, in the shape the client hands one back.
 *
 * Only the fields the app actually reads are filled in; the cast is
 * what keeps the test from having to invent a plausible JWT, a refresh
 * token and an expiry it never looks at.
 */
export function authSession(
  over: { id?: string; email?: string } = {},
): Session {
  return {
    access_token: "a-token-this-test-never-verifies",
    refresh_token: "a-refresh-token",
    expires_in: 3600,
    token_type: "bearer",
    user: {
      id: over.id ?? "00000000-0000-4000-8000-000000000001",
      email: over.email ?? "learner@example.test",
      aud: "authenticated",
      app_metadata: {},
      user_metadata: {},
      created_at: "2026-01-01T00:00:00Z",
    },
  } as Session;
}
