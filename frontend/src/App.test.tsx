import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { App } from "./App";
import { createApiClient } from "./api/client";

const UNREACHABLE = "Can't reach the server. Try again.";
const REFUSED =
  "The server refused the request. Check that you opened Runway at its usual address.";

/** Answers each request to /api/session by its method. A missing method is unreachable. */
function clientAnswering(answers: Partial<Record<string, () => Response>>) {
  return createApiClient("http://localhost", (input, init) => {
    const request = new Request(input, init);
    const answer = answers[request.method];
    return answer !== undefined && new URL(request.url).pathname === "/api/session"
      ? Promise.resolve(answer())
      : Promise.reject(new TypeError("Failed to fetch"));
  });
}

function noContent() {
  return new Response(null, { status: 204 });
}

function refused(status: number, detail: string) {
  return new Response(JSON.stringify({ detail }), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function unauthorized(detail: string) {
  return refused(401, detail);
}

async function submitPassword() {
  fireEvent.change(await screen.findByLabelText(/password/i), {
    target: { value: "fake-password-one" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
}

describe("App", () => {
  it("shows the sign-in screen when signed out", async () => {
    render(<App client={clientAnswering({ GET: () => unauthorized("not_signed_in") })} />);
    expect(await screen.findByLabelText(/password/i)).toHaveAttribute("type", "password");
    expect(screen.getByRole("button", { name: "Sign in" })).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("shows the home screen when signed in", async () => {
    render(<App client={clientAnswering({ GET: noContent })} />);
    expect(await screen.findByText("No accounts yet")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Sign out" })).toBeInTheDocument();
    expect(screen.queryByLabelText(/password/i)).not.toBeInTheDocument();
  });

  it("says when the password is wrong", async () => {
    const client = clientAnswering({
      GET: () => unauthorized("not_signed_in"),
      POST: () => unauthorized("wrong_password"),
    });
    render(<App client={client} />);
    await submitPassword();
    expect(await screen.findByRole("alert")).toHaveTextContent("Wrong password.");
  });

  it.each([
    { problem: "the request fails", answers: {}, message: UNREACHABLE },
    {
      problem: "the server refuses the address",
      answers: { POST: () => refused(403, "wrong_origin") },
      message: REFUSED,
    },
  ])("says why signing in failed when $problem", async ({ answers, message }) => {
    const client = clientAnswering({ GET: () => unauthorized("not_signed_in"), ...answers });
    render(<App client={client} />);
    await submitPassword();
    expect(await screen.findByRole("alert")).toHaveTextContent(message);
  });

  it("stays on the home screen and says so when signing out is refused", async () => {
    const client = clientAnswering({
      GET: noContent,
      DELETE: () => refused(403, "wrong_origin"),
    });
    render(<App client={client} />);
    fireEvent.click(await screen.findByRole("button", { name: "Sign out" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(REFUSED);
    expect(screen.getByText("No accounts yet")).toBeInTheDocument();
  });

  it("stays on the home screen and says so when signing out can't reach the server", async () => {
    render(<App client={clientAnswering({ GET: noContent })} />);
    fireEvent.click(await screen.findByRole("button", { name: "Sign out" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(UNREACHABLE);
    expect(screen.getByText("No accounts yet")).toBeInTheDocument();
    expect(screen.queryByLabelText(/password/i)).not.toBeInTheDocument();
  });

  it("shows the sign-in screen when signing out finds the session already ended", async () => {
    const client = clientAnswering({
      GET: noContent,
      DELETE: () => unauthorized("not_signed_in"),
    });
    render(<App client={client} />);
    fireEvent.click(await screen.findByRole("button", { name: "Sign out" }));
    expect(await screen.findByLabelText(/password/i)).toBeInTheDocument();
    expect(screen.queryByText("No accounts yet")).not.toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("shows the sign-in screen and says so when loading can't reach the server", async () => {
    render(<App client={clientAnswering({})} />);
    expect(await screen.findByRole("alert")).toHaveTextContent(UNREACHABLE);
    expect(screen.getByLabelText(/password/i)).toBeInTheDocument();
  });
});
