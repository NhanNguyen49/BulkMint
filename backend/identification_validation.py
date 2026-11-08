import re
import unicodedata

ONE_PIECE_NUMBER = re.compile(r"OP\s*\d{2}\s*-\s*\d{3}", re.IGNORECASE)
GAME_NAMES = {
    "Pokemon": r"\bpok[eé]mon\b",
    "One Piece": r"\bone\s+piece\b",
    "Magic: The Gathering": r"\bmagic\s*:\s*the\s+gathering\b",
    "Yu-Gi-Oh!": r"\byu[-\s]gi[-\s]oh\b",
    "Disney Lorcana": r"\blorcana\b",
    "Digimon": r"\bdigimon\b",
    "Dragon Ball Super": r"\bdragon\s+ball\s+super\b",
}


def identification_warnings(
    detected_game: str, card_number: str | None, *, text: str = "",
) -> list[str]:
    warnings: list[str] = []
    normalized_number = unicodedata.normalize("NFKC", card_number or "").strip()
    normalized_number = normalized_number.translate(str.maketrans("‐‑–−", "----"))
    if ONE_PIECE_NUMBER.fullmatch(normalized_number) and detected_game != "One Piece":
        warnings.append(
            f"Card number {card_number} resembles a One Piece identifier, but the game is "
            f"{detected_game}. Check visible branding, the exact number, and layout; "
            "the identifier alone does not establish the game."
        )
    if detected_game == "Unknown":
        warnings.append("The game could not be established. Review a clearer image.")
    mentioned_games = [
        game for game, pattern in GAME_NAMES.items()
        if game != detected_game and re.search(pattern, text, re.IGNORECASE)
    ]
    if mentioned_games:
        warnings.append(
            f"Generated text mentions {', '.join(mentioned_games)}, which conflicts with "
            f"the selected game ({detected_game}). Review the identification."
        )
    return warnings


class IdentificationReviewRequired(ValueError):
    def __init__(self, warnings: list[str]) -> None:
        super().__init__("Identification review required: " + " ".join(warnings))


def require_consistent_identification(
    detected_game: str, card_number: str | None, *, text: str = "",
) -> None:
    warnings = identification_warnings(detected_game, card_number, text=text)
    if warnings:
        raise IdentificationReviewRequired(warnings)
