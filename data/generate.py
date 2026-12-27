"""Creates the synthetic data for the project. Run: python data/generate.py

All items, customers and quantities are invented. The seed is fixed, so every
run writes exactly the same files. Running it also resets the demo data.
"""
import csv
import random
from datetime import date, timedelta
from pathlib import Path

SEED = 42
START_DATE = date(2026, 12, 28)
CUSTOMERS = ["Customer A", "Customer B", "Customer C", "Customer D", "Customer E"]

# Cases planted on purpose, so the agent has something to find.
# need = quantity still required, after stock and open work orders.
# fields: need, stock, open work orders, qty received, qty finished Abrasive
PLANTED = {
    "A-101": (150, 20, [], 150, 150),      # everything ready: 9 x 16 + 6
    "A-102": (4, 10, [], 30, 30),          # less than 5 needed: waits
    "A-103": (80, 0, [], 80, 0),           # did not finish Abrasive
    "A-104": (150, 0, [], 150, 90),        # partly finished: open only 90
    "A-105": (100, 15, [], 120, 120),      # remainder of 4 waits
    "A-106": (21, 5, [], 40, 40),          # remainder of 5 is opened
    "A-107": (-30, 90, [], 50, 50),        # stock covers all orders
    "A-108": (48, 0, [16, 16], 60, 60),    # part is already in open work orders
    "A-109": (0, 8, [16, 16, 10], 20, 20), # open work orders cover everything
    "A-110": (5, 0, [], 12, 12),           # exactly the minimum
    "A-111": (0, 25, [], 40, 40),          # no customer orders at all
    "A-112": (40, 0, [], 40, 3),           # only 3 finished: waits
}


def split_into_orders(rng, total):
    """Splits a total quantity into 2-4 customer orders."""
    parts = min(rng.randint(2, 4), total)
    cuts = sorted(rng.sample(range(1, total), parts - 1)) if parts > 1 else []
    return [b - a for a, b in zip([0] + cuts, cuts + [total])]


def random_case(rng):
    need = rng.randint(6, 130)
    received = need + rng.randint(0, 40)
    finished = rng.choice([received, received, received // 2, 0])
    return need, rng.randint(0, 40), [], received, finished


def build():
    rng = random.Random(SEED)
    orders, stock, abrasive, work_orders = [], [], [], []
    for number in range(101, 131):
        item = f"A-{number}"
        need, in_stock, open_wos, received, finished = PLANTED.get(item) or random_case(rng)
        ordered = 0 if item == "A-111" else need + in_stock + sum(open_wos)
        if ordered > 0:
            for qty in split_into_orders(rng, ordered):
                orders.append([f"ORD-{len(orders) + 1:03d}", rng.choice(CUSTOMERS), item, qty,
                               START_DATE + timedelta(days=rng.randint(1, 30))])
        stock.append([item, in_stock])
        finish_date = START_DATE - timedelta(days=rng.randint(1, 7)) if finished else ""
        abrasive.append([item, received, finished, finish_date])
        for qty in open_wos:
            work_orders.append([f"WO-{1001 + len(work_orders)}", item, qty, "open",
                                START_DATE - timedelta(days=3)])
    return {
        "orders.csv": (["order_id", "customer", "item", "qty", "due_date"], orders),
        "stock.csv": (["item", "qty"], stock),
        "abrasive.csv": (["item", "qty_received", "qty_finished", "finish_date"], abrasive),
        "work_orders.csv": (["wo_id", "item", "qty", "status", "created_at"], work_orders),
    }


def write_all(folder):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    for name, (header, rows) in build().items():
        with open(folder / name, "w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f, lineterminator="\n")
            writer.writerow(header)
            writer.writerows(rows)
        print(f"{name}: {len(rows)} rows")


if __name__ == "__main__":
    write_all(Path(__file__).parent)
