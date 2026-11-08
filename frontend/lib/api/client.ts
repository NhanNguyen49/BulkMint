import { AuthenticationRequiredError } from "./authenticated-fetch";

export { apiError, ApiResponseError, reportUnexpectedError } from "./error-handling";

export function errorMessage(error: unknown, fallback: string): string {
  if (error instanceof AuthenticationRequiredError) {
    return "Log in before continuing.";
  }
  return error instanceof Error ? error.message : fallback;
}
