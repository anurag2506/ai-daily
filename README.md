# AI Daily

The 15 stories worth reading today, in four tabs: **AI**, **India startups**, **World startups** and **Business** (Indian companies). Rebuilt by GitHub Actions and served from GitHub Pages.

## How each list is chosen

`app.py` pulls the feeds listed for each tab in `sources.json`, merges different outlets' coverage of the same story, and scores each story on:

- **Source**: each feed has a weight (primary sources and careful outlets highest).
- **Coverage**: a story carried by several outlets gets a bonus per extra outlet.
- **Traction**: points on the Hacker News front page, where that feed is used.
- **Recency**: score halves every 24 hours. The window starts at 30 hours and widens on slow days.
- **Watchlist** (Business tab): stories naming a company on the tab's `watchlist` score 1.6x and carry the company's name as a label.

No single outlet can fill a list: past two stories, its single-source stories are heavily discounted.

## Sources

| Tab | Feeds |
| :- | :- |
| AI | OpenAI, Google DeepMind, Google AI, Hugging Face, Techmeme, MIT Technology Review, Ars Technica, TechCrunch, The Verge, The Decoder, Wired, Import AI, TLDR AI, Last Week in AI, Simon Willison, Latent Space, Interconnects, One Useful Thing, Hacker News, Hugging Face daily papers |
| India startups | Inc42, Entrackr, ET Tech (funding and startups), CNBC-TV18 Startups, YourStory, The Ken, The Arc, plus India stories from TechCrunch, Techmeme and Tech in Asia |
| World startups | Crunchbase News, TechCrunch (startups and venture), Sifted, Tech.eu, EU-Startups, Tech in Asia, GeekWire, Y Combinator, Newcomer, Not Boring, The Generalist, SaaStr, plus startup stories from Techmeme, Axios, Rest of World and Hacker News |
| Business | Mint, Economic Times, Business Standard, BusinessLine, The Hindu, NDTV Profit, CNBC-TV18, Fortune India, Indian Express, Business Today, India Today, Finshots, Zerodha Daily Brief, The Core |

## Changing things

Everything is in `sources.json`; edit and push.

- **Add or drop a feed**: any RSS or Atom URL works. `weight` sets how much the source counts. `filter` keeps only matching stories from a general feed: `"ai"`, `"startup"` or `"india"`.
- **Follow other companies**: edit the Business tab's `watchlist`.
- **Hide a kind of headline**: add to a tab's `exclude` pattern (the Business tab uses it to drop stock tips and live market blogs).
- **Add a tab**: add another object to `tabs` with an `id`, a `name` and `sources`.

## Run it locally

Python 3.9+ and nothing else.

```
python3 app.py                    # preview at http://127.0.0.1:8765
python3 app.py --check            # source health and every tab's list in the terminal
python3 app.py --build --out X    # write the static page that CI deploys
python3 -m unittest               # tests (offline)
```

## Using the page

Click a story to open it; it dims once read (tracked in your browser only). The number beside each tab is how many stories there are still unread. `1` to `4` switch tabs, `j` / `k` move, `o` opens, `x` toggles read. Each tab has its own link (`#india`, `#world`, `#business`). Sources that failed in the last build are struck through in the footer.

## Good to know

- The workflow asks GitHub for a build twice an hour, but GitHub skips many scheduled runs, so real updates can be hours apart. The header turns orange when the data is more than 8 hours old. Pushing any commit, or pressing "Run workflow" under the Actions tab, rebuilds at once.
- GitHub pauses scheduled workflows after 60 days without a commit to the repo. Re-enable the workflow under the Actions tab if that happens.
- Story matching is word-based, so two outlets that describe the same event very differently can show up as separate entries.
