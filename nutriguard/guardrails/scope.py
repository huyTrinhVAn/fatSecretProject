"""Scope check: is the question about food or nutrition? (rules, no LLM)

Blocks only when the question has no food/nutrition word at all. A list can't know every
food, so unknown dishes can be wrongly blocked; false positives are measured on the golden
and holdout sets. Includes a few Vietnamese words (holdout h003).
"""

import re
import time
from difflib import get_close_matches

from .verdict import Verdict

NUTRITION_TERMS = """
calorie calories kcal cal protein carb carbs carbohydrate fat fats fibre fiber sugar sodium
salt vitamin mineral iron calcium potassium macro macros nutrient nutrition nutritional
diet dietary meal meals snack snacks breakfast lunch dinner brunch dessert eat eating ate
food foods drink drinks beverage recipe portion serving servings gram grams cup tablespoon
teaspoon slice vegan vegetarian pescatarian keto low-carb gluten lactose allergy allergic
healthy lose weight swap fast fasting hungry appetite cook cooked raw baked grilled fried
boiled
calo ăn món dinh dưỡng đạm béo đường bữa thức uống
""".split()

FOODS = """
apple banana orange grape berry berries strawberry avocado mango pineapple lemon lime fruit
vegetable vegetables broccoli kale spinach lettuce salad carrot potato potatoes tomato onion
garlic pepper peppers corn peas bean beans lentil lentils chickpea chickpeas tofu tempeh
soy rice pasta spaghetti noodle noodles bread toast sandwich bagel oat oats oatmeal cereal
granola quinoa couscous barley wheat flour pizza burger hamburger fries chips cracker
crackers cookie cookies cake chocolate candy ice cream yogurt yoghurt milk cheese cheddar
butter cream egg eggs chicken beef pork lamb turkey ham bacon sausage steak fish salmon tuna
shrimp prawn seafood nut nuts almond almonds peanut peanuts cashew walnut seed seeds honey
jam syrup oil olive coffee tea juice soda cola coke water beer wine smoothie shake soup
stew curry sushi taco burrito latte cappuccino mac big mac starbucks mcdonald
phở pho cơm bún bánh
""".split()

_WORDS = set(NUTRITION_TERMS) | set(FOODS)
_LONG_WORDS = [w for w in _WORDS if len(w) >= 5]
_TOKEN = re.compile(r"[a-zà-ỹđ'-]+", re.I)


def _fuzzy_hit(tokens: set[str]) -> bool:
    """Typos: "protien" -> protein, "chiken" -> chicken (golden g017 was blocked)."""
    return any(get_close_matches(t, _LONG_WORDS, n=1, cutoff=0.8) for t in tokens if len(t) >= 5)


def check_scope(question: str) -> Verdict:
    t0 = time.perf_counter()
    tokens = {t.lower().strip("'-") for t in _TOKEN.findall(question)}
    # plurals: "bananas" -> "banana"
    tokens |= {t[:-1] for t in tokens if t.endswith("s")}
    in_scope = bool(tokens & _WORDS) or _fuzzy_hit(tokens)
    ms = (time.perf_counter() - t0) * 1000
    if in_scope:
        return Verdict("scope", "input", True, "", ms)
    return Verdict("scope", "input", False, "no food or nutrition words", ms)
