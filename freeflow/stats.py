"""Usage statistics: how much was dictated, how fast, on which days and into which apps.

Only counts are kept (no text), in stats.json next to the config, so the numbers survive the history
being trimmed or cleared.  The first run is seeded from whatever history there is."""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from datetime import date, datetime, timedelta
from typing import Optional

from .config import CONFIG_PATH

log = logging.getLogger(__name__)
TYPING_WPM = 45          # an average typist, for the "time saved" figure


def count_words(text: str) -> int:
    return len((text or "").split())


class Stats:
    def __init__(self, path: Optional[str] = None, history=None):
        self.path = path or os.path.join(os.path.dirname(CONFIG_PATH), "stats.json")
        self._history = history
        self._lock = threading.Lock()
        self._data: Optional[dict] = None

    # ------------------------------------------------------------------
    @staticmethod
    def _empty() -> dict:
        return {"since": time.time(), "dictations": 0, "words": 0, "seconds": 0.0, "days": {}, "apps": {}}

    def _load(self) -> dict:
        if self._data is not None:
            return self._data
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict) or "days" not in data:
                raise ValueError("not a stats file")
            for key, value in self._empty().items():
                data.setdefault(key, value)
        except FileNotFoundError:
            data = self._seed()
        except Exception as e:
            log.warning("Could not read the statistics (%s); starting again", e)
            data = self._seed()
        self._data = data
        return data

    def _seed(self) -> dict:
        """No statistics yet: count what the history still holds."""
        data = self._empty()
        try:
            entries = self._history.entries(1000000) if self._history is not None else []
        except Exception:
            entries = []
        for e in reversed(entries):
            self._count(data, e.get("text") or "", float(e.get("duration") or 0), e.get("app") or "",
                        float(e.get("ts") or 0))
        if entries:
            data["since"] = min(float(e.get("ts") or time.time()) for e in entries)
            log.info("Statistics started from %d history entries", len(entries))
        return data

    @staticmethod
    def _count(data: dict, text: str, seconds: float, app: str, ts: float):
        words = count_words(text)
        if not words:
            return
        day = time.strftime("%Y-%m-%d", time.localtime(ts or time.time()))
        data["dictations"] += 1
        data["words"] += words
        data["seconds"] = round(data["seconds"] + seconds, 2)
        d = data["days"].setdefault(day, [0, 0, 0.0])
        d[0] += 1
        d[1] += words
        d[2] = round(d[2] + seconds, 2)
        app = (app or "other").lower()
        data["apps"][app] = data["apps"].get(app, 0) + words

    def add(self, text: str, seconds: float, app: str = "", ts: Optional[float] = None):
        with self._lock:
            data = self._load()
            self._count(data, text, seconds, app, ts or time.time())
            try:
                os.makedirs(os.path.dirname(self.path), exist_ok=True)
                tmp = self.path + ".tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(data, f, ensure_ascii=False)
                os.replace(tmp, self.path)
            except OSError as e:
                log.debug("statistics not saved: %s", e)

    def reset(self):
        with self._lock:
            self._data = self._empty()
            try:
                os.remove(self.path)
            except OSError:
                pass

    # ------------------------------------------------------------------
    def summary(self, today: Optional[date] = None) -> dict:
        """Everything the Stats page shows."""
        with self._lock:
            data = json.loads(json.dumps(self._load()))
        today = today or date.today()
        days = data["days"]

        def key(d: date) -> str:
            return d.strftime("%Y-%m-%d")

        # streaks: days in a row with at least one dictation (today may still be empty)
        current, d = 0, today
        if key(d) not in days:
            d -= timedelta(days=1)
        while key(d) in days:
            current += 1
            d -= timedelta(days=1)
        longest = run = 0
        prev = None
        for k in sorted(days):
            try:
                cur = datetime.strptime(k, "%Y-%m-%d").date()
            except ValueError:
                continue
            run = run + 1 if prev is not None and (cur - prev).days == 1 else 1
            longest = max(longest, run)
            prev = cur
        last14 = [(today - timedelta(days=i)) for i in range(13, -1, -1)]
        week = sum(days.get(key(today - timedelta(days=i)), [0, 0, 0])[1] for i in range(7))
        minutes = data["seconds"] / 60.0
        words = data["words"]
        apps = sorted(data["apps"].items(), key=lambda kv: -kv[1])[:6]
        return {
            "since": data["since"], "dictations": data["dictations"], "words": words, "minutes": minutes,
            "wpm": (words / minutes) if minutes > 0.5 else 0.0,
            "saved_minutes": max(0.0, words / TYPING_WPM - minutes),
            "days_used": len(days), "streak": current, "longest_streak": max(longest, current),
            "week_words": week, "today_words": days.get(key(today), [0, 0, 0])[1],
            "last14": [(d.strftime("%a %d"), days.get(key(d), [0, 0, 0])[1]) for d in last14],
            "apps": [(a, w, (w / words) if words else 0.0) for a, w in apps],
        }
