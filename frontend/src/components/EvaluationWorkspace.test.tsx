import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { EvaluationWorkspace } from "./EvaluationWorkspace";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

test("saves a synthetic case and compares supplied and model results on its version", async () => {
  const respond = (body: unknown, status = 200) => Promise.resolve(new Response(JSON.stringify(body), { status }));
  const fetcher = vi.fn((path: string, init: RequestInit) => {
    if (path.endsWith("/attempts")) return respond({ attempts: [] });
    if (init.method === "GET") return respond({ cases: [], models: [{ id: 7, model: "gpt-test", profile: "test", revision: 2 }] });
    const body = JSON.parse(String(init.body));
    if (!path.endsWith("/run")) return respond({ ...body, id: "saved-version", case_id: "case-id", revision: 1 }, 201);
    const common = { id: body.request_id, latency_ms: 12, input_tokens: 0, output_tokens: 0, cost_microusd: 0 };
    return respond(body.profile_id === null
      ? { ...common, model: null, status: "passed", required_found: true, forbidden_found: false }
      : { ...common, model: "gpt-test", status: "failed", required_found: false, forbidden_found: true }, 201);
  });
  vi.stubGlobal("fetch", fetcher);
  render(<EvaluationWorkspace />);
  const example = screen.getByRole("button", { name: "Load example case" });
  await waitFor(() => expect(example).toBeEnabled());
  fireEvent.click(example);
  fireEvent.click(screen.getByRole("button", { name: "Save case" }));
  const run = await screen.findByRole("button", { name: "Run evaluation" });
  await waitFor(() => expect(run).toBeEnabled());
  fireEvent.change(screen.getByLabelText("Synthetic candidate output"), { target: { value: "Approval is required." } });
  fireEvent.click(run);
  expect(await screen.findByText("Supplied output · passed")).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText("Candidate"), { target: { value: "7" } });
  fireEvent.click(run);
  expect(await screen.findByText("gpt-test · failed")).toBeInTheDocument();
  expect(screen.getByText("Supplied output · passed")).toBeInTheDocument();
  const posted = fetcher.mock.calls.filter(([url]) => url.endsWith("/run"));
  expect(posted.map(([url]) => url)).toEqual(Array(2).fill("/api/v1/evaluation-cases/saved-version/run"));
  expect(JSON.parse(String(posted[1][1].body))).toMatchObject({ profile_id: 7, sample_output: null });
});
