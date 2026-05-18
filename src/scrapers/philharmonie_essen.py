import requests
from bs4 import BeautifulSoup
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import urljoin

BASE_URL = "https://www.theater-essen.de"
LISTING_URL = "https://www.theater-essen.de/programm/kalender/philharmonie-essen"

_EXCLUDED_HALLS = {"Vorplatz Huyssenallee"}
_EXCLUDED_INFO_TYPES = {"Babykonzert", "Kinderkonzert"}
_EXCLUDED_KICKER_SUBSTRINGS = ["Schulkonzert"]
_EXCLUDED_TITLES = {"Panel"}


def _is_non_concert(title, hall, kicker, additional_info):
    if hall in _EXCLUDED_HALLS:
        return True
    if any(info in _EXCLUDED_INFO_TYPES for info in additional_info):
        return True
    if kicker and any(kw in kicker for kw in _EXCLUDED_KICKER_SUBSTRINGS):
        return True
    return title in _EXCLUDED_TITLES


def _fetch_program(url):
    try:
        resp = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=10)
        resp.raise_for_status()
    except Exception:
        return []
    soup = BeautifulSoup(resp.text, "html.parser")
    items = []
    for item in soup.select(".productionworkinformation__item"):
        composer = item.select_one(".productionworkinformation__composer")
        piece = item.select_one(".productionworkinformation__piece")
        c = composer.get_text(strip=True) if composer else None
        p = piece.get_text(strip=True) if piece else None
        if c and p:
            items.append(f"{c}: {p}")
        elif p:
            items.append(p)
    return items


def scrape():
    resp = requests.get(LISTING_URL, headers={"User-Agent": "Mozilla/5.0"})
    resp.raise_for_status()

    soup = BeautifulSoup(resp.text, "html.parser")
    results = []

    for div in soup.select(".performance"):
        date_meta = div.select_one("meta[itemprop='startDate']")
        date_iso = date_meta["content"] if date_meta else None

        title_el = div.select_one(".performance__title a span[itemprop='name']")
        if not title_el:
            continue
        title = title_el.get_text(separator=" ", strip=True)

        link_el = div.select_one(".performance__title a")
        url = urljoin(BASE_URL, link_el["href"]) if link_el else None

        venue_el = div.select_one(".performance__location")
        hall = venue_el.get_text(strip=True) if venue_el else "Philharmonie Essen"

        kicker_el = div.select_one(".performance__kicker")
        kicker = kicker_el.get_text(strip=True) if kicker_el else None

        subtitle_el = div.select_one(".performance__subtitle")
        info_els = div.select(".performance__text")

        additional_info = []
        if subtitle_el:
            additional_info.append(subtitle_el.get_text(strip=True))
        for el in info_els:
            text = el.get_text(strip=True)
            if text:
                additional_info.append(text)

        if _is_non_concert(title, hall, kicker, additional_info):
            continue

        results.append({
            "venue": f"Philharmonie Essen – {hall}",
            "date_start": date_iso,
            "artist": None,
            "title": title,
            "url": url,
            "additional_info": additional_info,
            "program": [],
        })

    with ThreadPoolExecutor(max_workers=8) as executor:
        futures = {executor.submit(_fetch_program, e["url"]): e for e in results if e["url"]}
        for future in as_completed(futures):
            futures[future]["program"] = future.result()

    return results
