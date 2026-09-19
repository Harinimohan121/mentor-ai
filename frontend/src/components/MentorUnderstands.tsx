import type { ConceptAnalysis } from "../api/types";

/**
 * Shows the learner how their words were interpreted.
 *
 * The learner typed free text, so the concept Mentor settled on is a
 * judgement they deserve to see. Deliberately phrased as an
 * interpretation rather than as agent output, and concept_id is never
 * rendered — it is a storage key, not something a learner should read.
 */

interface Props {
  request: string;
  concept: ConceptAnalysis;
}

export function MentorUnderstands({ request, concept }: Props) {
  return (
    <section className="appear">
      <p className="eyebrow">Your request</p>
      <p className="quote">“{request}”</p>

      <div style={{ marginTop: 28 }}>
        <p className="eyebrow">Mentor understands this as</p>
        <div className="panel understands">
          <div className="understands-head">
            <h2>{concept.concept}</h2>
            <span className="badge badge-accent">{concept.difficulty}</span>
          </div>

          <dl className="meta-grid">
            <dt>Learning goal</dt>
            <dd>{concept.learning_objective}</dd>

            {concept.prerequisites.length > 0 && (
              <>
                <dt>Assumes you know</dt>
                <dd>
                  <div className="chips">
                    {concept.prerequisites.map((item) => (
                      <span key={item} className="chip">
                        {item}
                      </span>
                    ))}
                  </div>
                </dd>
              </>
            )}

            {concept.subtopics.length > 0 && (
              <>
                <dt>What it covers</dt>
                <dd>
                  <div className="chips">
                    {concept.subtopics.map((item) => (
                      <span key={item} className="chip">
                        {item}
                      </span>
                    ))}
                  </div>
                </dd>
              </>
            )}
          </dl>
        </div>
      </div>
    </section>
  );
}
