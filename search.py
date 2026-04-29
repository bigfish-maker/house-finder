#!/usr/bin/env python3
"""
Facebook Rental Search – The Gambia
Searches Facebook Marketplace and relevant Facebook groups for house/apartment
rentals in The Gambia. Requires a Facebook account to access Marketplace.
"""

import os
import sys
import json
import time
import argparse
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv
from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout
from rich.console import Console
from rich.table import Table
from rich.panel import Panel
from rich import print as rprint

load_dotenv()
console = Console()

# Facebook groups known to post Gambia rentals
GAMBIA_RENTAL_GROUPS = [
    "https://www.facebook.com/groups/gambiarentals",
    "https://www.facebook.com/groups/gambiahouserental",
    "https://www.facebook.com/groups/realestatethegambia",
    "https://www.facebook.com/groups/gambiaproperties",
    "https://www.facebook.com/groups/gambiaaccommodation",
]

MARKETPLACE_SEARCH_TERMS = [
    "house rent Gambia",
    "apartment rent Gambia",
    "house rental Banjul",
    "house rental Serrekunda",
    "compound rent Gambia",
]

MARKETPLACE_BASE = (
    "https://www.facebook.com/marketplace/gambia/rentals"
    "?sortBy=creation_time_descend&exact=false"
)


def login(page, email: str, password: str) -> bool:
    """Log in to Facebook. Returns True on success."""
    console.print("[bold blue]Logging in to Facebook...[/bold blue]")
    page.goto("https://www.facebook.com/login", wait_until="domcontentloaded")

    try:
        page.fill('input[name="email"]', email, timeout=10_000)
        page.fill('input[name="pass"]', password, timeout=10_000)
        page.click('button[name="login"]', timeout=10_000)
        # Wait for redirect away from login page
        page.wait_for_url(lambda url: "login" not in url, timeout=20_000)
        console.print("[bold green]Login successful.[/bold green]")
        return True
    except PWTimeout:
        console.print("[bold red]Login timed out. Check credentials or network.[/bold red]")
        return False
    except Exception as exc:
        console.print(f"[bold red]Login error: {exc}[/bold red]")
        return False


def dismiss_popups(page):
    """Dismiss common Facebook dialog overlays."""
    for selector in [
        'div[aria-label="Close"]',
        'div[aria-label="Dismiss"]',
        '[data-testid="cookie-policy-manage-dialog-accept-button"]',
    ]:
        try:
            btn = page.query_selector(selector)
            if btn and btn.is_visible():
                btn.click()
                time.sleep(0.5)
        except Exception:
            pass


def scrape_marketplace(page, max_results: int = 30) -> list[dict]:
    """Scrape Facebook Marketplace rentals in the Gambia."""
    results = []
    seen_urls = set()

    console.print(f"\n[bold cyan]Searching Marketplace...[/bold cyan]")
    page.goto(MARKETPLACE_BASE, wait_until="domcontentloaded")
    time.sleep(3)
    dismiss_popups(page)

    # Also search by keyword terms
    search_urls = [MARKETPLACE_BASE] + [
        f"https://www.facebook.com/marketplace/gambia/search"
        f"?query={term.replace(' ', '%20')}&exact=false"
        for term in MARKETPLACE_SEARCH_TERMS
    ]

    for url in search_urls:
        if len(results) >= max_results:
            break

        try:
            page.goto(url, wait_until="domcontentloaded")
            time.sleep(3)
            dismiss_popups(page)

            # Scroll to load more listings
            for _ in range(3):
                page.keyboard.press("End")
                time.sleep(1.5)

            listings = page.query_selector_all('a[href*="/marketplace/item/"]')
            console.print(f"  Found {len(listings)} listing elements at: {url[:80]}...")

            for listing in listings:
                if len(results) >= max_results:
                    break
                try:
                    href = listing.get_attribute("href") or ""
                    if not href or href in seen_urls:
                        continue
                    seen_urls.add(href)

                    full_url = (
                        href if href.startswith("http") else f"https://www.facebook.com{href}"
                    )
                    # Strip query params from URL for dedup
                    clean_url = full_url.split("?")[0]
                    if clean_url in seen_urls:
                        continue
                    seen_urls.add(clean_url)

                    # Extract visible text from the listing card
                    text = listing.inner_text().strip()
                    lines = [l.strip() for l in text.splitlines() if l.strip()]

                    title = lines[0] if lines else "N/A"
                    price = next((l for l in lines if any(c in l for c in ["D", "$", "€", "GMD", "dalasi"])), "Price not listed")
                    location = next((l for l in lines if any(k in l.lower() for k in ["banjul", "serrekunda", "bakau", "kololi", "gambia", "brufut", "sukuta", "brikama"])), "")

                    results.append({
                        "source": "Marketplace",
                        "title": title,
                        "price": price,
                        "location": location or "Gambia",
                        "url": clean_url,
                        "raw_text": " | ".join(lines[:5]),
                    })
                except Exception:
                    continue
        except Exception as exc:
            console.print(f"  [yellow]Skipped URL ({exc})[/yellow]")
            continue

    return results


