import re
import requests
from bs4 import BeautifulSoup
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from urllib.parse import urljoin

BASE_URL = "https://www.koelner-philharmonie.de"
LISTING_URL = "https://www.koelner-philharmonie.de/de/konzerte"

_EVENT_LINK_RE = re.compile(r"^/de/konzerte/[^?#]+/\d+$")


def _fetch_program(url):
	try:
		resp = requests.get(url, timeout=10)
		resp.raise_for_status()
	except Exception:
		return []
	soup = BeautifulSoup(resp.text, "html.parser")
	items = []
	for item in soup.select(".works-item"):
		composer_el = item.select_one("strong")
		piece_divs = item.select(".works-item__wrap div > div.body")
		c = composer_el.get_text(strip=True) if composer_el else None
		p = piece_divs[0].get_text(strip=True) if piece_divs else None
		if c == "- Pause -" or (not c and not p):
			continue
		if c and p:
			items.append(f"{c}: {p}")
		else:
			items.append(p or c)
	return items


def _parse_date(date_str: str, time_str: str) -> str:
	# convert "13.02.2026" + "20:00" into ISO8601
	try:
		dt = datetime.strptime(f"{date_str} {time_str}", "%d.%m.%Y %H:%M")
		return dt.isoformat()
	except Exception:
		return None


def scrape():
	resp = requests.get(LISTING_URL)
	resp.raise_for_status()

	soup = BeautifulSoup(resp.text, "html.parser")
	results = []

	# each event row is represented as a list item of the page
	# Approach: find all top-level list items (they start with day abbreviation)
	# Then extract date, time, tags, title, and ticket link if present.
	for li in soup.find_all("li"):
		raw_text = li.get_text(separator="|", strip=True)

		# Karneval protection
		if "Karneval" in raw_text:
			continue

		parts = [p.strip() for p in raw_text.split("|") if p.strip()]
		if len(parts) < 3:
			continue

		date_pattern = re.compile(r"\b\d{2}\.\d{2}\.\d{4}\b")
		time_pattern = re.compile(r"\b\d{2}:\d{2}\b")

		date_part = None
		time_part = None
		date_index = None
		time_index = None

		for i, part in enumerate(parts):
			if not date_part and date_pattern.search(part):
				date_part = date_pattern.search(part).group()
				date_index = i
			if not time_part and time_pattern.search(part):
				time_part = time_pattern.search(part).group()
				time_index = i

		if not date_part:
			continue

		date_iso = _parse_date(date_part, time_part or "")

		# Extract everything after time
		content_start = time_index + 1 if time_index is not None else date_index + 1
		content_parts = parts[content_start:]

		# Strip trailing UI chrome ("Tickets" button, "Favorit hinzufügen" bookmark button)
		for sentinel in ("Tickets", "Favorit hinzufügen"):
			if sentinel in content_parts:
				content_parts = content_parts[:content_parts.index(sentinel)]

		# Extract tags
		additional_info = [p for p in content_parts if p.startswith("#")]

		# Remove tags from content
		non_tag_parts = [p for p in content_parts if not p.startswith("#")]

		if not non_tag_parts:
			continue

		# Title is assumed to be the last remaining meaningful element
		title = non_tag_parts[-1]

		# Artist is everything before title
		artist_parts = non_tag_parts[:-1]
		artist = " | ".join(artist_parts).strip() if artist_parts else None

		# find ticket URL and event detail URL
		ticket_url = None
		detail_url = None
		for link in li.find_all("a", href=True):
			if "Tickets" in link.get_text(strip=True) and ticket_url is None:
				ticket_url = urljoin(BASE_URL, link["href"])
			if _EVENT_LINK_RE.match(link["href"]) and detail_url is None:
				detail_url = urljoin(BASE_URL, link["href"])

		results.append({
			"venue": "Kölner Philharmonie",
			"date_start": date_iso,
			"artist": artist,
			"title": title.strip(),
			"url": ticket_url,
			"additional_info": additional_info,
			"program": [],
			"_detail_url": detail_url,
		})

	with ThreadPoolExecutor(max_workers=8) as executor:
		futures = {executor.submit(_fetch_program, e["_detail_url"]): e for e in results if e["_detail_url"]}
		for future in as_completed(futures):
			futures[future]["program"] = future.result()

	for e in results:
		e.pop("_detail_url", None)

	return results

