import { useState } from "react";

import type { ApiClient } from "./api/client";
import { PROBLEM_MESSAGES, signIn } from "./session";

interface Props {
  api: ApiClient;
  /** A message to start with, such as why the app couldn't load. */
  initialError: string | null;
  onSignedIn: () => void;
}

export function SignInScreen({ api, initialError, onSignedIn }: Props) {
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(initialError);

  async function submit() {
    setBusy(true);
    setError(null);
    const answer = await signIn(api, password);
    if (answer === "ok") {
      onSignedIn();
      return;
    }
    setError(answer === "unauthorized" ? "Wrong password." : PROBLEM_MESSAGES[answer]);
    setBusy(false);
  }

  return (
    <main>
      <h1>Runway</h1>
      <form
        onSubmit={(event) => {
          // Stops the browser from loading a new page.
          event.preventDefault();
          void submit();
        }}
      >
        <label htmlFor="password">Password</label>
        <input
          id="password"
          name="password"
          type="password"
          autoComplete="current-password"
          value={password}
          onChange={(event) => {
            setPassword(event.target.value);
          }}
        />
        <button type="submit" disabled={busy}>
          Sign in
        </button>
      </form>
      {error !== null && <p role="alert">{error}</p>}
    </main>
  );
}
