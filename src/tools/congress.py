"""Stock trades disclosed by members of the US House, read from the Clerk's public archive.

Source: https://disclosures-clerk.house.gov (Periodic Transaction Reports, filed under the STOCK Act).
Each year has a zip holding an index of filings. Each report is a PDF.

shortcut: House only. The Senate archive needs a session agreement and is not read; add it when a
keyless source exists.
"""

import csv
import io
import json
import re
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path

import requests
from pydantic import BaseModel

BASE_URL = "https://disclosures-clerk.house.gov/public_disc"
CACHE_DIR = Path.home() / ".cache" / "hoop-hedge-fund" / "house-trades"
HEADERS = {"User-Agent": "hoop-hedge-fund research tool"}
REQUEST_TIMEOUT_SECONDS = 30
INDEX_MAX_AGE = timedelta(hours=24)
DOWNLOAD_WORKERS = 4
PERIODIC_TRANSACTION_REPORT = "P"

# "(AAPL) [ST] S (partial) 03/16/2026 03/16/2026 $1,001 - $15,000"
TRADE_PATTERN = re.compile(
    r"\((?P<ticker>[A-Z][A-Z.]{0,5})\)\s*\[(?P<asset>ST|OP)\]\s*"
    r"(?P<kind>P|S|E)(?:\s*\(partial\))?\s+"
    r"(?P<traded>\d{2}/\d{2}/\d{4})\s+\d{2}/\d{2}/\d{4}\s+"
    r"(?P<amount>\$[\d,]+\s*-\s*\$[\d,]+|Over\s+\$[\d,]+)"
)
TRANSACTION_NAMES = {"P": "purchase", "S": "sale", "E": "exchange"}


class CongressTrade(BaseModel):
    member: str
    district: str
    ticker: str
    transaction: str
    asset_type: str
    transaction_date: str
    filing_date: str
    amount: str
    doc_id: str


def parse_report_text(text: str) -> list[dict]:
    """Pull every stock or option trade out of the text of one report."""
    flat = re.sub(r"\s+", " ", text)
    return [
        {
            "ticker": match["ticker"],
            "transaction": TRANSACTION_NAMES[match["kind"]],
            "asset_type": "option" if match["asset"] == "OP" else "stock",
            "transaction_date": datetime.strptime(match["traded"], "%m/%d/%Y").strftime("%Y-%m-%d"),
            "amount": re.sub(r"\s+", " ", match["amount"]),
        }
        for match in TRADE_PATTERN.finditer(flat)
    ]


def _fetch_index(year: int) -> list[dict]:
    response = requests.get(f"{BASE_URL}/financial-pdfs/{year}FD.zip", headers=HEADERS, timeout=REQUEST_TIMEOUT_SECONDS)
    response.raise_for_status()
    archive = zipfile.ZipFile(io.BytesIO(response.content))
    index_name = next(name for name in archive.namelist() if name.lower().endswith(".txt"))
    rows = csv.DictReader(io.StringIO(archive.read(index_name).decode("utf-8-sig", "replace")), delimiter="\t")
    return [row for row in rows if row["FilingType"] == PERIODIC_TRANSACTION_REPORT]


def _fetch_report_trades(year: int, doc_id: str) -> list[dict] | None:
    """Return the trades in one report, or None when the report could not be read (it is retried later)."""
    from pypdf import PdfReader

    try:
        response = requests.get(
            f"{BASE_URL}/ptr-pdfs/{year}/{doc_id}.pdf", headers=HEADERS, timeout=REQUEST_TIMEOUT_SECONDS
        )
        response.raise_for_status()
        reader = PdfReader(io.BytesIO(response.content))
        return parse_report_text("\n".join(page.extract_text() or "" for page in reader.pages))
    except Exception as error:
        print(f"Could not read House report {doc_id}: {error}")
        return None


def _load_year(year: int, on_progress=None) -> list[dict]:
    """Return every trade filed in a year, downloading only the reports not seen before."""
    cache_file = CACHE_DIR / f"{year}.json"
    cache = (
        json.loads(cache_file.read_text(encoding="utf-8"))
        if cache_file.exists()
        else {"checked_at": None, "reports": {}}
    )

    checked_at = cache["checked_at"] and datetime.fromisoformat(cache["checked_at"])
    if checked_at and datetime.now() - checked_at < INDEX_MAX_AGE:
        return [trade for trades in cache["reports"].values() for trade in trades]

    try:
        index = _fetch_index(year)
    except Exception as error:
        print(f"Could not read the House disclosure index for {year}: {error}")
        return [trade for trades in cache["reports"].values() for trade in trades]

    missing = [row for row in index if row["DocID"] not in cache["reports"]]
    if missing and on_progress:
        on_progress(f"Downloading {len(missing)} House trade reports for {year}")

    with ThreadPoolExecutor(max_workers=DOWNLOAD_WORKERS) as pool:
        results = pool.map(lambda row: _fetch_report_trades(year, row["DocID"]), missing)
        for row, trades in zip(missing, results):
            if trades is None:
                continue
            filing_date = datetime.strptime(row["FilingDate"], "%m/%d/%Y").strftime("%Y-%m-%d")
            member = " ".join(part for part in (row["First"], row["Last"], row["Suffix"]) if part)
            cache["reports"][row["DocID"]] = [
                {
                    **trade,
                    "member": member,
                    "district": row["StateDst"],
                    "filing_date": filing_date,
                    "doc_id": row["DocID"],
                }
                for trade in trades
            ]

    cache["checked_at"] = datetime.now().isoformat()
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache_file.write_text(json.dumps(cache), encoding="utf-8")
    return [trade for trades in cache["reports"].values() for trade in trades]


def get_congressional_trades(
    ticker: str, end_date: str, lookback_days: int = 365, on_progress=None
) -> list[CongressTrade]:
    """Trades in a ticker that House members had disclosed by end_date, newest filing first.

    Filtering is on the filing date, the day the trade became public, so a backtest never sees a
    trade before the market could.
    """
    end = datetime.strptime(end_date, "%Y-%m-%d")
    start_date = (end - timedelta(days=lookback_days)).strftime("%Y-%m-%d")
    symbol = ticker.upper().replace("-", ".")

    trades = []
    for year in range(int(start_date[:4]), end.year + 1):
        trades += [
            CongressTrade(**trade)
            for trade in _load_year(year, on_progress)
            if trade["ticker"] == symbol and start_date <= trade["filing_date"] <= end_date
        ]
    return sorted(trades, key=lambda trade: trade.filing_date, reverse=True)
