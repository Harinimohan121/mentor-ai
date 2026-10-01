import { useEffect, useState } from "react";
import { fetchProfile } from "../api/mentorApi";
import type { LearnerProfileView } from "../api/types";
import { describeLearnFailure } from "../lib/failures";
import { attemptsLabel, masteryPercent, studiedConcepts } from "../lib/profile";

/**
 * The signed-in learner's own progress, concept by concept.
 *
 * Fetched every time it opens rather than kept, so it shows what the
 * last assessment left in the database, not a copy from earlier in the
 * session. One request per visit, no polling: nothing changes a
 * learner's mastery while they are looking at this page.
 *
 * Shows the account's email, which the learner typed and will
 * recognise, and nothing about the session behind it — no token, no
 * user id, no claims.
 */

export type ProfileLoad =
  | { state: "loading" }
  | { state: "failed"; message: string }
  | { state: "ready"; profile: LearnerProfileView };

interface Props {
  account: string | null;
  onBack: () => void;
  /** From the empty state: go and learn something. */
  onStartLearning?: () => void;
}

export function ProfileView({ account, onBack, onStartLearning }: Props) {
  const [load, setLoad] = useState<ProfileLoad>({ state: "loading" });
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    fetchProfile(controller.signal).then(
      (profile) => {
        if (!controller.signal.aborted) setLoad({ state: "ready", profile });
      },
      (error) => {
        if (controller.signal.aborted) return;
        setLoad({ state: "failed", message: describeLearnFailure(error).message });
      },
    );
    return () => controller.abort();
  }, [attempt]);

  return (
    <ProfileContent
      account={account}
      load={load}
      onBack={onBack}
      onStartLearning={onStartLearning}
      onRetry={() => {
        setLoad({ state: "loading" });
        setAttempt((n) => n + 1);
      }}
    />
  );
}

/** The page itself, separate from fetching so it can be rendered in tests. */
export function ProfileContent({
  account,
  load,
  onBack,
  onRetry,
  onStartLearning,
}: {
  account: string | null;
  load: ProfileLoad;
  onBack: () => void;
  onRetry: () => void;
  onStartLearning?: () => void;
}) {
  return (
    <div className="profile appear">
      <div className="profile-top">
        <button
          type="button"
          className="back-btn"
          onClick={onBack}
          aria-label="Back to where you were"
        >
          <span aria-hidden="true">←</span> Back
        </button>
      </div>

      <section className="profile-card" aria-labelledby="profile-heading">
        <p className="eyebrow">Profile</p>
        <h1 id="profile-heading" className="profile-name">
          {account ?? "Your account"}
        </h1>
        {load.state === "ready" && load.profile.concepts.length > 0 && (
          <dl className="profile-facts">
            <div>
              <dt>Concepts studied</dt>
              <dd>{studiedConcepts(load.profile.concepts).length}</dd>
            </div>
            <div>
              <dt>Assessments taken</dt>
              <dd>{load.profile.total_attempts}</dd>
            </div>
            {load.profile.current_level && (
              <div>
                <dt>Current level</dt>
                <dd className="profile-level">{load.profile.current_level}</dd>
              </div>
            )}
          </dl>
        )}
      </section>

      <section className="profile-card" aria-labelledby="progress-heading">
        <h2 id="progress-heading" className="profile-h2">Learning progress</h2>

        {load.state === "loading" && (
          <p className="hint" role="status" aria-live="polite">
            Loading your progress…
          </p>
        )}

        {load.state === "failed" && (
          <div className="error" role="alert">
            <span className="error-body">{load.message}</span>
            <button
              type="button"
              className="btn btn-secondary"
              style={{ alignSelf: "flex-start" }}
              onClick={onRetry}
            >
              Try again
            </button>
          </div>
        )}

        {load.state === "ready" && (
          <ProgressList profile={load.profile} onStartLearning={onStartLearning} />
        )}
      </section>
    </div>
  );
}

function ProgressList({
  profile,
  onStartLearning,
}: {
  profile: LearnerProfileView;
  onStartLearning?: () => void;
}) {
  const concepts = studiedConcepts(profile.concepts);

  if (concepts.length === 0) {
    return (
      <div className="profile-empty">
        <p className="profile-empty-title">No learning progress yet.</p>
        <p className="hint">
          Start a lesson and answer its questions to build your learning
          profile.
        </p>
        {onStartLearning && (
          <button
            type="button"
            className="btn btn-primary profile-empty-action"
            onClick={onStartLearning}
          >
            Start a lesson
          </button>
        )}
      </div>
    );
  }

  return (
    <>
      <p className="hint profile-explainer">
        Mastery is an estimate based on what you have demonstrated in your
        assessments on each concept, weighted toward your most recent attempt.
        It is not a measure of how much of a course you have completed.
      </p>
      <ul className="progress-list">
        {concepts.map((concept) => {
          const percent = masteryPercent(concept.mastery_score);
          return (
            <li key={concept.concept_id} className="progress-item">
              <div className="progress-row">
                <span className="progress-name">{concept.concept}</span>
                <span className="progress-value">
                  <span className="progress-value-label">Mastery</span>{" "}
                  <strong>{percent}%</strong>
                </span>
              </div>
              <div
                className="progress-track"
                role="progressbar"
                aria-label={`${concept.concept} mastery`}
                aria-valuemin={0}
                aria-valuemax={100}
                aria-valuenow={percent}
              >
                <span className="progress-fill" style={{ width: `${percent}%` }} />
              </div>
              <span className="progress-meta">
                {attemptsLabel(concept.attempts)}
                {concept.active_misconceptions > 0 &&
                  ` · ${concept.active_misconceptions} misconception${
                    concept.active_misconceptions === 1 ? "" : "s"
                  } to work on`}
              </span>
            </li>
          );
        })}
      </ul>
    </>
  );
}
