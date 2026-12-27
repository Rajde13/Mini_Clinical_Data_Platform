"""Reduce a prescription description to generic ingredient names.

"24 HR Metformin hydrochloride 500 MG Extended Release Oral Tablet" -> "metformin"
Combinations are joined in alphabetical order: "amoxicillin / clavulanate".
"""
import re
from typing import NamedTuple

# Products whose names do not state their ingredients.
BRANDS = {
    "jolivette": "norethindrone", "camila": "norethindrone", "errin": "norethindrone",
    "natazia": "dienogest / estradiol", "yaz": "drospirenone / ethinyl estradiol",
    "levora": "ethinyl estradiol / levonorgestrel",
    "seasonique": "ethinyl estradiol / levonorgestrel",
    "trinessa": "ethinyl estradiol / norgestimate",
    "ortho tri-cyclen": "ethinyl estradiol / norgestimate",
    "norinyl": "mestranol / norethindrone",
    "estrostep": "ethinyl estradiol / ferrous fumarate / norethindrone",
    "nuvaring": "ethinyl estradiol / etonogestrel",
    "mirena": "levonorgestrel", "kyleena": "levonorgestrel", "liletta": "levonorgestrel",
    "verzenio": "abemaciclib", "pulmozyme": "dornase alfa",
    "glucophage": "metformin", "glumetza": "metformin", "fortamet": "metformin",
}

# One name for each ingredient that is written in more than one way.
SYNONYMS = {
    "regular insulin": "insulin human", "vitamin b 12": "cyanocobalamin",
    "alendronic acid": "alendronate", "hyaluronidase-oysk": "hyaluronidase",
    "penicillin v": "penicillin v", "albuterol": "albuterol",
}

# Salts matter to these names, so nothing is stripped from them.
KEEP_WHOLE = {
    "sodium chloride", "potassium chloride", "calcium carbonate", "ferrous sulfate",
    "ferrous fumarate", "sodium bicarbonate", "magnesium sulfate", "lithium carbonate",
}

SALTS = {
    "hydrochloride", "hydrocholoride", "hcl", "hydrobromide", "bromide", "bitartrate", "tartrate",
    "maleate", "succinate", "sulfate", "phosphate", "acetate", "propionate", "sodium",
    "potassium", "calcium", "monohydrate", "alfa", "besylate", "mesylate", "fumarate",
    "citrate", "macrocrystals",
}
FORMS = {
    "oral", "tablet", "tablets", "capsule", "injection", "injectable", "solution", "suspension",
    "extended", "delayed", "release", "chewable", "topical", "cream", "transdermal", "patch",
    "spray", "inhaler", "pack", "implant", "system", "er", "xr",
}

_STRENGTH = re.compile(r"\s\d[\d.,]*\s*(MG|MCG|UG|G|UNT|ML|MEQ|MMOL|%)(?![A-Za-z]).*$", re.I)
_PREFIX = re.compile(r"^(NDA\d+|Abuse-Deterrent|\d[\d.]*\s*(HR|ML|ACTUAT|DAY))\s+", re.I)
_BRACKET = re.compile(r"\s*\[[^\]]*\]")


class Generic(NamedTuple):
    name: str
    recognised: bool


def _ingredient(text: str) -> str:
    text = text.strip()
    while (shorter := _PREFIX.sub("", text)) != text:
        text = shorter
    text = _STRENGTH.sub("", " " + text).strip()
    text = re.split(r"\s{2,}|,", text)[0]  # "insulin human, isophane" -> "insulin human"
    words = text.lower().split()
    while len(words) > 1 and words[-1] in FORMS:
        words.pop()
    if " ".join(words) not in KEEP_WHOLE:
        while len(words) > 1 and words[-1] in SALTS | FORMS:
            words.pop()
    name = " ".join(words)
    return SYNONYMS.get(name, name)


def generic_name(description: str) -> Generic:
    lowered = description.lower()
    for brand, ingredients in BRANDS.items():
        if re.search(rf"\b{re.escape(brand)}\b", lowered):
            return Generic(ingredients, True)
    text = _BRACKET.sub("", description)
    # "A 1 MG / B 2 MG" and "A/B", but not the slash in "MG/ML"
    parts = re.split(r"\s+/\s+|(?<=[a-z]{3})/(?=[A-Za-z]{3})", text)
    names = sorted({n for n in map(_ingredient, parts) if n})
    recognised = bool(_STRENGTH.search(" " + text)) or "[" in description or len(parts) > 1
    return Generic(" / ".join(names) or lowered.strip(), recognised)
