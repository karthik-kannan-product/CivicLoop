import type { Actor } from "../types";

type SessionUser = {
  display_name: string;
  role: "operator" | "approver";
  administrator?: boolean;
  customer_demo?: boolean;
};

type Props = {
  actors: Actor[];
  actor: string;
  busy: boolean;
  deploymentMode?: "server" | "browser_local";
  onActorChange: (actor: string) => void;
  onReset: () => void;
  sessionUser?: SessionUser;
  onLogout?: () => void;
  ownerEvent?: boolean;
};

export function WorkspaceHeader({
  actors,
  actor,
  busy,
  deploymentMode,
  onActorChange,
  onReset,
  sessionUser,
  onLogout,
  ownerEvent = false,
}: Props) {
  const serverWorkspace = deploymentMode === "server" && sessionUser;
  return (
    <header className="topbar">
      <div className="brand">
        <span className="brand__mark" aria-hidden="true">
          CL
        </span>
        <div>
          <p className="brand__name">CivicLoop</p>
          <p className="brand__context">
            {ownerEvent ? "LaunchLoop · owner event workspace" : deploymentMode === "browser_local"
              ? "LaunchLoop · browser-local simulation"
              : "LaunchLoop · authenticated demo workspace"}
          </p>
        </div>
      </div>
      <div className="topbar__actions">
        {serverWorkspace ? (
          <>
            <div className="session-user">
              <span>{sessionUser.display_name}</span>
              <strong>{sessionUser.role}</strong>
            </div>
            {sessionUser.administrator && (
              <a className="button button--quiet" href="/admin/integrations">Administration</a>
            )}
            {sessionUser.customer_demo && (
              <label className="persona">
                <span>Simulated demo role</span>
                <select value={actor} onChange={(event) => onActorChange(event.target.value)}>
                  {actors.map((item) => (
                    <option key={item.slug} value={item.slug}>{item.display_name} · {item.role}</option>
                  ))}
                </select>
              </label>
            )}
            {sessionUser.role === "operator" && !sessionUser.administrator && !sessionUser.customer_demo && (
              <button className="button button--quiet" disabled={busy} onClick={onReset}>
                Reset workspace
              </button>
            )}
            <button className="button button--quiet" disabled={busy} onClick={onLogout}>
              Log out
            </button>
          </>
        ) : (
          <>
            {deploymentMode === "browser_local" && (
              <a className="button button--quiet" href="https://civicloop.karthikkannan.ca/">
                CivicLoop product and live pilot
              </a>
            )}
            <label className="persona">
              <span>Demo persona</span>
              <select
                aria-label="Demo persona"
                value={actor}
                onChange={(event) => onActorChange(event.target.value)}
              >
                {actors.map((item) => (
                  <option key={item.slug} value={item.slug}>
                    {item.display_name} · {item.role}
                  </option>
                ))}
              </select>
            </label>
            <button className="button button--quiet" disabled={busy} onClick={onReset}>
              Reset demo
            </button>
          </>
        )}
      </div>
    </header>
  );
}
