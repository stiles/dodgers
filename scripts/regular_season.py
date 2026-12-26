#!/usr/bin/env python
"""
Regular season game filter for the boxscores archive

The archive also holds postseason games and spring exhibitions, and its
is_final flag can go stale if a game is captured before MLB marks it final.
The MLB schedule is the source for which games count.
"""

from datetime import datetime

import pandas as pd
import requests

DODGERS_TEAM_ID = 119
SCHEDULE_URL = "https://statsapi.mlb.com/api/v1/schedule"


def get_completed_regular_season_pks(season: int) -> set:
    """Game PKs for completed Dodgers regular season games.

    Request errors are raised: an empty set would be indistinguishable from
    a season that hasn't started.
    """
    params = {
        "sportId": 1,
        "teamId": DODGERS_TEAM_ID,
        "season": season,
        "gameType": "R",
    }
    response = requests.get(SCHEDULE_URL, params=params, timeout=30)
    response.raise_for_status()

    pks = set()
    for date_entry in response.json().get("dates", []):
        for game in date_entry.get("games", []):
            status = game.get("status", {})
            if status.get("abstractGameState") != "Final":
                continue
            # Postponed/cancelled games report 'Final' but have no result
            if status.get("detailedState") in ("Postponed", "Cancelled"):
                continue
            pks.add(int(game["gamePk"]))
    return pks


def get_latest_season() -> int:
    """Most recent season with a completed Dodgers regular season game.

    The calendar year has no games from Jan. 1 until opening day, which a
    work stoppage can push back.
    """
    season = datetime.now().year
    while not get_completed_regular_season_pks(season):
        season -= 1
    return season


def filter_regular_season(boxes_df: pd.DataFrame, season: int) -> pd.DataFrame:
    """Completed regular season games in date order, indexed from 0"""
    pks = get_completed_regular_season_pks(season)
    games = boxes_df[boxes_df["game_pk"].astype(int).isin(pks)]
    return games.sort_values("date").reset_index(drop=True)
