/**
 * Renders real components to HTML so the tests can read what a learner
 * would see.
 *
 * Server rendering rather than a DOM: React's own renderToStaticMarkup
 * ships with react-dom, which the application already depends on, so
 * this needs no test framework, no jsdom and no new package. What it
 * buys is the thing unit tests over the lib functions cannot check —
 * that the three next-lesson states actually reach the page as three
 * different things, and that nothing the backend marked internal is in
 * the markup.
 *
 * What it does not do, and is not claimed to do: run effects. Static
 * markup is the first paint, so polling, timers and playback are out of
 * scope here and are covered by the pure tests in lib/videoPolling.ts.
 */

import { renderToStaticMarkup } from "react-dom/server";
import type { ReactElement } from "react";

import type { AdaptationOutcome, ConceptAnalysis, LessonVideo } from "../api/types";
import { AdaptationView } from "../components/AdaptationView";
import { AppShell, ErrorState } from "../components/AppShell";
import { AssessmentResultView } from "../components/AssessmentResultView";
import { AssessmentView } from "../components/AssessmentView";
import {
  AuthScreen,
  AuthUnconfigured,
  ConfirmEmailNotice,
} from "../components/AuthScreen";
import { ConceptExplanationView } from "../components/ConceptExplanationView";
import { Landing } from "../components/Landing";
import { LessonModeBar } from "../components/LessonModeBar";
import { LearningModeChoice } from "../components/LearningModeChoice";
import { LearningInput } from "../components/LearningInput";
import { MentorUnderstands } from "../components/MentorUnderstands";
import { ProfileContent } from "../components/ProfileView";
import type { ProfileLoad } from "../components/ProfileView";
import type { LessonProgress } from "../lib/learningJob";
import { LearningJourney } from "../components/LearningJourney";
import { LearningLoading } from "../components/LearningLoading";
import { LearningPlanView } from "../components/LearningPlanView";
import { NextLessonView } from "../components/NextLessonView";
import { VideoLessonView } from "../components/VideoLessonView";
import type { LessonVideoState } from "../components/useLessonVideo";
import type { StallReason } from "../lib/videoPolling";
import { nextLessonView } from "../lib/nextLesson";
import type { LearnerAssessment, OptionId } from "../api/types";
import type { ConceptExplanation, LearningPlan } from "../api/types";

function html(element: ReactElement): string {
  return renderToStaticMarkup(element);
}

function videoState(
  video: LessonVideo | null,
  stalled: StallReason | null = null,
): LessonVideoState {
  return { video, stalled, waiting: false, resume: () => {} };
}

export function renderNextLesson(outcome: AdaptationOutcome): string {
  return html(
    <NextLessonView
      view={nextLessonView(outcome)}
      videoState={videoState(outcome.next_video)}
      preferInteractive={false}
      onUseInteractive={() => {}}
      onTryConceptAgain={() => {}}
      onLearnSomethingElse={() => {}}
    />,
  );
}

export function renderAdaptation(outcome: AdaptationOutcome): string {
  return html(<AdaptationView outcome={outcome} onContinue={() => {}} />);
}

export function renderJourney(
  concept: ConceptAnalysis,
  outcome: AdaptationOutcome,
): string {
  return html(<LearningJourney concept={concept} outcome={outcome} />);
}

export function renderReview(outcome: AdaptationOutcome): string {
  return html(
    <AssessmentResultView review={outcome.review} result={outcome.result} />,
  );
}

export function renderAssessment(
  assessment: LearnerAssessment,
  answers: Record<number, OptionId>,
  busy: boolean,
): string {
  return html(
    <AssessmentView
      assessment={assessment}
      answers={answers}
      onSelect={() => {}}
      onSubmit={() => {}}
      busy={busy}
    />,
  );
}

export function renderExplanation(explanation: ConceptExplanation): string {
  return html(<ConceptExplanationView explanation={explanation} />);
}

