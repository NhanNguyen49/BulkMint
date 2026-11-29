import { authenticatedApiFetch } from "./authenticated-fetch";
import { apiError } from "./client";
import type { ListingDraft } from "@/types/listings";

export type MarketVariant = {
  id: string;
  card_name: string;
  set_name: string;
  card_number: string;
  condition: string;
  printing: string;
  language: string;
  price_amount: string;
  currency: "USD";
  source: "JustTCG";
  price_kind: "provider_reported_market";
  observed_at: string;
  retrieved_at: string;
};

export type MarketLookup = {
  status: "available" | "unconfigured" | "unsupported" | "unmatched" | "ambiguous" | "rate_limited" | "provider_error";
  variants: MarketVariant[];
  message: string;
};

export async function fetchMarketPrice(cardId: string): Promise<MarketLookup> {
  const response = await authenticatedApiFetch(`/cards/${cardId}/market-price`);
  if (!response.ok) throw await apiError(response, "Unable to check market pricing");
  return response.json() as Promise<MarketLookup>;
}

export async function acceptMarketPrice(draftId: string, variantId: string): Promise<ListingDraft> {
  const response = await authenticatedApiFetch(`/listing-drafts/${draftId}/accept-market-price`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ variant_id: variantId }),
  });
  if (!response.ok) throw await apiError(response, "Unable to accept market price");
  return response.json() as Promise<ListingDraft>;
}
