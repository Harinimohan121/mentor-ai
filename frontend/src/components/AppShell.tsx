import type { ReactNode } from "react";

/**
 * The frame every screen sits in. No navigation: there is one thing to
 * do here, and a menu would only get between the learner and it.
 */

interface Props {
  learnerId: string | null;
  children: ReactNode;
}

export function AppShell({ learnerId, children }: Props) {
  return (
    <div className="shell">
      <header className="topbar">
        <div className="brand">
          <span className="brand-mark">MENTOR</span>
          <span className="brand-sub">Adaptive Visual Learning</span>
        </div>
        {learnerId && (
          <div className="learner-tag">
            <span>Learner</span>
            <code>{learnerId}</code>
          </div>
        )}
      </header>
      <main className="main">{children}</main>
    </div>
  );
}

interface ErrorProps {
  title: string;
  message: string;
  onRetry?: () => void;
  retryLabel?: string;
}

export function ErrorState({
  title,
  message,
  onRetry,
  retryLabel = "Try again",
}: ErrorProps) {
  return (
    <div className="error appear" role="alert">
      <span className="error-title">{title}</span>
      <span className="error-body">{message}</span>
      {onRetry && (
        <button
          type="button"
          className="btn btn-secondary"
          style={{ alignSelf: "flex-start" }}
          onClick={onRetry}
        >
          {retryLabel}
        </button>
      )}
    </div>
  );
}
