import type { AdaptationAction, AdaptationOutcome } from "../api/types";
import { adaptationNotes } from "../lib/nextLesson";

/**
 * Says what Mentor decided to do next, and on what evidence.
 *
 * Only the wording is chosen here. The action itself comes from the
 * Adaptation Agent and is never overridden, re-derived or second-guessed
 * by the browser, and every line under "Why Mentor adapted this lesson"
 * is built from a field the response actually carried.
 *
 * Two things stay out of this view on purpose. `decision.reason` is the
 * agent's internal justification, and `trace.targeted_misconception` is
 * marked INTERNAL by the backend — telling a learner "you hold
 * misconception X" is presumptuous and unnecessary when the next lesson
 * is already built to address it. Both are in the collapsed developer
 * panel, where they belong.
 */

const PHRASING: Record<AdaptationAction, string> = {
  re_explain: "Let's approach this concept from a different angle.",
  increase_difficulty:
    "Your understanding is strong enough to try a more challenging explanation.",
  move_to_next: "You're ready to move forward.",
  reassess: "Let's check your understanding once more.",
};

/** What the backend actually does next, so the button can be honest. */
const CONTINUE_LABEL: Record<AdaptationAction, string> = {
  re_explain: "Show me another way →",
  increase_difficulty: "Try the harder version →",
  move_to_next: "Learn something else →",
  reassess: "Start over on this →",
};

interface Props {
  outcome: AdaptationOutcome;
  /** Omitted once the next explanation is already on screen. */
  onContinue?: () => void;
}

export function AdaptationView({ outcome, onContinue }: Props) {
  const action = outcome.decision.action;
  const notes = adaptationNotes(outcome);

  return (
    <section className="appear">
      <p className="eyebrow">Mentor's next step</p>
      <div className="adapt">
        <p className="adapt-line">{PHRASING[action]}</p>

        {notes.length > 0 && (
          <dl className="adapt-why">
            {notes.map((note) => (
              <div key={note.label} className="adapt-why-row">
                <dt>{note.label}</dt>
                <dd>{note.text}</dd>
              </div>
            ))}
          </dl>
        )}

        {onContinue && (
          <button
            type="button"
            className="btn btn-primary adapt-cta"
            onClick={onContinue}
          >
            {CONTINUE_LABEL[action]}
          </button>
        )}
      </div>
    </section>
  );
}
