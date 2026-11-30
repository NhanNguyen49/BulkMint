"use client";

import type { ReactNode } from "react";
import Image from "next/image";

import {
  crewStateLabel,
  felixCrewState,
  identificationCrewState,
  type CrewJobState,
  type CrewState,
} from "@/lib/ai-crew";
import type { CardAnalysisResult } from "@/types/cards";

type MascotProps = { size?: "small" | "large" };

function PixelMascot({
  asset,
  size = "small",
}: MascotProps & { asset: string }) {
  return (
    <span className={`crew-mascot crew-mascot-${size}`} aria-hidden="true">
      <Image src={`/crew/${asset}.svg`} alt="" width={64} height={64} priority={size === "large"} />
    </span>
  );
}

export function CaptainMintMascot(props: MascotProps) {
  return <PixelMascot asset="captain-mint" {...props} />;
}

export function OllieMascot(props: MascotProps) {
  return <PixelMascot asset="ollie" {...props} />;
}

export function FelixMascot(props: MascotProps) {
  return <PixelMascot asset="felix" {...props} />;
}

export function RocketMascot(props: MascotProps) {
  return <PixelMascot asset="rocket" {...props} />;
}

export function LunaMascot(props: MascotProps) {
  return <PixelMascot asset="luna" {...props} />;
}

type CrewMemberProps = {
  name: string;
  role: string;
  description: string;
  state: CrewState;
  mascot: ReactNode;
};

export function CrewMember({ name, role, description, state, mascot }: CrewMemberProps) {
  return (
    <article className={`crew-member crew-state-${state}`}>
      <div className="crew-member-mascot">{mascot}</div>
      <div className="crew-member-copy">
        <div className="crew-member-heading">
          <h3>{name}</h3>
          <span className="crew-state-label">
            {state === "active" && <span className="crew-working-mark" aria-hidden="true" />}
            {crewStateLabel(state)}
          </span>
        </div>
        <p className="crew-member-role">{role}</p>
        <p className="crew-member-description">{description}</p>
      </div>
    </article>
  );
}

type AiCrewPanelProps = {
  identificationState?: CrewJobState;
  identificationResult?: CardAnalysisResult | null;
  listingState?: CrewState;
  rocketState?: CrewState;
  batchIdentificationActive?: boolean;
};

export function AiCrewPanel({
  identificationState = null,
  identificationResult = null,
  listingState = "idle",
  rocketState = "idle",
  batchIdentificationActive = false,
}: AiCrewPanelProps) {
  const ollieState = identificationCrewState(identificationState, identificationResult);
  const effectiveOllieState = batchIdentificationActive ? "active" : ollieState;
  const felixState = batchIdentificationActive ? "active" : felixCrewState(identificationState, identificationResult);
  const lunaState = listingState;
  const captainState =
    effectiveOllieState === "active" || lunaState === "active" || rocketState === "active"
      ? "active"
      : ollieState === "failed" || lunaState === "failed" || rocketState === "failed"
        ? "failed"
        : ollieState === "review" || felixState === "review" || lunaState === "review" || rocketState === "review"
          ? "review"
        : ollieState === "completed" || lunaState === "completed" || rocketState === "completed"
          ? "completed"
          : "idle";
  const activeAgent = effectiveOllieState === "active"
    ? { name: "Ollie the Owl", role: "Identification AI", message: batchIdentificationActive ? "Coordinating crop identifications…" : "Identifying the card…", mascot: <OllieMascot size="large" /> }
    : lunaState === "active"
      ? { name: "Luna the Cat", role: "Listing AI", message: "Generating an editable draft…", mascot: <LunaMascot size="large" /> }
      : rocketState === "active"
        ? { name: "Rocket", role: "Pricing", message: "Checking the market-price provider…", mascot: <RocketMascot size="large" /> }
      : null;
  const panelLabel = activeAgent ? "Processing card" : captainState === "review" ? "Review needed" : "Crew standing by";

  return (
    <section className="ai-crew-panel" aria-labelledby="ai-crew-heading">
      <div className="ai-crew-header">
        <div>
          <p className="eyebrow">✦ AI Crew</p>
          <h2 id="ai-crew-heading">{panelLabel}</h2>
        </div>
        <span className="crew-live-indicator"><span /> Human review stays in control</span>
      </div>
      <div className={`crew-hero ${activeAgent ? "crew-hero-active" : ""}`}>
        <div className="crew-hero-art">
          {activeAgent && <span className="crew-scan-beam" aria-hidden="true" />}
          {activeAgent?.mascot ?? <CaptainMintMascot size="large" />}
        </div>
        <div className="crew-hero-copy">
          <span className="crew-hero-name">{activeAgent?.name ?? "Captain Mint"}</span>
          <span className="crew-hero-role">{activeAgent?.role ?? "Orchestrator"}</span>
          <p>
            {activeAgent && <span className="crew-working-mark" aria-hidden="true" />}
            {activeAgent?.message ?? "Ready for a card image or saved-card workflow."}
          </p>
          <div className="crew-progress-rail" aria-label="Workflow status">
            {[captainState, effectiveOllieState, felixState, rocketState, lunaState].map((state, index) => (
              <span
                key={`crew-step-${index}`}
                className={`crew-progress-dot crew-state-${state}`}
              />
            ))}
          </div>
        </div>
      </div>
      <div className="ai-crew-grid">
        <CrewMember
          name="Captain Mint"
          role="Orchestrator"
          description="Coordinates the workflow; not an independent model."
          state={captainState}
          mascot={<CaptainMintMascot size="large" />}
        />
        <CrewMember
          name="Ollie"
          role="Identification"
          description="Reads the card image and returns structured evidence."
          state={effectiveOllieState}
          mascot={<OllieMascot size="large" />}
        />
        <CrewMember
          name="Felix"
          role="Condition"
          description="Visual estimate from Ollie's card crop; confirm the back and edit before listing."
          state={felixState}
          mascot={<FelixMascot size="large" />}
        />
        <CrewMember
          name="Rocket"
          role="Pricing"
          description="Manual pricing stays available; market research needs a verified provider result."
          state={rocketState}
          mascot={<RocketMascot size="large" />}
        />
        <CrewMember
          name="Luna"
          role="Listing drafts"
          description="Creates editable drafts after a saved card is selected."
          state={lunaState}
          mascot={<LunaMascot size="large" />}
        />
      </div>
    </section>
  );
}

export function ListingCrewStatus({ state }: { state: CrewState }) {
  return (
    <div className={`listing-crew-status crew-state-${state}`} role="status">
      <LunaMascot />
      <span><strong>Luna</strong> · {crewStateLabel(state)}</span>
    </div>
  );
}
