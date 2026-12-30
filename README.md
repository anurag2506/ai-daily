# AI Daily

The 15 AI stories worth reading today, on one page. Rebuilt every hour by GitHub Actions and served from GitHub Pages.

## How the list is chosen

`app.py` pulls the feeds in `sources.json`, merges different outlets' coverage of the same story, and scores each story on:

- **Source**: each feed has a weight (primary lab announcements highest).
- **Coverage**: a story carried by several outlets gets a bonus per extra outlet.
- **Traction**: points on the Hacker News front page.
- **Recency**: score halves every 24 hours. The window starts at 30 hours and widens on slow days.

No single outlet can fill the list: past two stories, its single-source stories are heavily discounted.

## Sources

| Kind | Feeds |
| :- | :- |
| Labs | OpenAI, Google DeepMind, Google AI, Hugging Face |
| News | Techmeme, MIT Technology Review, Ars Technica, TechCrunch, The Verge, The Decoder, Wired |
| Digests | Import AI, TLDR AI, Last Week in AI |
| Analysis | Simon Willison, Latent Space, Interconnects, One Useful Thing |
| Community | Hacker News front page (AI stories only) |
| Research | Hugging Face daily papers |

To add or drop a feed, edit `sources.json` and push. Any RSS or Atom URL works; `weight` sets how much the source counts and `ai_filter` keeps only AI stories from a general feed.

## Run it locally

Python 3.9+ and nothing else.

```
python3 app.py                    # preview at http://127.0.0.1:8765
python3 app.py --check            # source health and today's list in the terminal
python3 app.py --build --out X    # write the static page that CI deploys
python3 -m unittest               # tests (offline)
```

## Using the page

Click a story to open it; it dims once read (tracked in your browser only). `j` / `k` move, `o` opens, `x` toggles read. Sources that failed in the last build are struck through in the footer.

## Good to know

- GitHub pauses scheduled workflows after 60 days without a commit to the repo. If the page says it is stale, re-enable the workflow under the Actions tab.
- Story matching is word-based, so two outlets that describe the same event very differently can show up as separate entries.
