export function PriceWarning() {
  return (
    <p
      role="note"
      className="mt-3 rounded-lg border border-amber-700/70 bg-amber-950/30 px-3 py-2 text-sm text-amber-200"
    >
      The listing price is the seller&apos;s asking price. Rocket can suggest a JustTCG provider-reported market price when enabled; it is not a verified sold price. Review the selected variant and your asking price before listing.
    </p>
  );
}
