import type { ReactNode } from "react";

import { LoginGateway } from "./LoginGateway";
import { PublicHome } from "./PublicHome";
import { PublicNotFound } from "./PublicNotFound";
import { RegisterDemo } from "./RegisterDemo";

export function normalizePublicPath(pathname: string) {
  if (pathname === "/") return pathname;
  return pathname.replace(/\/+$/, "") || "/";
}

export function PublicEntry({
  pathname,
  sandbox,
  customer,
}: {
  pathname: string;
  sandbox: ReactNode;
  customer?: ReactNode;
}) {
  switch (normalizePublicPath(pathname)) {
    case "/":
      return <PublicHome />;
    case "/login":
      return <LoginGateway />;
    case "/register":
      return <RegisterDemo />;
    case "/customer-login":
      return customer ?? sandbox;
    case "/sandbox":
      return sandbox;
    default:
      return <PublicNotFound />;
  }
}
