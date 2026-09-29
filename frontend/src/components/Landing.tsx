import { useEffect, useState } from "react";
import {
  DEMO_STEPS,
  DEMO_STEP_MS,
  DEMO_TARGET,
  DEMO_VALUES,
  cellState,
} from "../lib/landingDemo";

/**
 * The first thing anyone sees: what Mentor is, before being asked for
 * anything.
 *
 * It says three things and shows one. It says that Mentor is a tutor
 * rather than a search box — it reads the question, teaches, checks,
 * and changes the next lesson because of the answers. It says how,
 * as the actual sequence of agents a request passes through, so the
 * page describes the system that exists rather than an aspirational
 * one. And it shows a lesson moving, the way the rendered videos do,
 * because "animated visual lessons" is a claim best made by animating
 * something.
 *
 * Signed out, the calls to action lead to the account forms. Signed
 * in, one leads straight to the question box. Nothing here fetches
 * anything or needs a session.
 */

interface Props {
  signedIn: boolean;
  /** Create an account (signed out) or start learning (signed in). */
  onStart: () => void;
  /** Signed out only: go to the sign-in form. */
  onSignIn?: () => void;
}

const PIPELINE = [
  {
    title: "You ask",
    body: "In your own words — a question, a confusion, a topic.",
  },
  {
    title: "Concept analysis",
    body: "Works out which concept you mean and how deep to go.",
  },
  {
    title: "Explanation & plan",
    body: "A clear explanation and a step-by-step plan at your level.",
  },
  {
    title: "Visual lesson",
    body: "A narrated animation that points at each idea as it's explained.",
  },
  {
    title: "Assessment",
    body: "A few questions. The answer key never leaves the server.",
  },
  {
    title: "Adaptation",
    body: "Mastery and misconceptions update, and the next lesson changes to fit.",
  },
] as const;

const FEATURES = [
  {
    mark: "▶",
    title: "Lessons you can watch",
    body:
      "Every concept becomes a narrated video drawn scene by scene: arrays, " +
      "trees, stacks and code, with arrows and highlights following the " +
      "explanation.",
  },
  {
    mark: "✓",
    title: "Checks what you understood",
    body:
      "Questions are marked on the server, and a wrong answer is read for " +
      "the misconception behind it, not just counted.",
  },
  {
    mark: "↻",
    title: "Adapts to you",
    body:
      "Struggle and the next lesson slows down and revisits the gap. Get it " +
      "and Mentor moves you on.",
  },
  {
    mark: "◎",
    title: "Remembers your progress",
    body:
      "Mastery and misconceptions are kept against your account, so each " +
      "session starts where the last one left off.",
  },
] as const;

export function Landing({ signedIn, onStart, onSignIn }: Props) {
  return (
    <div className="landing">
      <section className="landing-hero appear">
        <div className="landing-copy">
          <p className="eyebrow eyebrow-accent">Adaptive visual learning</p>
          <h1 className="landing-title">
            A mentor that <span className="landing-mark">shows</span> you how
            it works — then teaches the next lesson to fit you.
          </h1>
          <p className="landing-lede">
            Ask about any concept in your own words. Mentor explains it, animates
            it, checks what you understood, and adapts what comes next.
          </p>
          <div className="landing-actions">
            <button type="button" className="btn btn-primary btn-large" onClick={onStart}>
              {signedIn ? "Start learning" : "Create an account"}
              <span aria-hidden="true">→</span>
            </button>
            {!signedIn && onSignIn && (
              <button type="button" className="btn btn-secondary btn-large" onClick={onSignIn}>
                Sign in
              </button>
            )}
          </div>
        </div>

        <LessonDemo />
      </section>

      <section className="landing-section" aria-labelledby="how-heading">
        <p className="eyebrow">How Mentor teaches</p>
        <h2 id="how-heading" className="landing-h2">
          From your question to a lesson built around you
        </h2>
        <ol className="pipeline">
          {PIPELINE.map((step, index) => (
            <li
              key={step.title}
              className="pipeline-step"
              style={{ "--i": index } as React.CSSProperties}
            >
              <span className="pipeline-num" aria-hidden="true">
                {index + 1}
              </span>
              <span className="pipeline-title">{step.title}</span>
              <span className="pipeline-body">{step.body}</span>
              {index < PIPELINE.length - 1 && (
                <span className="pipeline-arrow" aria-hidden="true" />
              )}
            </li>
          ))}
        </ol>
        <p className="pipeline-loop">
          <span aria-hidden="true">↺</span> Then the loop goes round again,
          starting from what you now know.
        </p>
      </section>

      <section className="landing-section" aria-labelledby="why-heading">
        <p className="eyebrow">Why it works</p>
        <h2 id="why-heading" className="landing-h2">
          Built around the learner, not the content
        </h2>
        <div className="feature-grid">
          {FEATURES.map((feature) => (
            <article key={feature.title} className="feature">
              <span className="feature-mark" aria-hidden="true">
                {feature.mark}
              </span>
              <h3>{feature.title}</h3>
              <p>{feature.body}</p>
            </article>
          ))}
        </div>
      </section>

      <section className="landing-cta">
        <h2 className="landing-h2">What do you want to understand today?</h2>
        <button type="button" className="btn btn-primary btn-large" onClick={onStart}>
          {signedIn ? "Ask Mentor" : "Get started"}
          <span aria-hidden="true">→</span>
        </button>
      </section>
    </div>
  );
}

