# Best Car Finder

A Python web app for screening Swiss used-car listings. It shows up to five cars
after filtering by make/model, CHF budget, mileage, year, fuel and transmission.

The default Economy shortlist is capped at CHF 9,999 and has no mileage cap.
Change the budget to set your own maximum, or clear it to search all prices.

## Launch locally

Install Python 3.10 or newer, then run this from the repository root.

```sh
python app.py
```

Open http://127.0.0.1:8000. Demo mode uses synthetic listings and prices.
The app has no external Python dependencies.

## Search real listings from Comparis

```sh
python app.py --live
```

Open http://127.0.0.1:8000. The first search page retrieves the public Comparis
compact-car results page, then applies your filters and ranks up to five matching
cars. The app checks for a fresh snapshot on the next request after five minutes.
It shows when the snapshot was retrieved and saves the last successful results
in `.carfinder-cache/comparis.json` in the launch directory. After a restart, the
app can use that snapshot when the source is unavailable. The page identifies
HTTP errors, connection failures, and unreadable results separately.

If your machine has never retrieved a snapshot and cannot reach Comparis,
download `comparis.json` using **Download listing snapshot** in a working live
session. Save it in an `inventory` folder, then run
`python app.py --inventory inventory`. This searches the saved listings offline.

Live mode covers the listings embedded in that one Comparis page, not every
listing in its marketplace. Comparis can carry ads from other marketplaces.
Where Comparis provides an original-ad redirect, the result opens the seller's
listing through that link. Otherwise it opens the specific Comparis listing.
The public search results do not include verified mechanical condition.

## Supply real listings

Sources supported by the import format are AutoScout24, Autolina, Comparis,
Tutti and anibis. Provider access is required. The importer expects normalized
JSON and does not translate provider-specific APIs or collect listings from
marketplace pages.

Save one or more JSON exports in an inventory directory. Each file must contain
a JSON array formatted like the example below.

```json
[
  {
    "source": "Autolina",
    "make": "Toyota",
    "model": "Yaris",
    "trim": "Comfort",
    "year": 2021,
    "km": 54000,
    "price": 13900,
    "fuel": "Hybrid",
    "transmission": "Automatic",
    "url": "https://example.com/replace-with-the-real-listing",
    "vehicle_id": "",
    "mfk": "2026-06-10",
    "service_history": true,
    "warranty_months": 12,
    "condition_status": "roadworthy"
  }
]
```

Set `url` to the exact HTTPS page for the individual car ad. The car name and
**View listing on [source]** link both open that URL. Imports without a URL show
that the link is missing, and demo cars are labeled as samples.

Price is the full asking price in CHF. The URL, vehicle ID, MFK date, reported
service history, warranty and condition status are optional. Set condition status to
`roadworthy` or `needs_repair` only when the listing explicitly reports it.
Use `unknown` or omit the field when the condition is unreported. Use the same stable vehicle ID across
sources only when the ads refer to the same physical car. The cheapest price for
that vehicle is retained. Ads without an ID can be matched by exact URL or an
identical record. Keep trim, fuel and transmission labels consistent across exports.

For a provider or adapter that exposes this format over HTTPS, set the
appropriate environment variable and run the importer. The feed determines the
source label, so rows fetched through the importer can omit `source`.

| Source | Feed URL | Optional bearer credential |
| --- | --- | --- |
| AutoScout24 | `AUTOSCOUT24_FEED_URL` | `AUTOSCOUT24_FEED_TOKEN` |
| Autolina | `AUTOLINA_FEED_URL` | `AUTOLINA_FEED_TOKEN` |
| Comparis | `COMPARIS_FEED_URL` | `COMPARIS_FEED_TOKEN` |
| Tutti | `TUTTI_FEED_URL` | `TUTTI_FEED_TOKEN` |
| anibis | `ANIBIS_FEED_URL` | `ANIBIS_FEED_TOKEN` |

```sh
python import_feeds.py inventory
python app.py --inventory inventory
```

With file exports, skip the import command. The server reads inventory on
startup. Rerun the importer and restart the app to refresh it. A failed feed
import preserves that source's previous file and returns a nonzero exit status.
Store credentials in your environment or hosting secret manager.

## Ranking

Economy shortlist prioritizes the asking price and hides listings marked
`needs_repair`. Reported roadworthiness, recent MFK, service history and warranty
can improve a listing's ranking. Mileage alone does not lower its score. The
app uses the listing's claims, so verify condition independently.

Lowest price includes repair listings and sorts by asking price with mileage as
a tie-breaker. Best market value
compares a car against at least three other listings for the same make, model,
trim, fuel and transmission within one model year and 25,000 km. The percentage
difference from the comparable median drives the score. Documented recent MFK,
service history and warranty contribute small bonuses. Listings without enough
comparables follow by asking price. Comparison uses available inventory, even
when buyer filters hide some of those comparables.
