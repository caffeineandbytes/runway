import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { App } from "./App";
import { createApiClient } from "./api/client";

function clientReturning(response: Response) {
  return createApiClient("http://localhost", () => Promise.resolve(response));
}

describe("App", () => {
  it("shows the API health status", async () => {
    const client = clientReturning(
      new Response(JSON.stringify({ status: "ok" }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );
    render(<App client={client} />);
    expect(await screen.findByText("ok")).toBeInTheDocument();
  });

  it("says when the API is unreachable", async () => {
    const client = clientReturning(new Response("", { status: 502 }));
    render(<App client={client} />);
    expect(await screen.findByText("unreachable")).toBeInTheDocument();
  });
});
