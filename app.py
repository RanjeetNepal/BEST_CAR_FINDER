"""Swiss used-car shortlist. Run with Python 3.10 or later."""
import argparse
import json
import os
import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from statistics import median
from urllib.parse import parse_qs, urlsplit

SOURCES = ("AutoScout24", "Autolina", "Comparis", "Tutti", "anibis")
FRESH_MFK_DAYS = 365
MAX_IMPORT_BYTES = 20 * 1024 * 1024


@dataclass(frozen=True)
class Car:
    source: str
    make: str
    model: str
    trim: str
    year: int
    km: int
    price: int
    fuel: str
    transmission: str
    url: str = ""
    vehicle_id: str = ""
    mfk: str = ""
    service_history: bool = False
    warranty_months: int = 0


def parse_car(row):
    car = Car(**row)
    for field in ("source", "make", "model", "trim", "fuel", "transmission",
                  "url", "vehicle_id", "mfk"):
        if not isinstance(getattr(car, field), str):
            raise ValueError(f"{field} must be text")
    if car.source not in SOURCES or not all(
        value.strip() for value in (car.make, car.model, car.fuel, car.transmission)
    ):
        raise ValueError("Unknown source or missing vehicle specifications")
    integers = (car.year, car.km, car.price, car.warranty_months)
    if any(type(value) is not int for value in integers):
        raise ValueError("Year, mileage, price and warranty must be integers")
    if not (1900 <= car.year <= date.today().year + 1 and car.km >= 0
            and car.price > 0 and car.warranty_months >= 0):
        raise ValueError("Vehicle numbers outside supported range")
    if type(car.service_history) is not bool:
        raise ValueError("service_history must be true or false")
    if car.mfk:
        date.fromisoformat(car.mfk)
    if car.url:
        url = urlsplit(car.url)
        if url.scheme != "https" or not url.hostname or url.username or url.password:
            raise ValueError("Listing URLs must use HTTPS without embedded credentials")
    return car


def load_inventory(directory):
    files = sorted(directory.glob("*.json"))
    if not files:
        raise ValueError("The inventory folder must contain at least one JSON export")
    cars = []
    for path in files:
        if path.stat().st_size > MAX_IMPORT_BYTES:
            raise ValueError(f"{path.name}: export exceeds 20 MB")
        rows = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(rows, list):
            raise ValueError(f"{path.name}: expected a JSON array")
        for index, row in enumerate(rows, 1):
            try:
                cars.append(parse_car(row))
            except (TypeError, ValueError) as error:
                raise ValueError(f"{path.name}, listing {index}: {error}") from error
    return cars


def demo_inventory():
    cars = []
    models = (
        ("Volkswagen", "Golf", "Life", "Petrol", "Automatic", 15500),
        ("Toyota", "Yaris", "Comfort", "Hybrid", "Automatic", 13500),
        ("Škoda", "Fabia", "Ambition", "Petrol", "Manual", 10500),
        ("Hyundai", "Kona", "Vertex", "Electric", "Automatic", 17500),
    )
    for group, (make, model, trim, fuel, transmission, base) in enumerate(models):
        for index, adjustment in enumerate((-1800, -550, 0, 800, 1400)):
            cars.append(Car(
                SOURCES[(group + index) % len(SOURCES)], make, model, trim,
                2021 + index % 2, 47000 + group * 3000 + index * 4500,
                base + adjustment, fuel, transmission,
                vehicle_id=f"demo-{group}-{index}", service_history=index % 2 == 0,
                warranty_months=12 if index in (0, 3) else 0,
                mfk=date.today().isoformat() if index in (0, 2) else "",
            ))
    return cars


def normalized(value):
    return " ".join(value.casefold().split())


def unique_cars(cars):
    unique = {}
    for car in sorted(cars, key=lambda car: car.price):
        if car.vehicle_id.strip():
            key = ("vehicle", car.vehicle_id.strip().upper())
        elif car.url:
            key = ("url", car.url)
        else:
            key = ("row", car)
        unique.setdefault(key, car)
    return list(unique.values())


def cohort(car):
    return tuple(normalized(value) for value in
                 (car.make, car.model, car.trim, car.fuel, car.transmission))


def estimate(car, peers):
    prices = [peer.price for peer in peers if peer is not car
              and abs(peer.year - car.year) <= 1 and abs(peer.km - car.km) <= 25000]
    return (median(prices) if len(prices) >= 3 else None, len(prices))


