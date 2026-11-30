import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, test } from "vitest";

import { PublicEntry, normalizePublicPath } from "./PublicEntry";

afterEach(cleanup);

function renderPublicEntry(pathname: string) {
  return render(
    <PublicEntry
      pathname={pathname}
      sandbox={<p>Checking your demo session...</p>}
    />,
  );
}

test("normalizes only trailing slashes", () => {
  expect(normalizePublicPath("/")).toBe("/");
  expect(normalizePublicPath("/login/")).toBe("/login");
  expect(normalizePublicPath("/sandbox/")).toBe("/sandbox");
  expect(normalizePublicPath("/projects/civicloop/")).toBe("/projects/civicloop");
});

test("dispatches the homepage", () => {
  renderPublicEntry("/");
  expect(
    screen.getByRole("heading", {
      name: "Get your next event campaign ready for review.",
    }),
  ).toBeInTheDocument();
});

test("dispatches the login gateway", () => {
  renderPublicEntry("/login/");
  expect(
    screen.getByRole("heading", {
      name: "Choose how you want to enter CivicLoop.",
    }),
  ).toBeInTheDocument();
});

test("dispatches the authenticated sandbox entry", () => {
  renderPublicEntry("/sandbox");
  expect(screen.getByText("Checking your demo session...")).toBeInTheDocument();
});

test("renders a useful not-found page for unknown public paths", () => {
  renderPublicEntry("/projects/civicloop");
  expect(
    screen.getByRole("heading", { name: "That page is not part of CivicLoop." }),
  ).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Return home" })).toHaveAttribute(
    "href",
    "/",
  );
});

test("homepage offers registration, customer sign-in, and contact", () => {
  renderPublicEntry("/");

  for (const link of screen.getAllByRole("link", { name: "Book a conversation" })) {
    expect(link).toHaveAttribute(
      "href",
      "https://calendar.proton.me/bookings#KkKDMGq1h4GQZfzYq7jvGNFicfShuijjIRF3Wtg8ods=",
    );
  }
  expect(screen.getByRole("link", { name: "Request a demo" })).toHaveAttribute(
    "href",
    "/register",
  );
  expect(screen.getByRole("link", { name: "Sign in to your demo" })).toHaveAttribute(
    "href",
    "/customer-login",
  );
  expect(screen.getByRole("link", { name: "Read the architecture" })).toHaveAttribute(
    "href",
    "https://github.com/karthik-kannan-product/CivicLoop/blob/main/docs/production-architecture.md",
  );
  expect(screen.getByText("Live")).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Press & FAQ" })).toHaveAttribute("href", "/press");
  expect(screen.getByText("Owner pilot")).toBeInTheDocument();
  expect(screen.getByText("Planned")).toBeInTheDocument();
  expect(
    screen.getByText(/The demo uses fictional campaign data/),
  ).toBeInTheDocument();
  expect(
    screen.getByText(/Sending and publishing are disabled/),
  ).toBeInTheDocument();
});

test("login gateway separates sandbox and owner identities", () => {
  renderPublicEntry("/login");

  expect(
    screen.getByText(/Sandbox and owner identities are separate/),
  ).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Sign in to your demo" })).toHaveAttribute(
    "href",
    "/customer-login",
  );
  expect(
    screen.getByRole("link", { name: "Open owner administration" }),
  ).toHaveAttribute("href", "/admin/security");
  expect(screen.queryByLabelText(/password/i)).not.toBeInTheDocument();
});

test("external homepage actions use safe new-tab attributes", () => {
  renderPublicEntry("/");
  for (const name of [
    "Book a conversation",
    "Read the architecture",
    "View the source",
  ]) {
    for (const link of screen.getAllByRole("link", { name })) {
      expect(link).toHaveAttribute("target", "_blank");
      expect(link).toHaveAttribute("rel", "noopener noreferrer");
    }
  }
});
