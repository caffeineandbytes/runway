import { useEffect, useState } from "react";

import { type ApiClient, createApiClient } from "./api/client";
import { HomeScreen } from "./HomeScreen";
import { getSession, PROBLEM_MESSAGES } from "./session";
import { SignInScreen } from "./SignInScreen";

type Screen = { name: "loading" } | { name: "sign-in"; error: string | null } | { name: "home" };

export function App({ client }: { client?: ApiClient }) {
  // Made once, so every screen shares one client.
  const [api] = useState(() => client ?? createApiClient());
  const [screen, setScreen] = useState<Screen>({ name: "loading" });

  useEffect(() => {
    let cancelled = false;
    void getSession(api).then((answer) => {
      if (cancelled) return;
      if (answer === "ok") {
        setScreen({ name: "home" });
      } else {
        const error = answer === "unauthorized" ? null : PROBLEM_MESSAGES[answer];
        setScreen({ name: "sign-in", error });
      }
    });
    return () => {
      cancelled = true;
    };
  }, [api]);

  switch (screen.name) {
    case "loading":
      return (
        <main>
          <h1>Runway</h1>
        </main>
      );
    case "sign-in":
      return (
        <SignInScreen
          api={api}
          initialError={screen.error}
          onSignedIn={() => {
            setScreen({ name: "home" });
          }}
        />
      );
    case "home":
      return (
        <HomeScreen
          api={api}
          onSignedOut={() => {
            setScreen({ name: "sign-in", error: null });
          }}
        />
      );
  }
}
