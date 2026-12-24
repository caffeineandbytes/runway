import { useState } from "react";

import type { ApiClient } from "./api/client";
import { PROBLEM_MESSAGES, signOut } from "./session";

interface Props {
  api: ApiClient;
  onSignedOut: () => void;
}

export function HomeScreen({ api, onSignedOut }: Props) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function handleSignOut() {
    setBusy(true);
    setError(null);
    const answer = await signOut(api);
    if (answer === "refused" || answer === "unreachable") {
      setError(PROBLEM_MESSAGES[answer]);
      setBusy(false);
      return;
    }
    // "unauthorized" means the session had already ended, so this device is signed out too.
    onSignedOut();
  }

  return (
    <main>
      <h1>Runway</h1>
      <p>No accounts yet</p>
      <button type="button" disabled={busy} onClick={() => void handleSignOut()}>
        Sign out
      </button>
      {error !== null && <p role="alert">{error}</p>}
    </main>
  );
}