def scrape_group(page, group_url: str, max_results: int = 20) -> list[dict]:
    """Scrape rental posts from a Facebook group."""
    results = []
    seen_ids = set()

    try:
        page.goto(group_url, wait_until="domcontentloaded")
        time.sleep(3)
        dismiss_popups(page)

        # Check we landed on a valid group page
        if "You must log in" in page.content() or page.url == "https://www.facebook.com/":
            console.print(f"  [yellow]Group not accessible: {group_url}[/yellow]")
            return []

        group_name = page.title().replace(" | Facebook", "").strip() or group_url.split("/")[-1]
        console.print(f"  Scraping group: [bold]{group_name}[/bold]")

        # Scroll to load posts
        for _ in range(4):
            page.keyboard.press("End")
            time.sleep(1.5)

        # Find post containers
        posts = page.query_selector_all('[data-pagelet^="FeedUnit"], article, [role="article"]')
        if not posts:
            # Fallback: grab all links to posts
            posts = page.query_selector_all('a[href*="/groups/"][href*="/posts/"]')

        for post in posts[:max_results]:
            try:
                text = post.inner_text().strip()
                keywords = ["rent", "rental", "bedroom", "house", "apartment", "compound", "let", "available"]
                if not any(k in text.lower() for k in keywords):
                    continue

                # Try to find a post link
                link_el = post.query_selector('a[href*="/posts/"]') or post.query_selector('a[href*="/permalink/"]')
                url = ""
                if link_el:
                    href = link_el.get_attribute("href") or ""
                    url = href if href.startswith("http") else f"https://www.facebook.com{href}"
                    post_id = url.split("/posts/")[-1].split("/")[0] if "/posts/" in url else url
                    if post_id in seen_ids:
                        continue
                    seen_ids.add(post_id)

                lines = [l.strip() for l in text.splitlines() if l.strip()]
                title = lines[0][:120] if lines else "Rental post"
                price = next((l for l in lines if any(c in l for c in ["D", "$", "GMD", "dalasi", "/month", "per month"])), "Price not listed")
                location = next((l for l in lines if any(k in l.lower() for k in ["banjul", "serrekunda", "bakau", "kololi", "gambia", "brufut", "sukuta", "brikama"])), "")

                results.append({
                    "source": f"Group: {group_name}",
                    "title": title,
                    "price": price,
                    "location": location or "Gambia",
                    "url": url or group_url,
                    "raw_text": " | ".join(lines[:5]),
                })
            except Exception:
                continue

    except Exception as exc:
        console.print(f"  [yellow]Error scraping {group_url}: {exc}[/yellow]")

    return results


