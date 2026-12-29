"""The program behind app.log. It has three bugs, reached in several ways.

python examples/make_log.py > examples/app.log
"""

import logging
import random
import sys

PRICES = {"tea": 3, "mug": 9}
STOCK = {"tea": {"left": 4}, "mug": None}  # bug 1: a product without a stock record


def price(item):
    return PRICES[item]  # bug 2: unknown products are not handled


def total(items):
    return sum(price(i) for i in items)


def discount(items, customer):
    return total(items) / customer["orders"]  # bug 3: new customers have no orders


def reserve(item):
    STOCK[item]["left"] -= 1


def checkout(items, customer):
    discount(items, customer)
    for item in items:
        reserve(item)


def preview(items, customer):
    return discount(items, customer)


def reorder(items, customer):
    checkout(items, customer)


def nightly_report(items, customer):
    return total(items)


logging.basicConfig(stream=sys.stdout, format="%(asctime)s %(levelname)s %(message)s", level="INFO")
rng = random.Random(7)
for number in range(60):
    entry = rng.choice([checkout, preview, reorder, nightly_report])
    cart = rng.choices(["tea", "mug", "hat"], weights=[6, 2, 1], k=2)
    customer = {"orders": rng.choice([0, 1, 5, 9])}
    try:
        entry(cart, customer)
        logging.info("order %d ok", number)
    except Exception:
        logging.exception("order %d failed", number)
