function required(name: string, value: string | undefined): string {
  if (!value?.trim()) {
    throw new Error(`Missing required environment variable: ${name}`);
  }

  return value.trim();
}

function validateSupabaseUrl(value: string): string {
  let parsed: URL;

  try {
    parsed = new URL(value);
  } catch {
    throw new Error(
      "NEXT_PUBLIC_SUPABASE_URL must be an absolute HTTP(S) URL, for example https://your-project-ref.supabase.co",
    );
  }

  if (!["http:", "https:"].includes(parsed.protocol) || !parsed.hostname) {
    throw new Error("NEXT_PUBLIC_SUPABASE_URL must use http:// or https://");
  }

  if (parsed.pathname !== "/" || parsed.search || parsed.hash) {
    throw new Error(
      "NEXT_PUBLIC_SUPABASE_URL must be the project origin only, without /auth/v1, paths, query strings, or fragments",
    );
  }

  return parsed.origin;
}

function looksLikePlaceholder(value: string): boolean {
  const normalized = value.toLowerCase();
  return (
    normalized.includes("your-") ||
    normalized.includes("placeholder") ||
    normalized.includes("<") ||
    normalized.includes(">")
  );
}

function validatePublishableKey(value: string): string {
  if (looksLikePlaceholder(value)) {
    throw new Error(
      "NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY must be a real Supabase publishable key, not a placeholder",
    );
  }

  if (
    value.startsWith("sb_secret_") ||
    value.startsWith("sb_service_") ||
    value.toLowerCase().includes("service_role")
  ) {
    throw new Error(
      "Secret or service-role Supabase keys must never be exposed through NEXT_PUBLIC_* frontend variables",
    );
  }

  if (value.startsWith("sb_publishable_")) {
    return value;
  }

  if (value.startsWith("eyJ")) {
    const role = readJwtRole(value);
    if (role && role !== "anon") {
      throw new Error(
        "NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY legacy JWT values must be anon keys, not service-role or other elevated keys",
      );
    }

    return value;
  }

  throw new Error(
    "NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY must be a Supabase publishable key beginning with sb_publishable_ or a legacy anon JWT beginning with eyJ",
  );
}

function readJwtRole(value: string): string | null {
  const [, payload] = value.split(".");
  if (!payload) {
    return null;
  }

  try {
    const json = decodeBase64Url(payload);
    const decoded: unknown = JSON.parse(json);

    if (
      typeof decoded === "object" &&
      decoded !== null &&
      "role" in decoded &&
      typeof decoded.role === "string"
    ) {
      return decoded.role;
    }
  } catch {
    return null;
  }

  return null;
}

function decodeBase64Url(value: string): string {
  const base64 = value.replace(/-/g, "+").replace(/_/g, "/");
  const padded = base64.padEnd(base64.length + ((4 - (base64.length % 4)) % 4), "=");

  if (typeof globalThis.atob === "function") {
    return globalThis.atob(padded);
  }

  return Buffer.from(padded, "base64").toString("utf8");
}

export function getSupabaseConfig() {
  const url = required(
    "NEXT_PUBLIC_SUPABASE_URL",
    process.env.NEXT_PUBLIC_SUPABASE_URL,
  );
  const publishableKey = required(
    "NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY or NEXT_PUBLIC_SUPABASE_ANON_KEY",
    process.env.NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY ??
      process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY,
  );

  return {
    publishableKey: validatePublishableKey(publishableKey),
    url: validateSupabaseUrl(url),
  };
}
