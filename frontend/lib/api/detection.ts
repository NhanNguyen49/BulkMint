import type { CardDetectionResponse } from "@/types/detection";

import { authenticatedApiFetch } from "./authenticated-fetch";
import { apiError } from "./client";

export async function detectCardsInImage(
  file: File,
  options: { debug?: boolean } = {},
): Promise<CardDetectionResponse> {
  const formData = new FormData();
  formData.append("file", file);
  const path = options.debug ? "/detect-cards?debug=true" : "/detect-cards";

  const response = await authenticatedApiFetch(path, {
    method: "POST",
    body: formData,
  });

  if (!response.ok) {
    throw await apiError(response, "Unable to detect cards");
  }

  return response.json() as Promise<CardDetectionResponse>;
}
