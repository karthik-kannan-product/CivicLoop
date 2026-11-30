import type { ReactNode } from "react";

import "./public-home.css";

const BOOKING_URL =
  "https://calendar.proton.me/bookings#KkKDMGq1h4GQZfzYq7jvGNFicfShuijjIRF3Wtg8ods=";
const GITHUB_URL = "https://github.com/karthik-kannan-product/CivicLoop";
const ARCHITECTURE_URL = `${GITHUB_URL}/blob/main/docs/production-architecture.md`;

const steps = [
  ["Confirm event details", "Fill in the venue, arrival instructions and other facts your guests need."],
  ["Prepare the campaign", "Review a sample invitation, reminder, social post and audience recommendation together."],
  ["Approve the package", "Switch to the demo reviewer, make a decision, and return to your saved receipt later."],
];

const availability = [
  {
    status: "Live",
    title: "Customer demo",
    body: "Explore LaunchLoop in your own workspace using a fictional event. Your team can see how campaign preparation and review fit together.",
  },
  {
    status: "Owner pilot",
    title: "Hermes and monitoring",
    body: "Authorized owners can inspect Hermes proposals, run evaluations, and review activity. The pilot has verified Eventbrite and Iterable drafts. Live connector writes are currently disabled.",
  },
  {
    status: "Planned",
    title: "More nonprofit workflows",
    body: "Membership, sponsor, engagement, and reporting workflows are on the roadmap.",
  },
];

function ExternalLink({
  href,
  children,
  className = "public-link",
}: {
  href: string;
  children: ReactNode;
  className?: string;
}) {
  return (
    <a className={className} href={href} target="_blank" rel="noopener noreferrer">
      {children}
    </a>
  );
}

export function PublicHome() {
  return (
    <div className="public-page civic-home">
      <a className="civic-home__skip button" href="#main-content">Skip to content</a>
      <header className="public-nav">
        <a className="public-brand" href="/">CivicLoop</a>
        <nav aria-label="Primary navigation">
          <a className="public-link" href="#availability">What’s available</a>
          <ExternalLink href={ARCHITECTURE_URL}>Read the architecture</ExternalLink>
          <a className="public-link" href="/press">Press &amp; FAQ</a>
          <a className="public-link" href="/login">Log in</a>
        </nav>
      </header>

      <main id="main-content" tabIndex={-1}>
        <section className="public-hero civic-home__hero" aria-labelledby="public-title">
          <div>
            <p className="civic-home__label">Open-source tools for nonprofit teams</p>
            <h1 id="public-title">Get your next event campaign ready for review.</h1>
            <p className="public-hero__lede">
              Event details, email drafts, and approvals often live in different places.
              LaunchLoop brings them together so nonprofit teams can see what’s missing,
              review the exact campaign, and keep a record of the decision.
            </p>
            <div className="public-actions">
              <a className="button button--primary public-cta" href="/register">Request a demo</a>
              <a className="button public-cta public-cta--secondary" href="/customer-login">
                Sign in to your demo
              </a>
            </div>
          </div>

          <aside className="civic-home__journey" aria-labelledby="journey-title">
            <h2 id="journey-title">Try it with a sample event</h2>
            <ol>
              {steps.map(([title, description]) => (
                <li key={title}>
                  <strong>{title}</strong>
                  <span>{description}</span>
                </li>
              ))}
            </ol>
            <p>Demo approvals produce a receipt. Sending and publishing are disabled.</p>
          </aside>
        </section>

        <section className="public-section civic-home__availability" id="availability" aria-labelledby="availability-title">
          <h2 id="availability-title">What’s available today</h2>
          <div className="public-grid">
            {availability.map(({ status, title, body }) => (
              <article className="public-card" key={title}>
                <p className="civic-home__label">{status}</p>
                <h3>{title}</h3>
                <p>{body}</p>
              </article>
            ))}
          </div>
        </section>

        <section className="public-section civic-home__faq" aria-labelledby="faq-title">
          <h2 id="faq-title">Common questions</h2>
          <dl>
            <div>
              <dt>Can I use my own contact list in the demo?</dt>
              <dd>The demo uses fictional campaign data and a sample audience. Recipient imports are disabled.</dd>
            </div>
            <div>
              <dt>Can our organization host CivicLoop?</dt>
              <dd>Yes. The source, Docker setup, and architecture are available on GitHub.</dd>
            </div>
          </dl>
        </section>
      </main>

      <footer className="public-footer">
        <span>CivicLoop</span>
        <nav aria-label="Footer navigation">
          <ExternalLink href={BOOKING_URL}>Book a conversation</ExternalLink>
          <ExternalLink href={GITHUB_URL}>View the source</ExternalLink>
        </nav>
      </footer>
    </div>
  );
}
