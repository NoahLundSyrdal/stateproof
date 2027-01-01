"""Small order workflow with fixed URLs and no StateProof dependencies."""

import json
from urllib.request import Request, urlopen

with urlopen("https://inventory.invalid/v1/books") as response:
    stock = json.load(response)

if stock["ok"]:
    order = Request(
        "https://orders.invalid/v1/orders",
        data=b'{"sku":"book","quantity":1}',
        headers={"Content-Type": "application/json", "Idempotency-Key": "order-42"},
    )
    with urlopen(order) as response:
        print(json.load(response)["id"])