def display_results(results: list[dict]):
    """Render results in a Rich table."""
    if not results:
        console.print("\n[bold red]No listings found.[/bold red]")
        return

    table = Table(
        title=f"Gambia House Rentals — {len(results)} listing(s) found",
        show_lines=True,
        highlight=True,
    )
    table.add_column("#", style="dim", width=3)
    table.add_column("Source", style="cyan", max_width=22)
    table.add_column("Title", style="bold white", max_width=40)
    table.add_column("Price", style="green", max_width=20)
    table.add_column("Location", style="yellow", max_width=20)
    table.add_column("URL", style="blue", max_width=50)

    for i, r in enumerate(results, 1):
        table.add_row(
            str(i),
            r["source"],
            r["title"],
            r["price"],
            r["location"],
            r["url"],
        )

    console.print(table)


def save_results(results: list[dict], output_file: str):
    """Save results to a JSON file."""
    data = {
        "generated_at": datetime.utcnow().isoformat() + "Z",
        "total": len(results),
        "listings": results,
    }
    Path(output_file).write_text(json.dumps(data, indent=2, ensure_ascii=False))
    console.print(f"\n[bold green]Results saved to {output_file}[/bold green]")


def main():
    parser = argparse.ArgumentParser(
        description="Search Facebook & Marketplace for house rentals in The Gambia"
    )
    parser.add_argument("--email", default=os.getenv("FB_EMAIL"), help="Facebook email")
    parser.add_argument("--password", default=os.getenv("FB_PASSWORD"), help="Facebook password")
    parser.add_argument("--max", type=int, default=50, help="Max listings to collect (default: 50)")
    parser.add_argument("--output", default="results.json", help="Save results to this JSON file")
    parser.add_argument("--headless", action="store_true", help="Run browser in headless mode")
    parser.add_argument("--marketplace-only", action="store_true", help="Skip group search")
    parser.add_argument("--groups-only", action="store_true", help="Skip Marketplace search")
    args = parser.parse_args()

    if not args.email or not args.password:
        console.print(
            Panel(
                "[bold red]Facebook credentials required.[/bold red]\n\n"
                "Set [cyan]FB_EMAIL[/cyan] and [cyan]FB_PASSWORD[/cyan] in a [cyan].env[/cyan] file,\n"
                "or pass [cyan]--email[/cyan] and [cyan]--password[/cyan] flags.\n\n"
                "Copy [cyan].env.example[/cyan] to [cyan].env[/cyan] and fill in your details.",
                title="Missing Credentials",
            )
        )
        sys.exit(1)

    console.print(
        Panel(
            "[bold green]Gambia House Rental Finder[/bold green]\n"
            "Searching Facebook Marketplace and Facebook groups\n"
            "for houses and apartments to rent in The Gambia.",
            title="Starting Search",
        )
    )

    all_results = []

    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            headless=args.headless,
            args=["--disable-blink-features=AutomationControlled"],
        )
        context = browser.new_context(
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0.0.0 Safari/537.36"
            ),
            viewport={"width": 1280, "height": 900},
            locale="en-GB",
        )
        page = context.new_page()

        if not login(page, args.email, args.password):
            browser.close()
            sys.exit(1)

        # --- Marketplace ---
        if not args.groups_only:
            marketplace_results = scrape_marketplace(page, max_results=args.max)
            console.print(f"  [green]Marketplace: {len(marketplace_results)} listing(s)[/green]")
            all_results.extend(marketplace_results)

        # --- Groups ---
        if not args.marketplace_only:
            console.print(f"\n[bold cyan]Searching Facebook Groups...[/bold cyan]")
            for group_url in GAMBIA_RENTAL_GROUPS:
                remaining = args.max - len(all_results)
                if remaining <= 0:
                    break
                group_results = scrape_group(page, group_url, max_results=min(20, remaining))
                console.print(f"  [green]{len(group_results)} rental post(s) from this group[/green]")
                all_results.extend(group_results)

        browser.close()

    # Deduplicate by URL
    seen = set()
    unique_results = []
    for r in all_results:
        key = r["url"] or r["title"]
        if key not in seen:
            seen.add(key)
            unique_results.append(r)

    display_results(unique_results)

    if unique_results:
        save_results(unique_results, args.output)


if __name__ == "__main__":
    main()
