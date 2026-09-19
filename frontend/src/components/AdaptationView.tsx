import type { AdaptationAction, AdaptationDecision } from "../api/types";

/**
 * Says what Mentor decided to do next, in the learner's language.
 *
 * Only the wording is chosen here. The action itself comes from the
 * Adaptation Agent and is never overridden, re-derived or second-guessed
 * by the browser. `target_misconception` and `reason` are internal
 * reasoning and stay out of the interface — telling a learner "you hold
 * misconception X" is both presumptuous and unnecessary, since the next
 * explanation already addresses it.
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
  decision: AdaptationDecision;
  /** Omitted once the next explanation is already on screen. */
  onContinue?: () => void;
}

export function AdaptationView({ decision, onContinue }: Props) {
  return (
    <section className="appear">
      <p className="eyebrow">Mentor's next step</p>
      <div className="adapt">
        <p className="adapt-line">{PHRASING[decision.action]}</p>
        {onContinue && (
          <button type="button" className="btn btn-primary" onClick={onContinue}>
            {CONTINUE_LABEL[decision.action]}
          </button>
        )}
      </div>
    </section>
  );
}