function prefersReducedMotion(): boolean {
  return (
    typeof window !== "undefined" &&
    typeof window.matchMedia === "function" &&
    window.matchMedia("(prefers-reduced-motion: reduce)").matches
  );
}

/**
 * A binary search, played the way Mentor's videos play one.
 *
 * Decorative to a screen reader apart from its caption, which is live
 * so the story is still told. It steps on its own unless the visitor
 * has asked for reduced motion; then it waits, and the step buttons
 * move it on by hand.
 */
function LessonDemo() {
  const [index, setIndex] = useState(0);
  const [auto, setAuto] = useState(true);

  useEffect(() => {
    if (!auto || prefersReducedMotion()) return;
    const timer = window.setInterval(
      () => setIndex((current) => (current + 1) % DEMO_STEPS.length),
      DEMO_STEP_MS,
    );
    return () => window.clearInterval(timer);
  }, [auto]);

  const step = DEMO_STEPS[index];
  const pointers = [
    { name: "low", at: step.low, place: "below" },
    { name: "high", at: step.high, place: "below" },
    { name: "mid", at: step.mid, place: "above" },
  ] as const;

  return (
    <figure className="demo" aria-label="A sample Mentor lesson: binary search">
      <div className="demo-screen">
        <div className="demo-head" aria-hidden="true">
          <span className="demo-title">Binary search</span>
          <span className="demo-target">target = {DEMO_TARGET}</span>
        </div>

        <div className="demo-stage" aria-hidden="true">
          <div className="demo-lane demo-lane-above">
            {pointers
              .filter((p) => p.place === "above")
              .map((p) => (
                <Pointer key={p.name} name={p.name} at={p.at} place="above" />
              ))}
          </div>

          <div className="demo-row">
            {DEMO_VALUES.map((value, i) => {
              const state = cellState(step, i);
              const focus = state === "highlighted" || state === "active";
              return (
                <span key={value} className="demo-cell" data-state={state}>
                  {focus && <span key={index} className="demo-ring" />}
                  {value}
                </span>
              );
            })}
          </div>

          <div className="demo-lane demo-lane-below">
            {pointers
              .filter((p) => p.place === "below")
              .map((p) => (
                <Pointer key={p.name} name={p.name} at={p.at} place="below" />
              ))}
          </div>
        </div>

        <figcaption className="demo-caption" aria-live="polite">
          <span key={index} className="demo-caption-text">
            {step.caption}
          </span>
        </figcaption>
      </div>

      <div className="demo-steps">
        {DEMO_STEPS.map((_, i) => (
          <button
            key={i}
            type="button"
            className="demo-dot"
            aria-label={`Show step ${i + 1} of ${DEMO_STEPS.length}`}
            aria-current={i === index ? "step" : undefined}
            onClick={() => {
              setAuto(false);
              setIndex(i);
            }}
          />
        ))}
      </div>
    </figure>
  );
}

function Pointer({
  name,
  at,
  place,
}: {
  name: string;
  at: number | undefined;
  place: "above" | "below";
}) {
  return (
    <span
      className={`demo-pointer demo-pointer-${name}`}
      data-place={place}
      data-hidden={at === undefined ? "true" : undefined}
      style={{ "--at": at ?? 0 } as React.CSSProperties}
    >
      {place === "below" && <span className="demo-tick">▲</span>}
      {name}
      {place === "above" && <span className="demo-tick">▼</span>}
    </span>
  );
}
