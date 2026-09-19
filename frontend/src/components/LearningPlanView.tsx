import type { LearningPlan } from "../api/types";

/**
 * The teaching sequence the Planner chose, read-only.
 *
 * The plan is the backend's decision about how this learner should be
 * taught; the learner sees it but cannot change it.
 */

interface Props {
  plan: LearningPlan;
}

export function LearningPlanView({ plan }: Props) {
  return (
    <section className="appear">
      <p className="eyebrow">Learning path</p>
      <div className="panel">
        <div className="path">
          {plan.steps.map((step, index) => (
            <div key={`${index}-${step}`} className="path-step">
              <span className="path-num">
                {String(index + 1).padStart(2, "0")}
              </span>
              <span>{step}</span>
            </div>
          ))}
        </div>
        <p className="path-style">
          Taught as: {plan.explanation_style}
        </p>
      </div>
    </section>
  );
}
