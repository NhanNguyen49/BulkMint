import pytest

from identification_validation import identification_warnings


@pytest.mark.parametrize("number", ["OP13-051", "op13-051", " OP13 – 051 ", "ＯＰ１３-０５１"])
def test_one_piece_pattern_is_a_conflict_hint_not_an_automatic_correction(number: str) -> None:
    warnings = identification_warnings("Dragon Ball Super", number)
    assert len(warnings) == 1
    assert "One Piece" in warnings[0]
    assert "alone does not establish" in warnings[0]
    assert identification_warnings("One Piece", number) == []


@pytest.mark.parametrize("number", ["051", "13/051", "OP", "OP-051", "BT1-001", "ABCOP13-051"])
def test_ambiguous_identifiers_do_not_infer_game(number: str) -> None:
    assert identification_warnings("Dragon Ball Super", number) == []
    assert identification_warnings("Digimon", number) == []
    warnings = identification_warnings("Unknown", number)
    assert len(warnings) == 1
    assert "One Piece" not in warnings[0]


@pytest.mark.parametrize(
    ("game", "number"),
    [("Pokemon", "125/197"), ("Magic: The Gathering", "150"),
     ("Yu-Gi-Oh!", "LOB-005"), ("Disney Lorcana", "1/204"),
     ("Digimon", "BT1-001"), ("Dragon Ball Super", "BT1-001")],
)
def test_other_games_are_preserved(game: str, number: str) -> None:
    assert identification_warnings(game, number, text=f"{game} card") == []


def test_game_conflicts_in_generated_text_require_review() -> None:
    assert identification_warnings("One Piece", "OP13-051", text="Dragon Ball Super card")
    assert identification_warnings("Dragon Ball Super", "BT1-001", text="One Piece card")
    assert identification_warnings("Pokemon", "125/197", text="Pokémon card") == []
