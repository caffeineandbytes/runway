import type { ApiClient } from "./api/client";

export const UNREACHABLE = "Can't reach the server. Try again.";

/** What the server said about a session request. Any other answer counts as unreachable. */
export type Answer = "ok" | "unauthorized" | "unreachable";

export function getSession(api: ApiClient) {
  return answerTo(api.GET("/api/session"));
}

export function signIn(api: ApiClient, password: string) {
  return answerTo(api.POST("/api/session", { body: { password } }));
}

export function signOut(api: ApiClient) {
  return answerTo(api.DELETE("/api/session"));
}

// Goes by the status, because the client reports every other failure the same way as a 401.
async function answerTo(request: Promise<{ response: Response }>): Promise<Answer> {
  try {
    const { response } = await request;
    if (response.status === 204) return "ok";
    if (response.status === 401) return "unauthorized";
    return "unreachable";
  } catch {
    // The request never got an answer.
    return "unreachable";
  }
}
