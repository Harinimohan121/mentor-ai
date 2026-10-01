import type { LearningPlan } from "../api/types";

/**
 * How would you like to learn this?
 *
 * A presentation preference and nothing else. Both explanations have
 * already been produced by their own agents for the concept the Concept
 * Analysis Agent identified — this only decides which one is displayed.
 * It cannot change what is taught, and it comes after the concept is
 * settled so it can never stand in for choosing a topic.
 *
 * The suggestion is the Learning Planner's, not this component's: the
 * planner already chose an explanation style for this learner, and a
 * style it described in visual terms is a reason to offer the animation
 * first. Reading that hint is not deciding it.
 */

export type LearningMode = "text" | "visual";

const VISUAL_WORDS = ["visual", "diagram", "animation", "step-by-step", "graphic"];

function suggestedMode(plan: LearningPlan): LearningMode {
  const style = plan.explanation_style.toLowerCase();
  return VISUAL_WORDS.some((word) => style.includes(word)) ? "visual" : "text";
}

interface Props {
  plan: LearningPlan;
  onChoose: (mode: LearningMode) => void;
  /** The view the learner came Back from, if they did. */
  lastMode?: LearningMode | null;
  /** Answers already ticked, and how many questions there are. */
  answered?: number;
  total?: number;
}

export function LearningModeChoice({
  plan,
  onChoose,
  lastMode = null,
  answered = 0,
  total = 0,
}: Props) {
  const suggested = suggestedMode(plan);

  return (
    <section className="appear">
      <p className="eyebrow">How would you like to learn?</p>
      <div className="modes">
        <ModeCard
          mode="text"
          title="Text explanation"
          blurb="Read it through: what it is, the key idea, how it works, and a worked example."
          meta="A few minutes of reading"
          recommended={suggested === "text"}
          last={lastMode === "text"}
          onChoose={onChoose}
        />
        <ModeCard
          mode="visual"
          title="Visual explanation"
          blurb="Watch it happen: an animated walkthrough, one step at a time, with controls."
          meta="Plays automatically — you can pause"
          recommended={suggested === "visual"}
          last={lastMode === "visual"}
          onChoose={onChoose}
        />
      </div>
      <p className="hint modes-hint">
        {answered > 0
          ? `Your ${answered} of ${total} answer${answered === 1 ? "" : "s"} so far ${
              answered === 1 ? "is" : "are"
            } kept — pick either view to carry on.`
          : "Either way you'll answer the same questions afterwards. You can switch while you're learning."}
      </p>
    </section>
  );
}

interface CardProps {
  mode: LearningMode;
  title: string;
  blurb: string;
  meta: string;
  recommended: boolean;
  /** The view the learner was last in; offered as where to carry on. */
  last?: boolean;
  onChoose: (mode: LearningMode) => void;
}

function ModeCard({
  mode,
  title,
  blurb,
  meta,
  recommended,
  last = false,
  onChoose,
}: CardProps) {
  return (
    <button
      type="button"
      className="mode-card"
      data-mode={mode}
      onClick={() => onChoose(mode)}
    >
      <span className="mode-glyph" aria-hidden="true">
        {mode === "text" ? <TextGlyph /> : <VisualGlyph />}
      </span>
      <span className="mode-body">
        <span className="mode-title">
          {title}
          {last ? (
            <span className="mode-flag mode-flag-last">Where you were</span>
          ) : (
            recommended && <span className="mode-flag">Suggested</span>
          )}
        </span>
        <span className="mode-blurb">{blurb}</span>
        <span className="mode-meta">{meta}</span>
      </span>
    </button>
  );
}

function TextGlyph() {
  return (
    <svg viewBox="0 0 24 24" width="22" height="22" fill="none">
      <path
        d="M4 5h16M4 10h16M4 15h11M4 20h7"
        stroke="currentColor"
        strokeWidth="1.7"
        strokeLinecap="round"
      />
    </svg>
  );
}

function VisualGlyph() {
  return (
    <svg viewBox="0 0 24 24" width="22" height="22" fill="none">
      <rect
        x="3"
        y="7"
        width="18"
        height="10"
        rx="2"
        stroke="currentColor"
        strokeWidth="1.7"
      />
      <path d="M10 10.5l4 1.5-4 1.5z" fill="currentColor" />
    </svg>
  );
}
