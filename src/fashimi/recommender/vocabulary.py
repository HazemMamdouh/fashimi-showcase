"""Kinds of clothes and how formal each one usually is: 0 is the gym, 1 is a gala."""

import colorsys

FORMALITY: dict[str, dict[str, float]] = {
    "top": {
        "t-shirt": 0.25, "tank top": 0.15, "polo shirt": 0.45, "button-up shirt": 0.65, "pleated tuxedo shirt": 0.95, "blouse": 0.65,
        "striped top": 0.35, "sweater": 0.45, "hoodie": 0.15, "sports top": 0.05,
    },
    "outerwear": {
        "blazer": 0.8, "tuxedo jacket": 0.95, "cardigan": 0.45, "denim jacket": 0.3, "leather jacket": 0.4, "bomber jacket": 0.25,
        "puffer jacket": 0.2, "trench coat": 0.7, "wool coat": 0.75,
    },
    "bottom": {
        "jeans": 0.35, "chino trousers": 0.55, "dress trousers": 0.8, "tuxedo trousers with a satin waistband": 0.95, "cargo trousers": 0.15, "joggers": 0.08,
        "leggings": 0.1, "shorts": 0.15, "mini skirt": 0.4, "pencil skirt": 0.7, "pleated skirt": 0.6,
    },
    "one_piece": {"summer dress": 0.45, "midi dress": 0.6, "evening gown": 1.0, "jumpsuit": 0.55},
    "footwear": {
        "sneakers": 0.2, "running shoes": 0.05, "ankle boots": 0.45, "loafers": 0.65, "oxford shoes": 0.85,
        "high heels": 0.8, "sandals": 0.2,
    },
    "headwear": {"hat": 0.3, "beanie": 0.2},
    "accessory": {
        "handbag": 0.5, "backpack": 0.15, "scarf": 0.45, "bow tie": 0.95, "cummerbund": 0.95, "necktie": 0.8,
        "wristwatch": 0.7, "belt": 0.5, "sunglasses": 0.2,
    },
    "activewear": {"sports top": 0.05, "leggings": 0.1},
    "sportswear": {"sports top": 0.05, "tracksuit": 0.08},
    "loungewear": {"pyjamas": 0.0, "hoodie": 0.15},
}  # fmt: skip


def hsv(value: str) -> tuple[float, float, float]:
    r, g, b = (int(value[i : i + 2], 16) / 255 for i in (1, 3, 5))
    return colorsys.rgb_to_hsv(r, g, b)
