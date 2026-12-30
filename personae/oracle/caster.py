"""抽牌。用系统熵源，不经过模型，因此结果不会被角色设定左右。"""

from random import Random, SystemRandom
from typing import Optional

from ..models import Cast, DrawnCard
from .deck import DECK, OMENS

POSITIONS = ("起因", "变故", "余味")


def cast(rng: Optional[Random] = None) -> Cast:
    source = rng or SystemRandom()
    cards = []
    for position, card in zip(POSITIONS, source.sample(DECK, len(POSITIONS)), strict=True):
        inverted = source.random() < 0.5
        cards.append(DrawnCard(position=position, name=card.name, reversed=inverted,
                               meaning=card.reversed if inverted else card.upright))
    return Cast(cards=cards, omens=source.sample(OMENS, 3))
