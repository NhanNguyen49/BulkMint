import type { AuthError, Session } from "@supabase/supabase-js";

export const INITIAL_SESSION_TIMEOUT_MS = 10_000;

type SessionResult = {
  data: { session: Session | null };
  error: AuthError | null;
};

export async function readInitialSession(
  getSession: () => Promise<SessionResult>,
  timeoutMs = INITIAL_SESSION_TIMEOUT_MS,
): Promise<Session | null> {
  let timeoutId: ReturnType<typeof setTimeout> | undefined;

  try {
    const result = await Promise.race([
      getSession(),
      new Promise<never>((_, reject) => {
        timeoutId = setTimeout(() => {
          reject(new Error("Session check timed out. Check the Supabase connection."));
        }, timeoutMs);
      }),
    ]);

    if (result.error) {
      throw new Error(`Unable to check Supabase session: ${result.error.message}`);
    }

    return result.data.session;
  } finally {
    if (timeoutId !== undefined) {
      clearTimeout(timeoutId);
    }
  }
}
