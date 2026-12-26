#!/usr/bin/env python
"""
Season phase detector for LA Dodgers

Queries MLB StatsAPI to determine the current season phase:
- regular_season: LAD has started its season and has upcoming/active games
- postseason: LAD has upcoming/active postseason games
- offseason: No upcoming games for LAD, or the season has not started

This replaces the simple date-based heuristic with real schedule data.
"""

import requests
from datetime import datetime, timedelta
import logging

from regular_season import get_latest_season

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')

DODGERS_TEAM_ID = 119
BASE_URL = "https://statsapi.mlb.com/api/v1"

# MLB scopes postseason games by round, not a single "P" code:
# F = wild card, D = division series, L = championship series, W = World Series.
POSTSEASON_GAME_TYPES = ["F", "D", "L", "W"]
REGULAR_SEASON_GAME_TYPES = ["R"]

# Wide enough to span a first-round bye between the regular season and the DS.
POSTSEASON_LOOKAHEAD_DAYS = 10
REGULAR_SEASON_LOOKAHEAD_DAYS = 7

def get_dodgers_schedule(start_date, end_date, game_type=None):
    """
    Fetch Dodgers schedule from MLB StatsAPI
    
    Args:
        start_date: datetime object for start of range
        end_date: datetime object for end of range
        game_type: Optional game type code or list of codes
    
    Returns:
        List of game dictionaries
    """
    url = f"{BASE_URL}/schedule"
    params = {
        "sportId": 1,
        "teamId": DODGERS_TEAM_ID,
        "startDate": start_date.strftime("%Y-%m-%d"),
        "endDate": end_date.strftime("%Y-%m-%d"),
        "hydrate": "team,linescore"
    }
    
    if game_type:
        params["gameType"] = game_type
    
    try:
        response = requests.get(url, params=params, timeout=10)
        response.raise_for_status()
        data = response.json()
        
        games = []
        for date_entry in data.get("dates", []):
            for game in date_entry.get("games", []):
                games.append(game)
        
        return games
    except Exception as e:
        logging.error(f"Failed to fetch schedule: {e}")
        return []

def has_active_or_upcoming_games(games):
    """Check if any games are active or upcoming (not Final/Completed)"""
    for game in games:
        status = game.get("status", {}).get("detailedState", "")
        if status not in ["Final", "Completed", "Postponed", "Cancelled"]:
            return True
    return False

def dodgers_in_live_postseason(season):
    """
    True if the Dodgers are in this season's bracket, haven't been eliminated
    and the World Series isn't over.

    Between rounds the next series is listed with placeholder teams ("LAD/SD"),
    so a teamId schedule query returns nothing even though the Dodgers advanced.
    """
    url = f"{BASE_URL}/schedule/postseason/series"
    params = {"sportId": 1, "season": season, "hydrate": "team,seriesStatus(useOverride=true)"}
    try:
        response = requests.get(url, params=params, timeout=10)
        response.raise_for_status()
        series_groups = response.json().get("series", [])
    except Exception as e:
        logging.error(f"Failed to fetch postseason series: {e}")
        return False

    dodgers_in_bracket = False
    dodgers_eliminated = False
    world_series_over = False
    for group in series_groups:
        games = group.get("games", [])
        if not games:
            continue
        for game in games:
            teams = game.get("teams", {})
            team_ids = {teams.get(side, {}).get("team", {}).get("id") for side in ("home", "away")}
            if DODGERS_TEAM_ID in team_ids:
                dodgers_in_bracket = True
        series_status = games[-1].get("seriesStatus", {})
        if series_status.get("isOver") and series_status.get("losingTeam", {}).get("id") == DODGERS_TEAM_ID:
            dodgers_eliminated = True
        if group.get("series", {}).get("gameType") == "W":
            world_series_over = bool(series_status.get("isOver"))

    return dodgers_in_bracket and not dodgers_eliminated and not world_series_over

