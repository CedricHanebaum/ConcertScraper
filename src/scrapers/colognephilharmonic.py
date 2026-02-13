import re
import requests
from bs4 import BeautifulSoup
from datetime import datetime
from urllib.parse import urljoin

BASE_URL = "https://www.koelner-philharmonie.de"
LISTING_URL = "https://www.koelner-philharmonie.de/de/konzerte"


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

		# Stop at "Tickets"
		if "Tickets" in content_parts:
			tickets_index = content_parts.index("Tickets")
			content_parts = content_parts[:tickets_index]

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

		# find URL
		url = None
		for link in li.find_all("a", href=True):
			if "Tickets" in link.get_text(strip=True):
				url = urljoin(BASE_URL, link["href"])
				break

		print(raw_text)

		results.append({
			"venue": "Kölner Philharmonie",
			"date_start": date_iso,
			"artist": artist,
			"title": title.strip(),
			"url": url,
			"additional_info": additional_info
		})

	return results

