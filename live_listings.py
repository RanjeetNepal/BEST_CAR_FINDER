"""Read a limited snapshot from Comparis's public compact-car results page."""

import json
import re
from dataclasses import asdict
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock
from time import monotonic
from urllib.error import HTTPError
from urllib.request import Request, urlopen

LISTINGS_URL = "https://www.comparis.ch/carfinder/marktplatz/compact"
ORIGIN = "https://www.comparis.ch"
CACHE_SECONDS = 300
RETRY_SECONDS = 60
MAX_PAGE_BYTES = 2 * 1024 * 1024
CACHE_FILE = Path(".carfinder-cache/comparis.json")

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
    """Refresh on demand and retain the last successful snapshot across restarts."""

    def __init__(self, parse_car, cache_file=CACHE_FILE):
        self.parse_car = parse_car
        self.cache_file = cache_file
        self.lock = Lock()
        self.cars = []
        self.refreshed_at = None
        self.next_refresh = 0
        self.failure = ""
        self.load_cache()

    def load_cache(self):
        try:
            with self.cache_file.open(encoding="utf-8") as cache:
                payload = json.loads(cache.read(MAX_PAGE_BYTES + 1))
            retrieved = datetime.fromisoformat(payload["retrieved_at"])
            if retrieved.tzinfo is None:
                raise ValueError("Snapshot timestamp needs a timezone")
            age = (datetime.now(timezone.utc) - retrieved).total_seconds()
            if age < 0:
                raise ValueError("Snapshot timestamp is in the future")
            cars = [self.parse_car(row) for row in payload["listings"]]
            if not cars or any(car.source != "Comparis" for car in cars):
                raise ValueError("Cache does not contain Comparis listings")
        except (OSError, KeyError, TypeError, ValueError):
            return
        self.cars = cars
        self.refreshed_at = retrieved
        self.next_refresh = monotonic() + max(0, CACHE_SECONDS - age)

    def save_cache(self):
        self.cache_file.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.cache_file.parent,
                                delete=False) as cache:
            temp = Path(cache.name)
            try:
                json.dump({"retrieved_at": self.refreshed_at.isoformat(),
                           "listings": [asdict(car) for car in self.cars]}, cache)
                cache.close()
                temp.replace(self.cache_file)
            finally:
                temp.unlink(missing_ok=True)

    def refresh(self):
        try:
            cars = parse_page(fetch_page(), self.parse_car)
        except HTTPError as error:
            self.failure = f"Comparis returned HTTP {error.code}"
        except OSError:
            self.failure = "Could not connect to Comparis"
        except (ValueError, KeyError, TypeError):
            self.failure = "Comparis returned a page without readable listings"
        else:
            self.cars = cars
            self.refreshed_at = datetime.now(timezone.utc)
            self.failure = ""
            try:
                self.save_cache()
            except OSError:
                # A read-only filesystem still allows searches in this session.
                pass
        self.next_refresh = monotonic() + (RETRY_SECONDS if self.failure else CACHE_SECONDS)

    def __call__(self):
        with self.lock:
            if monotonic() >= self.next_refresh:
                self.refresh()
            if not self.cars:
                return [], f"{self.failure} · No live listings saved yet"
            label = "Comparis compact-car snapshot"
            if self.failure:
                label += f" · {self.failure}, showing saved results"
            return self.cars, f"{label} · Retrieved {self.refreshed_at:%Y-%m-%d %H:%M UTC}"
