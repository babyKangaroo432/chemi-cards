from __future__ import annotations

import copy
import json
import random
from pathlib import Path
from typing import Any


class EngineError(ValueError):
    """Raised when a player attempts an illegal bond or reaction."""


def load_rules(data_dir: Path) -> dict[str, dict[str, Any]]:
    elements = json.loads((data_dir / "elements.json").read_text(encoding="utf-8"))["elements"]
    molecules = json.loads((data_dir / "molecules.json").read_text(encoding="utf-8"))["molecules"]
    reactions = json.loads((data_dir / "reactions.json").read_text(encoding="utf-8"))["reactions"]
    return {
        "elements": {item["id"]: item for item in elements},
        "molecules": {item["id"]: item for item in molecules},
        "reactions": {item["id"]: item for item in reactions},
    }


def _has_counts(pool: dict[str, int], required: dict[str, int]) -> bool:
    return all(pool.get(key, 0) >= qty for key, qty in required.items())


def _add_counts(pool: dict[str, int], delta: dict[str, int]) -> None:
    for key, qty in delta.items():
        new_val = pool.get(key, 0) + qty
        if new_val > 0:
            pool[key] = new_val
        else:
            pool.pop(key, None)


def _sub_counts(pool: dict[str, int], delta: dict[str, int]) -> None:
    if not _has_counts(pool, delta):
        raise EngineError("Insufficient items in pool.")
    for key, qty in delta.items():
        new_val = pool[key] - qty
        if new_val > 0:
            pool[key] = new_val
        else:
            pool.pop(key, None)


def _make_player(deck: list[str]) -> dict[str, Any]:
    return {
        "hp": 30,
        "shield": 0,
        "energy": 2,
        "hand": [],
        "beaker": {},
        "bench": {},
        "deck": list(deck),
        "discard": [],
    }


def new_game(deck_cards: list[str], seed: int | None = None) -> dict[str, Any]:
    rng = random.Random(seed)
    p1_deck = list(deck_cards)
    p2_deck = list(deck_cards)
    rng.shuffle(p1_deck)
    rng.shuffle(p2_deck)
    return {
        "turn": 0,
        "active": "player",
        "combo_count": 0,
        "players": {
            "player": _make_player(p1_deck),
            "opponent": _make_player(p2_deck),
        },
        "log": [],
    }


def _draw_one(player: dict[str, Any], rng: random.Random) -> bool:
    if not player["deck"]:
        if not player["discard"]:
            return False
        player["deck"] = list(player["discard"])
        player["discard"].clear()
        rng.shuffle(player["deck"])
    player["hand"].append(player["deck"].pop())
    return True


def start_turn(state: dict[str, Any], draw_to: int = 5, seed: int | None = None) -> dict[str, Any]:
    nxt = copy.deepcopy(state)
    rng = random.Random(seed if seed is not None else nxt["turn"])
    active_id = nxt["active"]
    player = nxt["players"][active_id]

    nxt["turn"] += 1
    nxt["combo_count"] = 0
    player["energy"] = 2

    while len(player["hand"]) < draw_to:
        if not _draw_one(player, rng):
            break
    return nxt


def move_element_to_beaker(state: dict[str, Any], card_id: str) -> dict[str, Any]:
    nxt = copy.deepcopy(state)
    player = nxt["players"][nxt["active"]]
    if card_id not in player["hand"]:
        raise EngineError(f"{card_id} not in hand.")
    player["hand"].remove(card_id)
    _add_counts(player["beaker"], {card_id: 1})
    return nxt


def available_bonds(beaker: dict[str, int], rules: dict[str, dict[str, Any]]) -> list[str]:
    return [
        mol_id
        for mol_id, mol in rules["molecules"].items()
        if _has_counts(beaker, mol["atoms"])
    ]


def _apply_effect(
    attacker: dict[str, Any],
    defender: dict[str, Any],
    effect_type: str,
    value: int,
    multiplier: float = 1.0,
    rng: random.Random | None = None,
) -> None:
    scaled = int(round(value * multiplier))
    if effect_type == "damage":
        absorbed = min(defender["shield"], scaled)
        defender["shield"] -= absorbed
        defender["hp"] = max(0, defender["hp"] - (scaled - absorbed))
    elif effect_type == "pierce_shield":
        defender["shield"] = max(0, defender["shield"] - scaled)
    elif effect_type == "shield":
        attacker["shield"] += scaled
    elif effect_type == "energy":
        attacker["energy"] += value
    elif effect_type == "draw":
        local_rng = rng or random.Random(0)
        for _ in range(value):
            _draw_one(attacker, local_rng)


def bond_molecule(state: dict[str, Any], molecule_id: str, rules: dict[str, dict[str, Any]]) -> dict[str, Any]:
    mol = rules["molecules"].get(molecule_id)
    if not mol:
        raise EngineError(f"Unknown molecule: {molecule_id}")

    nxt = copy.deepcopy(state)
    active_id = nxt["active"]
    enemy_id = "opponent" if active_id == "player" else "player"
    player = nxt["players"][active_id]
    enemy = nxt["players"][enemy_id]

    _sub_counts(player["beaker"], mol["atoms"])
    _add_counts(player["bench"], {molecule_id: 1})

    on_bond = mol.get("on_bond")
    if on_bond:
        _apply_effect(player, enemy, on_bond["type"], on_bond["value"])

    nxt["log"].append(f"{active_id} bonded {molecule_id}")
    return nxt


def resolve_reaction(state: dict[str, Any], reaction_id: str, rules: dict[str, dict[str, Any]]) -> dict[str, Any]:
    rxn = rules["reactions"].get(reaction_id)
    if not rxn:
        raise EngineError(f"Unknown reaction: {reaction_id}")

    nxt = copy.deepcopy(state)
    active_id = nxt["active"]
    enemy_id = "opponent" if active_id == "player" else "player"
    player = nxt["players"][active_id]
    enemy = nxt["players"][enemy_id]

    catalyst = rxn["catalyst"]
    if player["energy"] < 1:
        raise EngineError("Not enough energy to react.")
    if catalyst not in player["hand"]:
        raise EngineError(f"Missing catalyst {catalyst} in hand.")

    _sub_counts(player["bench"], rxn["inputs"])
    player["hand"].remove(catalyst)
    player["discard"].append(catalyst)
    player["energy"] -= 1

    nxt["combo_count"] += 1
    multiplier = 1.0 + 0.5 * (nxt["combo_count"] - 1)

    for eff in rxn.get("effects", []):
        _apply_effect(player, enemy, eff["type"], eff["value"], multiplier=multiplier)

    byproducts = rxn.get("byproducts", {})
    if byproducts:
        _add_counts(player["bench"], byproducts)

    nxt["log"].append(f"{active_id} triggered {reaction_id} (x{nxt['combo_count']})")
    return nxt


def end_turn(state: dict[str, Any]) -> dict[str, Any]:
    nxt = copy.deepcopy(state)
    active_id = nxt["active"]
    player = nxt["players"][active_id]
    player["discard"].extend(player["hand"])
    player["hand"].clear()
    nxt["combo_count"] = 0
    nxt["active"] = "opponent" if active_id == "player" else "player"
    return nxt


def check_winner(state: dict[str, Any]) -> str | None:
    if state["players"]["opponent"]["hp"] <= 0:
        return "player"
    if state["players"]["player"]["hp"] <= 0:
        return "opponent"
    return None
