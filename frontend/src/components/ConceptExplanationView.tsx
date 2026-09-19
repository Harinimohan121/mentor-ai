import type { ConceptExplanation } from "../api/types";

/**
 * Text mode: the written explanation, laid out as the sections it is.
 *
 * The backend returns named sections rather than a paragraph, so this
 * renders them as named sections rather than gluing them back together.
 * Every word is the Concept Explanation Agent's; nothing is written here.
 */

interface Props {
  explanation: ConceptExplanation;
}

export function ConceptExplanationView({ explanation }: Props) {
  return (
    <article className="reading">
      <header className="reading-head">
        <h3>{explanation.title}</h3>
        <p className="reading-lede">{explanation.overview}</p>
      </header>

      <section className="reading-block reading-key">
        <p className="reading-label">The key idea</p>
        <p className="reading-key-text">{explanation.key_idea}</p>
      </section>

      <section className="reading-block">
        <p className="reading-label">Why it matters</p>
        <p>{explanation.why_it_matters}</p>
      </section>

      <section className="reading-block">
        <p className="reading-label">How it works</p>
        <ol className="reading-steps">
          {explanation.how_it_works.map((point, index) => (
            <li key={`${index}-${point.slice(0, 24)}`}>
              <span className="reading-num">{index + 1}</span>
              <span>{point}</span>
            </li>
          ))}
        </ol>
      </section>

      <section className="reading-block">
        <p className="reading-label">A worked example</p>
        <p className="reading-example">{explanation.example}</p>
      </section>

      <section className="reading-block">
        <p className="reading-label">Worth knowing</p>
        <ul className="reading-points">
          {explanation.important_points.map((point, index) => (
            <li key={`${index}-${point.slice(0, 24)}`}>{point}</li>
          ))}
        </ul>
      </section>
    </article>
  );
}