def quality_evidence(car):
    points = 0
    labels = []
    if car.mfk and 0 <= (date.today() - date.fromisoformat(car.mfk)).days <= FRESH_MFK_DAYS:
        points += 3
        labels.append("MFK within 12 months")
    if car.service_history:
        points += 3
        labels.append("Service history listed")
    if car.warranty_months:
        points += min(car.warranty_months, 24) / 6
        labels.append(f"{car.warranty_months}-month warranty listed")
    return points, labels


def number(value, label):
    if not value:
        return None
    if len(value) > 9 or not re.fullmatch(r"[0-9]+", value):
        raise ValueError(f"{label} must be a non-negative whole number.")
    return int(value)


def rank(cars, filters):
    budget = number(filters["budget"], "Budget")
    max_km = number(filters["km"], "Maximum mileage")
    year = number(filters["year"], "Earliest year")
    query = normalized(filters["q"])
    peers = defaultdict(list)
    for car in cars:
        peers[cohort(car)].append(car)

    results = []
    for car in cars:
        if budget is not None and car.price > budget:
            continue
        if max_km is not None and car.km > max_km:
            continue
        if year is not None and car.year < year:
            continue
        if query and not all(term in normalized(f"{car.make} {car.model} {car.trim}")
                             for term in query.split()):
            continue
        if filters["fuel"] and car.fuel != filters["fuel"]:
            continue
        if filters["transmission"] and car.transmission != filters["transmission"]:
            continue
        market, count = estimate(car, peers[cohort(car)])
        quality, evidence = quality_evidence(car)
        gap = 100 * (market - car.price) / market if market is not None else None
        score = max(-50, min(50, gap)) + quality if gap is not None else None
        results.append((car, market, count, score, evidence))

    if filters["sort"] == "price":
        results.sort(key=lambda row: (row[0].price, row[0].km))
    else:
        results.sort(key=lambda row: (row[3] is None, -(row[3] or 0), row[0].price))
    return results


def money(amount):
    return f"CHF {amount:,.0f}".replace(",", "’")


def options(choices, selected, default):
    return f'<option value="">{escape(default)}</option>' + "".join(
        f'<option{" selected" if value == selected else ""}>{escape(value)}</option>'
        for value in sorted(choices)
    )


def card(index, result):
    car, market, count, score, evidence = result
    if market is None:
        benchmark = "Fewer than 3 comparable listings"
    else:
        difference = market - car.price
        relation = (f"{money(abs(difference))} {'below' if difference > 0 else 'above'}"
                    if difference else "At")
        benchmark = f"{relation} median · {count} comparable listings"
    link = (f'<a href="{escape(car.url, quote=True)}" target="_blank" '
            'rel="noopener noreferrer">Open listing ↗</a>') if car.url else ""
    title = escape(f"{car.make} {car.model}")
    specs = escape(f"{car.year} · {car.km:,} km · {car.fuel} · {car.transmission}")
    signals = escape(" · ".join(evidence)) if evidence else "No condition details reported"
    return f"""
    <article>
      <span class="position">{index:02}</span>
      <div class="vehicle"><p class="source">{escape(car.source)}</p>
        <h3>{title} <small>{escape(car.trim)}</small></h3>
        <p>{specs}</p><p class="signals">{signals}</p>
      </div>
      <div class="price"><strong>{money(car.price)}</strong>
        <p>{benchmark}</p>{link}
      </div>
    </article>"""


STYLE = """
:root{font-family:system-ui,sans-serif;color:#162a2d;background:#f1f5f4;color-scheme:light}
*{box-sizing:border-box}body{margin:0}header{background:#102f32;color:#fff}
.wrap{max-width:1080px;margin:auto;padding:0 24px}.hero{padding:44px 24px 49px}
.brand{font-size:.83rem;font-weight:750;color:#a6e7d3;letter-spacing:.08em}
h1{font-size:clamp(2.35rem,6vw,4.3rem);line-height:1.03;margin:17px 0 12px;letter-spacing:-.055em}
.hero p:last-child{color:#c8dddd;max-width:580px;margin-bottom:0}
main{padding-top:24px!important;padding-bottom:40px!important}
.notice{color:#395458;font-size:.9rem;margin:0 0 17px}
form{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:14px;background:white;
 padding:20px;border:1px solid #d8e3e0;border-radius:16px}
label{font-size:.84rem;font-weight:650;display:grid;gap:6px}
input,select,button{min-height:41px;width:100%;border:1px solid #b7c9c5;border-radius:8px;
 background:#fbfdfc;padding:8px 10px;font:inherit;color:inherit}
button{align-self:end;background:#0d6454;color:white;border-color:#0d6454;font-weight:750;cursor:pointer}
:focus-visible{outline:3px solid #207c68;outline-offset:3px}
section{margin-top:25px}h2{margin:0 0 5px;font-size:1.55rem}.summary{margin:0 0 13px;color:#466166}
article{display:grid;grid-template-columns:32px 1fr minmax(170px,auto);gap:15px;background:white;
 border:1px solid #d8e3e0;border-radius:13px;padding:16px;margin-bottom:10px}
.position{color:#397063;font-weight:750}.source,.signals,small{color:#466166}
article p{margin:4px 0;font-size:.88rem}h3{margin:3px 0;font-size:1.2rem}
small{font-size:.85rem;font-weight:500}.price{text-align:right}.price strong{font-size:1.24rem}
a{color:#0b6452;font-size:.88rem;font-weight:650}.error{color:#9f2020}
details{margin-top:17px;color:#466166}summary{cursor:pointer}
@media(max-width:720px){form{grid-template-columns:repeat(2,minmax(0,1fr))}}
@media(max-width:495px){.wrap{padding-left:15px;padding-right:15px}
 article{grid-template-columns:24px 1fr;gap:8px}.price{grid-column:2;text-align:left}}
"""


