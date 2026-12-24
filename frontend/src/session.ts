import type { ApiClient } from "./api/client";

/** Why a session request got no useful answer. */
export type Problem = "refused" | "unreachable";

/** What the server said about a session request. Any other answer counts as unreachable. */
export type Answer = "ok" | "unauthorized" | Problem;

export const PROBLEM_MESSAGES: Record<Problem, string> = {
  // The server refuses writes from any address but the app's own.
  refused: "The server refused the request. Check that you opened Runway at its usual address.",
  unreachable: "Can't reach the server. Try again.",
};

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
    if (response.status === 403) return "refused";
    return "unreachable";
  } catch {
    // The request never got an answer.
    return "unreachable";
  }
}