def detect_season_phase():
    """
    Detect current season phase for the Dodgers
    
    Returns:
        tuple: (phase, postseason_active, season_year)
        - phase: 'regular_season', 'postseason', or 'offseason'
        - postseason_active: boolean
        - season_year: int (latest season with completed games)
    """
    now = datetime.now()
    current_year = now.year

    # Regular season is checked first so a published postseason bracket can't flip
    # the phase while games still remain on the regular schedule.
    regular_window = now + timedelta(days=REGULAR_SEASON_LOOKAHEAD_DAYS)
    logging.info(f"Checking Dodgers schedule from {now.date()} to {regular_window.date()}")

    regular_games = get_dodgers_schedule(now, regular_window, game_type=REGULAR_SEASON_GAME_TYPES)
    logging.info(f"Found {len(regular_games)} regular season games in next {REGULAR_SEASON_LOOKAHEAD_DAYS} days")

    # Scheduled games alone don't start the season: they stay listed during a work
    # stoppage, and the regular season scripts need at least one completed game.
    latest_season = get_latest_season()
    if latest_season == current_year and regular_games and has_active_or_upcoming_games(regular_games):
        logging.info("✅ Phase detected: REGULAR_SEASON (active or upcoming regular season games)")
        return ("regular_season", False, current_year)

    postseason_window = now + timedelta(days=POSTSEASON_LOOKAHEAD_DAYS)
    postseason_games = get_dodgers_schedule(now, postseason_window, game_type=POSTSEASON_GAME_TYPES)
    logging.info(f"Found {len(postseason_games)} postseason games in next {POSTSEASON_LOOKAHEAD_DAYS} days")

    if postseason_games and has_active_or_upcoming_games(postseason_games):
        logging.info("✅ Phase detected: POSTSEASON (active or upcoming postseason games)")
        return ("postseason", True, current_year)

    if dodgers_in_live_postseason(current_year):
        logging.info("✅ Phase detected: POSTSEASON (Dodgers in bracket, World Series not over)")
        return ("postseason", True, current_year)

    # No upcoming games = offseason
    logging.info("✅ Phase detected: OFFSEASON (no upcoming games or season not started)")
    
    return ("offseason", False, latest_season)

def get_postseason_series_status():
    """
    Get detailed postseason series status if in postseason
    
    Returns:
        dict with series information or None
    """
    now = datetime.now()
    current_year = now.year
    
    url = f"{BASE_URL}/schedule/postseason/series"
    params = {
        "sportId": 1,
        "season": current_year,
        "hydrate": "team,seriesStatus"
    }
    
    try:
        response = requests.get(url, params=params, timeout=10)
        response.raise_for_status()
        data = response.json()
        
        # Find Dodgers' current series
        for series_group in data.get("series", []):
            for game in series_group.get("games", []):
                home_team = game.get("teams", {}).get("home", {}).get("team", {}).get("id")
                away_team = game.get("teams", {}).get("away", {}).get("team", {}).get("id")
                
                if DODGERS_TEAM_ID in [home_team, away_team]:
                    series_status = game.get("seriesStatus", {})
                    return {
                        "series_name": series_status.get("shortName", "Unknown"),
                        "is_over": series_status.get("isOver", False),
                        "result": series_status.get("result", "In Progress")
                    }
        
        return None
    except Exception as e:
        logging.error(f"Failed to fetch postseason series: {e}")
        return None

def main():
    """Test the phase detector"""
    phase, postseason_active, season_year = detect_season_phase()
    
    print(f"\n{'='*50}")
    print(f"Season Phase Detection Results")
    print(f"{'='*50}")
    print(f"Phase: {phase}")
    print(f"Postseason Active: {postseason_active}")
    print(f"Season Year: {season_year}")
    
    if postseason_active:
        series = get_postseason_series_status()
        if series:
            print(f"\nCurrent Series: {series['series_name']}")
            print(f"Status: {series['result']}")
    
    print(f"{'='*50}\n")

if __name__ == "__main__":
    main()
