import type { ReactNode } from "react";

/**
 * The frame every screen sits in. No menu: there is one thing to do
 * here, and a menu would only get between the learner and it. There is
 * one way back — Home — offered only while a lesson is on screen.
 *
 * The signed-in learner is named by email, which is what they typed and
 * what they will recognise. Their user id is a UUID that means nothing
 * to them and is the key every row is stored under — it belongs in the
 * developer panel, not in the header.
 */

interface Props {
  /** The signed-in learner's email, or null when nobody is. */
  account: string | null;
  onSignOut?: () => void;
  /**
   * Back to the question box. Omitted where there is nowhere to go back
   * from, so the control is absent rather than inert.
   */
  onHome?: () => void;
  /**
   * Back to the landing page. When given, the wordmark is a button;
   * otherwise it is just a name.
   */
  onBrand?: () => void;
  /** Open the learner's profile. Omitted on the profile page itself. */
  onProfile?: () => void;
  /** A wider page, for the landing page's side-by-side layout. */
  wide?: boolean;
  children: ReactNode;
}

export function AppShell({
  account,
  onSignOut,
  onHome,
  onBrand,
  onProfile,
  wide = false,
  children,
}: Props) {
  return (
    <div className="shell">
      <header className="topbar">
        <div className="brand">
          {onHome && (
            // In the header rather than beside the player, so it is
            // always in the same place and can never sit on top of the
            // video's own controls.
            <button
              type="button"
              className="home-btn"
              onClick={onHome}
              aria-label="Home — ask Mentor something new"
            >
              <span aria-hidden="true">←</span> Home
            </button>
          )}
          {onBrand ? (
            <button
              type="button"
              className="brand-btn"
              onClick={onBrand}
              aria-label="Mentor — about Mentor"
            >
              <span className="brand-mark">MENTOR</span>
              <span className="brand-sub">Adaptive Visual Learning</span>
            </button>
          ) : (
            <>
              <span className="brand-mark">MENTOR</span>
              <span className="brand-sub">Adaptive Visual Learning</span>
            </>
          )}
        </div>
        {account && (
          <div className="learner-tag">
            {onProfile && (
              <button type="button" className="text-btn profile-link" onClick={onProfile}>
                Profile
              </button>
            )}
            <span className="account-email">{account}</span>
            {onSignOut && (
              <button type="button" className="text-btn" onClick={onSignOut}>
                Sign out
              </button>
            )}
          </div>
        )}
      </header>
      <main className={wide ? "main main-wide" : "main"}>{children}</main>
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
