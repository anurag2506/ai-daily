"""Offline tests for parsing and ranking. Run: python3 -m unittest -v"""
import unittest

import app

NOW = 1_800_000_000.0
H = 3600


def item(title, source, age_h=1.0, weight=1.5, url=None, summary="", **extra):
    return {"title": title, "url": url or f"https://{source.lower().replace(' ', '')}.com/{abs(hash(title))}",
            "ts": NOW - age_h * H, "summary": summary, "source": source, "tag": "News",
            "weight": weight, "cap": extra.pop("cap", app.DEFAULT_CAP), **extra}


def filler(n, source="Filler", age_h=5.0):
    """n unrelated stories, each from its own source, sharing no words."""
    return [item(f"alpha{i} bravo{i} charlie{i} delta{i}", f"{source}{i}", age_h=age_h, weight=1.0)
            for i in range(n)]


class ParseTests(unittest.TestCase):
    def test_rss(self):
        xml = b"""<rss version="2.0"><channel>
          <item><title>OpenAI ships a &amp; new model today</title><link>https://example.com/a?utm_source=x</link>
            <pubDate>Wed, 30 Dec 2026 10:00:00 GMT</pubDate>
            <description>&lt;p&gt;Big &lt;b&gt;news&lt;/b&gt; for developers.&lt;/p&gt; The post X appeared first on Y.</description></item>
          <item><title>No date so it is skipped</title><link>https://example.com/b</link></item>
          <item><title>Bad link is skipped too</title><link>javascript:alert(1)</link>
            <pubDate>Wed, 30 Dec 2026 10:00:00 GMT</pubDate></item>
        </channel></rss>"""
        items = app.parse_feed(xml)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["title"], "OpenAI ships a & new model today")
        self.assertEqual(items[0]["summary"], "Big news for developers.")
        self.assertEqual(items[0]["ts"], 1798624800.0)

    def test_atom(self):
        xml = b"""<feed xmlns="http://www.w3.org/2005/Atom"><entry>
          <title>Notes on the new agent framework</title>
          <link rel="self" href="https://example.com/self"/>
          <link rel="alternate" href="https://example.com/post"/>
          <published>2026-12-30T10:00:00Z</published><updated>2026-12-30T12:00:00Z</updated>
          <summary type="html">&lt;script&gt;alert(1)&lt;/script&gt;Short take.</summary>
        </entry></feed>"""
        items = app.parse_feed(xml)
        self.assertEqual(items[0]["url"], "https://example.com/post")
        self.assertEqual(items[0]["summary"], "Short take.")
        self.assertEqual(items[0]["ts"], 1798624800.0)

    def test_unrequested_gzip_is_decoded(self):
        import gzip
        self.assertEqual(app.maybe_gunzip(gzip.compress(b"<rss/>")), b"<rss/>")
        self.assertEqual(app.maybe_gunzip(b"<rss/>"), b"<rss/>")

    def test_ai_filter(self):
        self.assertTrue(app.is_ai("Anthropic limits data retention"))
        self.assertTrue(app.is_ai("Why LLMs fail at arithmetic"))
        self.assertFalse(app.is_ai("Apple delays the next iPad"))
        self.assertFalse(app.is_ai("Hawaii volcano erupts again"))  # "ai" inside a word

    def test_url_key_ignores_tracking(self):
        self.assertEqual(app.url_key("https://www.Example.com/a/?utm_source=hn&id=3"),
                         app.url_key("https://example.com/a?id=3"))


class ConfigTests(unittest.TestCase):
    def test_sources_file_is_well_formed(self):
        tabs = app.load_tabs()
        self.assertEqual([t["id"] for t in tabs], ["ai", "india", "world", "business"])
        for tab in tabs:
            self.assertTrue(tab["name"] and tab["sources"])
            if tab.get("exclude"):
                app.re.compile(tab["exclude"])
            for src in tab["sources"]:
                self.assertTrue(src["url"].startswith("https://"), src)
                self.assertIn(src.get("type", "rss"), app.FETCHERS, src)
                wanted = src.get("filter") or []
                for f in [wanted] if isinstance(wanted, str) else wanted:
                    self.assertIn(f, app.FILTERS, src)
                self.assertGreater(src["weight"], 0)

    def test_startup_and_india_filters(self):
        startup, india = app.FILTERS["startup"], app.FILTERS["india"]
        self.assertTrue(startup("Acme raises $40M Series B led by Sequoia"))
        self.assertTrue(startup("Stripe acquires a payments startup"))
        self.assertFalse(startup("Senate passes the budget bill"))
        self.assertTrue(india("Bengaluru fintech posts first profit"))
        self.assertTrue(india("Revenue crosses Rs 700 Cr in FY26"))
        self.assertFalse(india("Indiana startup opens a second plant"))

    def test_tab_exclude_and_watchlist(self):
        tab = {"id": "b", "name": "B", "exclude": "stocks? to watch", "watchlist": ["Eternal", "Swiggy"]}
        now = app.time.time()
        def fresh(title, source):
            it = item(title, source, 1, 1.5)
            it["ts"] = now - 3600
            return it
        got = ([fresh("Stocks to watch today: five picks for traders", "A"),
                fresh("Eternal posts record quarterly profit on quick commerce", "B"),
                fresh("Cement makers raise prices across southern markets", "C")],
               {"name": "A", "ok": True, "count": 3, "error": "", "tag": ""})
        out = app.build_tab(tab, [got])
        titles = [a["title"] for a in out["articles"]]
        self.assertEqual(len(titles), 2)                      # the stock-tip headline is dropped
        self.assertTrue(titles[0].startswith("Eternal"))      # same weight and age: the boost decides
        self.assertEqual(out["articles"][0]["watch"], "Eternal")
        self.assertEqual(out["articles"][1]["watch"], "")

    def test_watchlist_matches_whole_words_only(self):
        match = app.watch_matcher(["Eternal", "Ola Electric"])
        self.assertEqual(match("ETERNAL shares rise"), "Eternal")
        self.assertEqual(match("Ola Electric recalls scooters"), "Ola Electric")
        self.assertEqual(match("Eternally optimistic founders"), "")


