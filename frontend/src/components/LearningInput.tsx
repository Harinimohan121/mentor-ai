import { useState } from "react";

/**
 * The learner's starting point: their own words, not a concept picker.
 *
 * Whatever is typed here is sent verbatim to /learn. Nothing on this
 * screen narrows it to a topic — identifying the concept is the Concept
 * Analysis Agent's job, and doing it here would quietly overrule it.
 */

const EXAMPLES = [
  "I don't understand how binary search works.",
  "Teach me heaps from the basics.",
  "Why does recursion need a base case?",
];

interface Props {
  learnerId: string;
  onLearnerIdChange: (value: string) => void;
  onSubmit: (prompt: string) => void;
  busy: boolean;
  /** Set on a repeat visit, so the learner knows their history carries over. */
  returning: boolean;
}

export function LearningInput({
  learnerId,
  onLearnerIdChange,
  onSubmit,
  busy,
  returning,
}: Props) {
  const [prompt, setPrompt] = useState("");

  const ready = learnerId.trim().length > 0 && prompt.trim().length > 0;

  function handleSubmit(event: React.FormEvent) {
    event.preventDefault();
    if (!ready || busy) return;
    onSubmit(prompt.trim());
  }

  return (
    <form className="start appear" onSubmit={handleSubmit}>
      <div className="start-head">
        <h1>What would you like to understand?</h1>
        <p>
          Tell Mentor what you're trying to learn. Your learning path will
          adapt to your responses.
        </p>
      </div>

      <div className="field">
        <label htmlFor="learner-id">Learner ID</label>
        <input
          id="learner-id"
          className="input"
          value={learnerId}
          onChange={(event) => onLearnerIdChange(event.target.value)}
          disabled={busy || returning}
          spellCheck={false}
          autoComplete="off"
        />
        {returning && (
          <span className="hint">
            Kept from your last session so Mentor can build on what you've
            already studied.
          </span>
        )}
      </div>

      <div className="field">
        <label htmlFor="prompt">Your request</label>
        <textarea
          id="prompt"
          className="textarea"
          value={prompt}
          onChange={(event) => setPrompt(event.target.value)}
          placeholder="Tell Mentor what you want to understand..."
          disabled={busy}
        />
      </div>

      <button type="submit" className="btn btn-primary" disabled={!ready || busy}>
        {busy ? "Preparing…" : "Learn with Mentor →"}
      </button>

      <div className="examples">
        <span className="examples-label">Try asking:</span>
        <ul>
          {EXAMPLES.map((example) => (
            <li key={example}>“{example}”</li>
          ))}
        </ul>
      </div>
    </form>
  );
}
