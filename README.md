# Feeder Cattle P&L — Ring-side

Feeder cattle profit/loss and max-bid calculator, one self-contained web page.

- Calculator: https://121farmsllc-oss.github.io/feeder-ringside/
- Ring-side mode (live auction bidding): https://121farmsllc-oss.github.io/feeder-ringside/#ring

Your numbers are saved only in your own browser on that device (`localStorage`). Nothing is sent anywhere.
The page has only default example numbers and public market data. Not financial advice.

## Live Cattle futures

- `index.html` has a built-in CME Live Cattle (LE) strip, so it works offline and straight from a file.
- When it's opened from the website, the page also loads `futures.json` from this repo. If that file is newer than the built-in strip, the page uses it and keeps a copy on the phone for offline use. If the file is missing or the phone is offline, the page quietly uses what it already has.
- The workflow (`ops/update-futures.yml`; see "Turning on auto-refresh" below) runs `scripts/update_futures.py` on weekdays after the close (22:30 UTC) and again the next morning (11:30 UTC, to pick up the final settlements). It commits `futures.json` when prices change. You can also run it by hand from the Actions tab ("Run workflow").
- Sources: CME Group settlements first. That source often blocks cloud servers, so Yahoo Finance per-contract daily closes are the fallback. Once the session is final, those closes match the CME settlements. The script leaves out any contract it can't get a fresh price for, and it never writes the file with fewer than 6 contracts.

Run it locally with `python3 scripts/update_futures.py --dry-run` (standard library only, Python 3.9+).

## Turning on auto-refresh (one-time)

The publishing token didn't have GitHub's `workflow` permission, so the workflow is stored at `ops/update-futures.yml` and isn't active yet. To turn it on, do either of these:

- **On github.com:** open this repo, choose **Add file → Create new file**, name it `.github/workflows/update-futures.yml`, paste in the contents of `ops/update-futures.yml`, and commit.
- **From a terminal:** run `gh auth refresh -h github.com -s workflow`, then `git mv ops/update-futures.yml .github/workflows/update-futures.yml && git commit -m "Enable futures workflow" && git push`.

Until then, `futures.json` holds the Oct 2, 2026 settlements, entered by hand.

## Cash feeder market averages

- `market_averages.json` holds USDA AMS auction averages by weight band: beef-breed steers and heifers (Medium and Large 1) and Holstein/dairy steers (Dairy Steers Large 3). Holstein feeder heifers are N/A.
- `scripts/update_market_averages.py` downloads the latest USDA AMS "Livestock Weighted Average Report" PDFs from `https://www.ams.usda.gov/mnreports/ams_<id>.pdf` and rebuilds the file. It needs Python 3.9+ and poppler's `pdftotext`. Beef markets: Joplin MO, Oklahoma City, Russell IA, Knoxville IA, Bassett NE, Kearney NE, Ogallala NE, Beaver OK, Torrington WY, Sioux Falls SD (latest report, 21 days old at most). Holstein: East Tennessee graded Holstein sale and Centennial CO monthly dairy feeder sale (45 days old at most).
- It never invents prices. If fewer than 4 beef markets come back, the existing file is left alone and the script exits 2. A Holstein band with no recent lots is written as null and shows as N/A.
- When hosted, `index.html` loads `market_averages.json` and keeps the newest copy on the device (`feederCattleMarketAvg_v1`). The page re-checks `futures.json` and `market_averages.json` when it comes back to the foreground (at most once every 30 seconds). The **↻ Refresh** button on the ring-side screen checks right away.
- Run it locally: `python3 scripts/update_market_averages.py --dry-run`.
