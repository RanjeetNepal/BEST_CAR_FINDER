"""Read a limited snapshot from Comparis's public compact-car results page."""

import json
import re
from datetime import datetime, timezone
from html.parser import HTMLParser
from threading import Lock
from time import monotonic
from urllib.error import URLError
from urllib.request import Request, urlopen

LISTINGS_URL = "https://www.comparis.ch/carfinder/marktplatz/compact"
ORIGIN = "https://www.comparis.ch"
CACHE_SECONDS = 300
RETRY_SECONDS = 60
MAX_PAGE_BYTES = 2 * 1024 * 1024

FUEL_TYPES = {"Benzin": "Petrol", "Diesel": "Diesel", "Elektro": "Electric", "Hybrid": "Hybrid"}
TRANSMISSIONS = {"Manuell": "Manual", "Automat": "Automatic"}


class PageData(HTMLParser):
    def __init__(self):
        super().__init__()
        self.reading = False
        self.payload = []

    def handle_starttag(self, tag, attrs):
        if tag == "script" and dict(attrs).get("id") == "__NEXT_DATA__":
            self.reading = True

    def handle_data(self, data):
        if self.reading:
            self.payload.append(data)

    def handle_endtag(self, tag):
        if tag == "script":
            self.reading = False


def parse_page(html, parse_car):
    parser = PageData()
    parser.feed(html)
    data = json.loads("".join(parser.payload))
    items = data["props"]["pageProps"]["initialResultData"]["resultItems"]
    if not isinstance(items, list) or not items:
        raise ValueError("No listing data found on the public results page")
    cars = []
    for item in items:
        try:
            if item["Currency"] != "CHF" or item["VehicleType"] != "Occasion":
                continue
            ad_id = item["AdID"]
            if type(ad_id) is not int or ad_id <= 0:
                continue
            specs = item["Specifications"]
            mileage = re.fullmatch(r"([\d .'’]+)\s*km", specs["Mileage"])
            year = re.search(r"(\d{4})$", specs["MatriculationDate"])
            if not mileage or not year:
                continue
            original_path = f"/carfinder/redirect/tooriginalad?id={ad_id}"
            original = any(link.get("Href") == original_path and link.get("IsClickable")
                           for link in item.get("SourceLinks", []))
            path = original_path if original else f"/carfinder/marktplatz/details/show/{ad_id}"
            fuel = specs.get("FuelType") or "Unknown"
            transmission = specs.get("Transmission") or "Unknown"
            cars.append(parse_car({
                "source": "Comparis", "make": item["Make"], "model": item["Model"],
                "trim": item.get("Type") or "", "year": int(year.group(1)),
                "km": int(re.sub(r"\D", "", mileage.group(1))), "price": item["Price"],
                "fuel": FUEL_TYPES.get(fuel, fuel),
                "transmission": TRANSMISSIONS.get(transmission, transmission),
                "url": ORIGIN + path, "vehicle_id": f"comparis:{ad_id}",
            }))
        except (AttributeError, KeyError, TypeError, ValueError):
            # An individual ad can omit essential specs or use a different format.
            continue
    if not cars:
        raise ValueError("No complete used-car listings found")
    return cars


def fetch_page():
    request = Request(LISTINGS_URL, headers={"User-Agent": "SwissCarFinder/1.0"})
    with urlopen(request, timeout=8) as response:
        body = response.read(MAX_PAGE_BYTES + 1)
    if len(body) > MAX_PAGE_BYTES:
        raise ValueError("Public results page exceeds the response limit")
    return body.decode("utf-8")


class LiveListings:
    """Refresh on demand and reuse the last good snapshot during outages."""

    def __init__(self, parse_car):
        self.parse_car = parse_car
        self.lock = Lock()
        self.cars = []
        self.refreshed_at = ""
        self.next_refresh = 0
        self.failed = False

    def __call__(self):
        with self.lock:
            if monotonic() >= self.next_refresh:
                try:
                    self.cars = parse_page(fetch_page(), self.parse_car)
                except (OSError, URLError, ValueError, KeyError, TypeError):
                    self.failed = True
                    self.next_refresh = monotonic() + RETRY_SECONDS
                else:
                    self.failed = False
                    self.refreshed_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
                    self.next_refresh = monotonic() + CACHE_SECONDS
            if self.failed and not self.cars:
                return [], "Comparis unavailable · No live listings could be loaded"
            label = "Comparis compact-car snapshot"
            if self.failed:
                label += " · Refresh failed, showing last successful results"
            return self.cars, f"{label} · Retrieved {self.refreshed_at}"
