from tenders.scrapers.base import Listing, Scraper
from tenders.scrapers.cppp import CpppScraper
from tenders.scrapers.gem import GemScraper

SCRAPERS: dict[str, type] = {"gem": GemScraper, "cppp": CpppScraper}

__all__ = ["SCRAPERS", "CpppScraper", "GemScraper", "Listing", "Scraper"]