export function renderPlan(plan: LearningPlan): string {
  return html(<LearningPlanView plan={plan} />);
}

export function renderVideo(
  video: LessonVideo | null,
  stalled: StallReason | null = null,
): string {
  return html(
    <VideoLessonView state={videoState(video, stalled)} onUseInteractive={() => {}} />,
  );
}

export function renderAuthScreen(): string {
  return html(<AuthScreen />);
}

export function renderAuthUnconfigured(): string {
  return html(<AuthUnconfigured />);
}

export function renderShell(
  account: string | null,
  withSignOut: boolean,
): string {
  return html(
    <AppShell account={account} onSignOut={withSignOut ? () => {} : undefined}>
      <p>the learning interface</p>
    </AppShell>,
  );
}

export function renderConfirmEmail(email: string): string {
  return html(<ConfirmEmailNotice email={email} onBack={() => {}} />);
}

export function renderShellWithHome(
  withHome: boolean,
  video: LessonVideo | null,
): string {
  return html(
    <AppShell
      account="learner@example.test"
      onSignOut={() => {}}
      onHome={withHome ? () => {} : undefined}
    >
      {video ? (
        <VideoLessonView state={videoState(video)} onUseInteractive={() => {}} />
      ) : (
        <p>the question box</p>
      )}
    </AppShell>,
  );
}

export function renderLoading(): string {
  return html(<LearningLoading onCancel={() => {}} />);
}

export function renderStartError(
  title: string,
  message: string,
  withRetry: boolean,
): string {
  return html(
    <ErrorState
      title={title}
      message={message}
      onRetry={withRetry ? () => {} : undefined}
      retryLabel="Try that request again"
    />,
  );
}

export function renderLanding(signedIn: boolean): string {
  return html(
    <Landing
      signedIn={signedIn}
      onStart={() => {}}
      onSignIn={signedIn ? undefined : () => {}}
    />,
  );
}

export function renderAuthScreenAs(mode: "sign-in" | "sign-up"): string {
  return html(<AuthScreen initialMode={mode} />);
}

export function renderShellWithBrand(withBrand: boolean, wide: boolean): string {
  return html(
    <AppShell
      account={null}
      onBrand={withBrand ? () => {} : undefined}
      wide={wide}
    >
      <p>content</p>
    </AppShell>,
  );
}

export function renderLoadingAt(progress: LessonProgress | null): string {
  return html(<LearningLoading onCancel={() => {}} progress={progress} />);
}

export function renderModeBar(mode: "text" | "visual"): string {
  return html(<LessonModeBar mode={mode} onSwitch={() => {}} onBack={() => {}} />);
}

export function renderProfile(load: ProfileLoad, account: string | null): string {
  return html(
    <ProfileContent account={account} load={load} onBack={() => {}} onRetry={() => {}} />,
  );
}

export function renderShellWithProfile(withProfile: boolean): string {
  return html(
    <AppShell
      account="learner@example.test"
      onSignOut={() => {}}
      onProfile={withProfile ? () => {} : undefined}
    >
      <p>content</p>
    </AppShell>,
  );
}

export function renderModeChoice(
  lastMode: "text" | "visual" | null,
  answered: number,
  total: number,
): string {
  return html(
    <LearningModeChoice
      plan={{ explanation_style: "diagram-driven" } as unknown as LearningPlan}
      onChoose={() => {}}
      lastMode={lastMode}
      answered={answered}
      total={total}
    />,
  );
}

export function renderProfileWithStart(load: ProfileLoad): string {
  return html(
    <ProfileContent
      account="new@example.test"
      load={load}
      onBack={() => {}}
      onRetry={() => {}}
      onStartLearning={() => {}}
    />,
  );
}

export function renderHome(returning: boolean): string {
  return html(<LearningInput onSubmit={() => {}} busy={false} returning={returning} />);
}

export function renderUnderstands(request: string, concept: ConceptAnalysis): string {
  return html(<MentorUnderstands request={request} concept={concept} />);
}