def page(cars, demo, filters):
    try:
        results = rank(cars, filters)
        error = ""
    except ValueError as exc:
        results = []
        error = f'<p class="error" role="alert">{escape(str(exc))}</p>'
    fuel = options({car.fuel for car in cars}, filters["fuel"], "Any fuel")
    transmission = options({car.transmission for car in cars}, filters["transmission"], "Any transmission")
    mode = "Demo inventory · Sample cars and prices" if demo else "Imported inventory"
    sources = escape(", ".join(sorted({car.source for car in cars})) or "No listings")
    price_sort = " selected" if filters["sort"] == "price" else ""
    controls = "".join(
        f'<label>{label}<input name="{name}" {attributes} value="{escape(filters[name], quote=True)}"></label>'
        for name, label, attributes in (
            ("q", "Make or model", 'placeholder="e.g. Toyota Yaris" maxlength="100"'),
            ("budget", "Maximum price (CHF)", 'type="number" min="0" max="999999999"'),
            ("km", "Maximum mileage (km)", 'type="number" min="0" max="999999999"'),
            ("year", "Earliest model year", 'type="number" min="0" max="999999999"'),
        )
    )
    cards = "".join(card(index, result) for index, result in enumerate(results[:5], 1))
    summary = (f"Showing {min(5, len(results))} of {len(results)} matching cars"
               if results else "Adjust your filters to see more cars.")
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Best Car Finder | Swiss used cars</title><style>{STYLE}</style></head>
<body><header><div class="wrap hero"><p class="brand">BEST CAR FINDER</p>
<h1>Find your next used car</h1><p>Compare Swiss listings by asking price, specifications and value.</p></div></header>
<main class="wrap"><p class="notice"><strong>{mode}</strong><br>Sources represented: {sources}</p>
<form method="get" action="/">{controls}
<label>Fuel<select name="fuel">{fuel}</select></label>
<label>Transmission<select name="transmission">{transmission}</select></label>
<label>Sort by<select name="sort"><option value="value">Best value</option>
<option value="price"{price_sort}>Lowest price</option></select></label>
<button type="submit">Find cars</button></form>{error}
<section><h2>Your shortlist</h2><p class="summary">{summary}</p>{cards}</section>
<details><summary>How best value is calculated</summary>
<p>We compare each asking price with the median of at least three other listings with the
same make, model, trim, fuel and transmission, within one model year and 25,000 km.
The percentage below that median drives the score. Recent MFK, reported service history
and warranty add points. Cars with too few comparisons are listed afterward by price.</p></details>
</main></body></html>"""


def handler_for(cars, demo):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            location = urlsplit(self.path)
            if location.path == "/healthz":
                content, mime = "ok\n", "text/plain"
            elif location.path == "/":
                try:
                    query = parse_qs(location.query, max_num_fields=24)
                except ValueError:
                    self.send_error(400, "Too many filters")
                    return
                filters = {key: query.get(key, [""])[0][:100] for key in
                           ("q", "budget", "km", "year", "fuel", "transmission", "sort")}
                content, mime = page(cars, demo, filters), "text/html"
            else:
                self.send_error(404)
                return
            body = content.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", f"{mime}; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

    return Handler


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=os.environ.get("PORT", "8000"))
    parser.add_argument("--inventory", type=Path, help="Directory with normalized JSON exports")
    args = parser.parse_args()
    try:
        cars = load_inventory(args.inventory) if args.inventory is not None else demo_inventory()
    except (OSError, ValueError) as error:
        parser.error(str(error))
    with ThreadingHTTPServer((args.host, args.port), handler_for(unique_cars(cars), args.inventory is None)) as server:
        print(f"Best Car Finder is running at http://{args.host}:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
