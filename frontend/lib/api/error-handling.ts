export class ApiResponseError extends Error {
  readonly status: number;

  constructor(message: string, status: number) {
    super(message);
    this.name = "ApiResponseError";
    this.status = status;
  }
}

export async function apiError(
  response: Response,
  fallback: string,
): Promise<ApiResponseError> {
  let message = `${fallback} (HTTP ${response.status})`;
  try {
    const body: unknown = await response.json();
    if (
      typeof body === "object" &&
      body !== null &&
      "detail" in body &&
      typeof body.detail === "string"
    ) {
      message = body.detail;
    }
  } catch {
    // Use the status-based fallback when the response is not JSON.
  }
  return new ApiResponseError(message, response.status);
}

export function reportUnexpectedError(message: string, error: unknown) {
  if (
    !(error instanceof Error && error.name === "AuthenticationRequiredError") &&
    !(error instanceof ApiResponseError && error.status >= 400 && error.status < 500)
  ) {
    console.error(message, error);
  }
}
