import createClient, { type Client } from "openapi-fetch";

import type { paths } from "./schema";

export type ApiClient = Client<paths>;

/** Typed API client. Request and response types come only from the generated schema. */
export function createApiClient(
  baseUrl: string = globalThis.location.origin,
  fetchImpl?: typeof globalThis.fetch,
): ApiClient {
  return createClient<paths>({ baseUrl, ...(fetchImpl ? { fetch: fetchImpl } : {}) });
}
