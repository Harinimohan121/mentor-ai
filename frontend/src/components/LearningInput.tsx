import { useState } from "react";

/**
 * The learner's starting point: their own words, not a concept picker.
 *
 * Whatever is typed here is sent verbatim to /learn. Nothing on this
 * screen narrows it to a topic — identifying the concept is the Concept
 * Analysis Agent's job, and doing it here would quietly overrule it.
 *
 * There is no learner field any more. Who is asking comes from the
 * signed-in session, so there is nothing here for somebody to type
 * somebody else's identity into.
 */

const EXAMPLES = [
  "I don't understand how binary search works.",
  "Teach me heaps from the basics.",
  "Why does recursion need a base case?",
];

interface Props {
  onSubmit: (prompt: string) => void;
  busy: boolean;
  /** Set on a repeat visit, so the learner knows their history carries over. */
  returning: boolean;
}

export function LearningInput({ onSubmit, busy, returning }: Props) {
  const [prompt, setPrompt] = useState("");

  const ready = prompt.trim().length > 0;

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
          {returning
            ? " Everything you've studied before is still on your account."
            : ""}
        </p>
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
