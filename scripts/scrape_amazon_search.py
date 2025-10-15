import argparse
import csv
import random
import time
from urllib.parse import urljoin, quote_plus

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
from bs4 import BeautifulSoup


USER_AGENTS = [
    (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko)"
        " Chrome/117.0.0.0 Safari/537.36"
    ),
    (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko)"
        " Chrome/113.0.0.0 Safari/537.36"
    ),
]


def get_headers() -> dict:
    return {
        "User-Agent": random.choice(USER_AGENTS),
        "Accept-Language": "en-IN,en;q=0.9",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
        "Accept-Encoding": "gzip, deflate, br",
        "Connection": "keep-alive",
        "DNT": "1",
        "Upgrade-Insecure-Requests": "1",
    }


def create_session() -> requests.Session:
    session = requests.Session()
    session.headers.update(get_headers())
    retries = Retry(
        total=4,
        backoff_factor=1.5,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=frozenset(["GET"]),
        raise_on_status=False,
        respect_retry_after_header=True,
    )
    adapter = HTTPAdapter(max_retries=retries, pool_connections=10, pool_maxsize=10)
    session.mount("http://", adapter)
    session.mount("https://", adapter)
    return session


def fetch_page(url: str, session: requests.Session | None = None, referer: str | None = None) -> str | None:
    client = session or create_session()
    try:
        headers = {}
        if referer:
            headers["Referer"] = referer
        resp = client.get(url, headers=headers, timeout=20)
        if resp.status_code == 200:
            return resp.text
        print(f"Failed to fetch {url}: Status code {resp.status_code}")
        return None
    except requests.RequestException as exc:
        print(f"Request error for {url}: {exc}")
        return None


def is_bot_block_page(html: str) -> bool:
    if not html:
        return False
    text = html.lower()
    indicators = [
        "robot check",
        "enter the characters you see below",
        "to discuss automated access to amazon data",
        "/errors/validatecaptcha",
    ]
    return any(indicator in text for indicator in indicators)


def parse_search_results(html: str, base_url: str = "https://www.amazon.in") -> list[dict]:
    soup = BeautifulSoup(html, "lxml")
    results: list[dict] = []

    for div in soup.select('div.s-main-slot div.s-result-item[data-asin], div[data-component-type="s-search-result"][data-asin]'):
        asin = div.get("data-asin")
        if not asin:
            continue

        title_el = div.select_one("h2 a span")
        title = title_el.get_text(strip=True) if title_el else None

        link_el = div.select_one("h2 a")
        link = urljoin(base_url, link_el["href"]) if link_el and link_el.get("href") else None

        # Price: prefer the a-offscreen which often includes currency
        price_el = div.select_one("span.a-price span.a-offscreen")
        price = price_el.get_text(strip=True) if price_el else None
        if not price:
            price_whole = div.select_one("span.a-price-whole")
            price_frac = div.select_one("span.a-price-fraction")
            if price_whole:
                price = price_whole.get_text(strip=True)
                if price_frac:
                    price += "." + price_frac.get_text(strip=True)

        rating_el = div.select_one("span.a-icon-alt")
        rating = rating_el.get_text(strip=True) if rating_el else None

        # Review count selectors vary; try a robust set
        review_count = None
        for sel in [
            "span.a-size-base.s-underline-text",
            "span.a-size-base.s-underline-text.a-text-bold",
            "span.a-size-base",
        ]:
            el = div.select_one(sel)
            if el and el.get_text(strip=True).isdigit() is False:
                # Some base spans hold other texts; continue trying
                pass
            if el:
                review_count = el.get_text(strip=True)
                break

        img_el = div.select_one("img.s-image")
        img_url = img_el.get("src") if img_el else None

        results.append(
            {
                "asin": asin,
                "title": title,
                "link": link,
                "price": price,
                "rating": rating,
                "review_count": review_count,
                "img_url": img_url,
            }
        )

    return results


def scrape_amazon_search(query: str, num_pages: int = 2, sleep_between: float = 2.0) -> list[dict]:
    all_products: list[dict] = []
    base = "https://www.amazon.in/s"
    session = create_session()

    for page in range(1, num_pages + 1):
        params = {"k": query, "page": page}
        # Rotate UA per page for a bit of variety
        session.headers.update({"User-Agent": random.choice(USER_AGENTS)})
        # Helpful referer for the first page
        referer = f"https://www.amazon.in/s?k={quote_plus(query)}"
        try:
            resp = session.get(base, params=params, headers={"Referer": referer}, timeout=25)
            if resp.status_code != 200:
                print(f"Skipping page {page} status {resp.status_code}")
                time.sleep(min(10, sleep_between + random.uniform(1, 3)))
                continue
            html = resp.text
            if is_bot_block_page(html):
                print(f"Likely bot-block page encountered on {page}; backing off and continuing")
                time.sleep(min(20, sleep_between + random.uniform(5, 10)))
                continue
            page_results = parse_search_results(html, base_url=base)
            print(f"Page {page}: got {len(page_results)} product entries")
            all_products.extend(page_results)
        except requests.RequestException as exc:
            print(f"Error fetching page {page}: {exc}")
        time.sleep(sleep_between + random.random())

    return all_products


def save_to_csv(items: list[dict], filename: str = "amazon_kids_toys.csv") -> None:
    keys = ["asin", "title", "link", "price", "rating", "review_count", "img_url"]
    with open(filename, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=keys)
        writer.writeheader()
        for it in items:
            writer.writerow(it)


def main() -> None:
    parser = argparse.ArgumentParser(description="Scrape Amazon search results and save to CSV")
    parser.add_argument("query", type=str, help="Search query, e.g. 'kids toys'")
    parser.add_argument("--pages", type=int, default=3, help="Number of pages to scrape")
    parser.add_argument("--sleep", type=float, default=3.0, help="Seconds to sleep between pages")
    parser.add_argument("--out", type=str, default="amazon_kids_toys.csv", help="Output CSV filename")
    args = parser.parse_args()

    products = scrape_amazon_search(args.query, num_pages=args.pages, sleep_between=args.sleep)
    print(f"Total products scraped: {len(products)}")
    for p in products[:5]:
        print(p)
    save_to_csv(products, filename=args.out)


if __name__ == "__main__":
    main()