class RankTests(unittest.TestCase):
    def test_same_story_from_three_outlets_merges_and_wins(self):
        items = filler(20) + [
            item("Meta AI chief Alexandr Wang says humans are stupid in leaked remarks", "The Decoder", 3, 1.4),
            item("Meta's AI chief called humans stupid in leaked remarks", "The Verge", 4, 1.5),
            item("Leaked remarks: Alexandr Wang of Meta calls humans stupid", "TechCrunch", 5, 1.5),
            item("Nvidia reports record quarterly datacenter revenue", "Wired", 3, 1.4),
        ]
        top, _ = app.rank(items, now=NOW)
        self.assertIn("Meta", top[0]["title"])
        self.assertEqual(len(top[0]["also"]), 2)
        self.assertEqual(sum("stupid" in a["title"] for a in top), 1)

    def test_unrelated_stories_do_not_merge(self):
        items = filler(20) + [
            item("Anthropic removes Claude feature that scanned devices", "The Verge", 2),
            item("OpenAI prioritizes revenue ahead of planned IPO", "The Decoder", 2),
        ]
        top, _ = app.rank(items, now=NOW)
        self.assertTrue(all(not a["also"] for a in top))

    def test_same_url_merges_and_carries_hn_points(self):
        url = "https://example.com/big-launch"
        items = filler(20) + [
            item("Lab announces flagship model", "OpenAI", 2, 2.6, url=url),
            item("Flagship model announced (discussion)", "Hacker News", 1, 1.0, url=url + "?utm_source=hn",
                 points=800, discussion="https://news.ycombinator.com/item?id=1"),
        ]
        top, _ = app.rank(items, now=NOW)
        self.assertEqual(top[0]["source"], "OpenAI")
        self.assertEqual(top[0]["points"], 800)
        self.assertEqual(top[0]["also"], ["Hacker News"])

    def test_per_source_cap(self):
        def flood(weight):
            many = [item(f"exclusive{i} startup{i} funding{i} round{i}", "TechCrunch", 1 + i * 0.1, weight)
                    for i in range(10)]
            top, _ = app.rank(filler(30) + many, now=NOW)
            self.assertEqual(len(top), 15)
            return sum(a["source"] == "TechCrunch" for a in top)
        self.assertEqual(flood(1.2), app.DEFAULT_CAP)   # on par with the rest: capped
        self.assertIn(flood(3.0), (3, 4, 5))            # far stronger: a few extra, never a flood

    def test_headline_only_items_need_stronger_match(self):
        items = filler(20) + [
            item("Anthropic removes Claude feature that silently scanned devices", "The Verge", 3,
                 summary="The company pulled the device scanner after backlash."),
            item("Claude silently sabotaged project over ethical judgments", "Hacker News", 2, 1.0,
                 points=600, discussion="https://news.ycombinator.com/item?id=2"),
        ]
        top, _ = app.rank(items, now=NOW)
        self.assertEqual(sum("Claude" in a["title"] for a in top), 2)

    def test_near_duplicates_are_listed_once_without_merging(self):
        items = filler(20) + [
            item("Chipmaker unveils wafer plant in Arizona desert", "A", 2, 2.0, summary="Fab opens in 2028."),
            item("Chipmaker unveils wafer plant in Arizona desert", "B", 3, 2.0, summary="Fab opens in 2028."),
        ]
        old = app.SIM_THRESHOLD, app.SIM_THRESHOLD_BARE
        app.SIM_THRESHOLD = app.SIM_THRESHOLD_BARE = 2.0  # merging off: only suppression can act
        try:
            top, _ = app.rank(items, now=NOW)
        finally:
            app.SIM_THRESHOLD, app.SIM_THRESHOLD_BARE = old
        hits = [a for a in top if "Chipmaker" in a["title"]]
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["source"], "A")
        self.assertEqual(hits[0]["also"], [])

    def test_window_widens_on_slow_days(self):
        top, window = app.rank(filler(20, age_h=60), now=NOW)
        self.assertEqual(len(top), 15)
        self.assertEqual(window, 72)

    def test_newer_beats_older_and_ranks_are_sequential(self):
        items = filler(20) + [item("Fresh story about robotics lab alpha", "A", 1, 2.0),
                              item("Stale story about chip fab beta", "B", 10, 2.0)]
        top, _ = app.rank(items, now=NOW)
        titles = [a["title"] for a in top]
        self.assertLess(titles.index("Fresh story about robotics lab alpha"),
                        titles.index("Stale story about chip fab beta"))
        self.assertEqual([a["rank"] for a in top], list(range(1, 16)))

    def test_weak_hn_only_story_is_dropped(self):
        items = filler(20) + [item("Show HN: my weekend agent toy", "Hacker News", 1, 9.0, points=40)]
        top, _ = app.rank(items, now=NOW)
        self.assertFalse(any(a["source"] == "Hacker News" for a in top))

    def test_recap_filler_is_demoted(self):
        items = filler(20) + [item("2026 year in review for our newsletter", "A", 1, 2.0),
                              item("Regulators open probe into model training data", "B", 1, 2.0)]
        top, _ = app.rank(items, now=NOW)
        titles = [a["title"] for a in top]
        self.assertLess(titles.index("Regulators open probe into model training data"),
                        titles.index("2026 year in review for our newsletter"))


if __name__ == "__main__":
    unittest.main()
