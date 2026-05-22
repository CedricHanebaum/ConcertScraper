import datetime
import requests
from bs4 import BeautifulSoup
from concurrent.futures import ThreadPoolExecutor, as_completed

BASE_URL = "https://www.konzerthaus-dortmund.de"
LISTING_URL = "https://www.konzerthaus-dortmund.de/de/programm/"
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}

_EXCLUDED_GENRES = {"Kinder & Jugend", "Musik & Dialog"}


def _fetch_program(url):
    try:
        resp = requests.get(url, headers=HEADERS, timeout=10)
        resp.raise_for_status()
    except Exception:
        return []
    soup = BeautifulSoup(resp.text, "html.parser")
    return _parse_program(soup)


def _parse_program(soup):
    for inner_ul in soup.select(".programmdetails .uk-accordion-content ul"):
        if not inner_ul.find("li", class_="lead", string="Programm"):
            continue
        items = []
        for li in inner_ul.select("li[data-type]"):
            if "break" in li.get("class", []):
                continue
            composer_el = li.find("strong", recursive=False)
            piece_el = li.find("span", recursive=False)
            composer = composer_el.get_text(strip=True) if composer_el else None
            piece = piece_el.get_text(strip=True) if piece_el else None
            if composer and piece:
                items.append(f"{composer}: {piece}")
            elif piece:
                items.append(piece)
        return items
    return []


def scrape():
    resp = requests.get(LISTING_URL, headers=HEADERS)
    resp.raise_for_status()

    soup = BeautifulSoup(resp.text, "html.parser")
    results = []

    for li in soup.select("ul#cal-list li.va"):
        genre = li.get("data-genre", "")
        if genre in _EXCLUDED_GENRES:
            continue

        data_date = li.get("data-date")
        if data_date:
            dt = datetime.datetime.utcfromtimestamp(int(data_date))
            date_start = dt.strftime("%Y-%m-%dT%H:%M:%SZ")
        else:
            date_start = None

        title_el = li.select_one("p.h2")
        if not title_el:
            continue
        title = title_el.get_text(strip=True)

        detail_link = li.select_one('a[aria-label^="Zur Detailseite"]')
        url = (BASE_URL + detail_link["href"]) if detail_link and detail_link.get("href") else None

        # First type-1 entry (ensemble) in Mitwirkende
        artist = None
        for inner_ul in li.select(".programmdetails .uk-accordion-content ul"):
            lead = inner_ul.find("li", class_="lead", string="Mitwirkende")
            if not lead:
                continue
            for performer_li in lead.find_next_siblings("li"):
                if performer_li.get("data-type") == "1":
                    strong = performer_li.find("strong")
                    if strong:
                        artist = strong.get_text(strip=True)
                        break
            break

        additional_info = [genre] if genre else []
        subtitle_el = li.select_one(".card-text p:not(.genre):not(.h2)")
        if subtitle_el:
            text = subtitle_el.get_text(strip=True)
            if text:
                additional_info.append(text)

        results.append({
            "venue": "Konzerthaus Dortmund",
            "date_start": date_start,
            "artist": artist,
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
