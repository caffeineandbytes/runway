import { useEffect, useState } from "react";

import { type ApiClient, createApiClient } from "./api/client";

type HealthState = { kind: "loading" } | { kind: "ok"; status: string } | { kind: "error" };

export function App({ client }: { client?: ApiClient }) {
  const [health, setHealth] = useState<HealthState>({ kind: "loading" });

  useEffect(() => {
    const api = client ?? createApiClient();
    let cancelled = false;
    api
      .GET("/api/health")
      .then(({ data }) => {
        if (!cancelled) {
          setHealth(data ? { kind: "ok", status: data.status } : { kind: "error" });
        }
      })
      .catch(() => {
        if (!cancelled) {
          setHealth({ kind: "error" });
        }
      });
    return () => {
      cancelled = true;
    };
  }, [client]);

  return (
    <main>
      <h1>Runway</h1>
      <p>
        API health:{" "}
        <output aria-label="API health">
          {health.kind === "loading" ? "checking…" : health.kind === "ok" ? health.status : "unreachable"}
        </output>
      </p>
    </main>
  );
}
