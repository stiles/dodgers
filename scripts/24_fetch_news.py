import re
import requests
from bs4 import BeautifulSoup
import json
import os
import tweepy
import argparse
import logging
from datetime import datetime
from zoneinfo import ZoneInfo
import boto3
from botocore.exceptions import ClientError


def clean_text(element):
    """Extract text from a BS4 element, preserving spaces around inline children.

    Using get_text(strip=True) strips whitespace from each text node individually,
    which drops the space before inline wrappers like <span class="nowrap"> that
    The Athletic uses for orphan-control. This joins text nodes with a space then
    collapses any whitespace runs.
    """
    if element is None:
        return None
    text = element.get_text(separator=' ')
    return re.sub(r'\s+', ' ', text).strip()

# --- Setup ---
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')

# --- Environment Variables & AWS/S3 ---
is_github_actions = os.getenv('GITHUB_ACTIONS') == 'true'
s3_bucket_name = "stilesdata.com"

if is_github_actions:
    session = boto3.Session(
        region_name="us-west-1"
    )
else:
    profile_name = os.environ.get("AWS_PERSONAL_PROFILE", "haekeo")
    session = boto3.Session(profile_name=profile_name, region_name="us-west-1")

s3_resource = session.resource("s3")

def get_last_tweet_date(tweet_type):
    """Reads the last tweet date for a given type from S3."""
    s3_key = f"dodgers/data/tweets/last_tweet_date_{tweet_type}.txt"
    try:
        obj = s3_resource.Object(s3_bucket_name, s3_key)
        last_date_str = obj.get()['Body'].read().decode('utf-8').strip()
        return last_date_str
    except ClientError as e:
        if e.response['Error']['Code'] == 'NoSuchKey':
            return None
        raise

def set_last_tweet_date(date_str, tweet_type):
    """Writes the last tweet date for a given type to S3."""
    s3_key = f"dodgers/data/tweets/last_tweet_date_{tweet_type}.txt"
    obj = s3_resource.Object(s3_bucket_name, s3_key)
    obj.put(Body=date_str)
    logging.info(f"Successfully updated last tweet date for '{tweet_type}' to: {date_str}")

def post_tweet(tweet_text, tweet_type):
    """Posts a tweet and updates the last tweet date on success."""
    DODGERS_TWITTER_API_KEY = os.environ.get("DODGERS_TWITTER_API_KEY")
    DODGERS_TWITTER_API_SECRET = os.environ.get("DODGERS_TWITTER_API_SECRET")
    DODGERS_TWITTER_TOKEN = os.environ.get("DODGERS_TWITTER_TOKEN")
    DODGERS_TWITTER_TOKEN_SECRET = os.environ.get("DODGERS_TWITTER_TOKEN_SECRET")
    
    if not all([DODGERS_TWITTER_API_KEY, DODGERS_TWITTER_API_SECRET, DODGERS_TWITTER_TOKEN, DODGERS_TWITTER_TOKEN_SECRET]):
        logging.error("Twitter API credentials are not fully set. Cannot post tweet.")
        return

    try:
        client = tweepy.Client(
            consumer_key=DODGERS_TWITTER_API_KEY,
            consumer_secret=DODGERS_TWITTER_API_SECRET,
            access_token=DODGERS_TWITTER_TOKEN,
            access_token_secret=DODGERS_TWITTER_TOKEN_SECRET
        )
        response = client.create_tweet(text=tweet_text)
        logging.info(f"Tweet posted successfully: {response.data['id']}")
        la_tz = ZoneInfo("America/Los_Angeles")
        today_str = datetime.now(la_tz).strftime('%Y-%m-%d')
        set_last_tweet_date(today_str, tweet_type)
    except Exception as e:
        logging.error(f"Failed to post tweet: {e}")

def fetch_latimes_news():
    """
    Fetches the top Dodgers story from the LA Times.
    """
    url = "https://www.latimes.com/sports/dodgers"
    headers = {
        'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.114 Safari/537.36'
    }
    try:
        response = requests.get(url, headers=headers, timeout=25)
        response.raise_for_status()
    except requests.exceptions.RequestException as e:
        print(f"Error fetching the URL: {e}")
        return None

    soup = BeautifulSoup(response.text, 'html.parser')
    
    # Find the first promo content div
    promo_content = soup.find('div', class_='promo-content')
    
    if not promo_content:
        print("Could not find the main story promo content.")
        return None
        
    story_data = {}
    
    # Extract title and URL
    title_tag = promo_content.find(['h1', 'h2'], class_='promo-title')
    if title_tag and title_tag.find('a'):
        story_data['title'] = title_tag.find('a').get_text(strip=True)
        story_data['url'] = title_tag.find('a')['href']
    else:
        story_data['title'] = None
        story_data['url'] = None

    # Extract description
    description_tag = promo_content.find('p', class_='promo-description')
    if description_tag:
        story_data['description'] = description_tag.get_text(strip=True)
    else:
        story_data['description'] = None
        
    # Extract time
    time_tag = promo_content.find('time', class_='promo-timestamp')
    if time_tag:
        story_data['time'] = time_tag.get('datetime')
    else:
        story_data['time'] = None

    story_data['source'] = 'LA Times'
    return story_data

def fetch_dodgers_nation_news():
    """
    Fetches the top story from Dodgers Nation.
    """
    url = "https://dodgersnation.com/news/team/"
    headers = {
        'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.114 Safari/537.36'
    }
    try:
        response = requests.get(url, headers=headers, timeout=25)
        response.raise_for_status()
    except requests.exceptions.RequestException as e:
        print(f"Error fetching the URL: {e}")
        return None

    soup = BeautifulSoup(response.text, 'html.parser')

    # Site uses an Elementor-based grid: <article class="elementor-post ...">
    post_item = soup.find('article', class_='elementor-post')

    if not post_item:
        print("Could not find the main story on Dodgers Nation.")
        return None

    story_data = {
        'title': None,
        'url': None,
        'description': None,
        'time': None,
        'source': 'Dodgers Nation',
    }

    # Title and URL live inside h3.elementor-post__title > a
    title_tag = post_item.find(['h2', 'h3'], class_='elementor-post__title')
    if title_tag and title_tag.find('a'):
        link = title_tag.find('a')
        story_data['title'] = clean_text(link)
        story_data['url'] = link.get('href')
    return story_data

def fetch_mlb_news():
    """
    Fetches the top story from MLB.com.
    """
    url = "https://www.mlb.com/dodgers/news"
    headers = {
        'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.114 Safari/537.36'
    }
    try:
        response = requests.get(url, headers=headers, timeout=25)
        response.raise_for_status()
    except requests.exceptions.RequestException as e:
        print(f"Error fetching the URL: {e}")
        return None

    soup = BeautifulSoup(response.text, 'html.parser')

    # Find the first article item
    article_item = soup.find('li', class_='article-navigation__item')

    if not article_item:
        print("Could not find the main story on MLB.com.")
        return None

    story_data = {}

    # Extract title and URL
    headline_tag = article_item.find('span', class_='article-navigation__item__meta-headline')
    link_tag = article_item.find('a')

    if headline_tag:
        story_data['title'] = headline_tag.get_text(strip=True)
    else:
        story_data['title'] = None

    if link_tag and link_tag.has_attr('href'):
        story_data['url'] = f"https://www.mlb.com{link_tag['href']}"
    else:
        story_data['url'] = None

    # Description and time are not available in the list view
    story_data['description'] = None
    story_data['time'] = None

    story_data['source'] = 'MLB.com'
    return story_data

def fetch_athletic_katie_woo_news():
    """
    Fetches the top story from Katie Woo's Athletic author page.
    """
    url = "https://www.nytimes.com/athletic/author/katie-woo/"
    headers = {
        'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.114 Safari/537.36'
    }
    try:
        response = requests.get(url, headers=headers, timeout=25)
        response.raise_for_status()
    except requests.exceptions.RequestException as e:
        print(f"Error fetching the URL: {e}")
        return None

    soup = BeautifulSoup(response.text, 'html.parser')

    # Find the first article (top story in the featured section)
    featured_section = soup.find('div', class_='Content_ImageTopContainer__Q_T1Y')
    
    if not featured_section:
        print("Could not find featured story on Katie Woo's page.")
        return None

    story_data = {}

    # Extract title (use clean_text to preserve spaces around <span class="nowrap">)
    story_data['title'] = clean_text(featured_section.find('h4'))

    # Extract description
    story_data['description'] = clean_text(featured_section.find('p', class_='excerpt'))

    # Extract URL - the featured section is wrapped in an <a> tag
    parent_link = featured_section.find_parent('a', href=True)
    if parent_link:
        story_data['url'] = parent_link['href']
        if not story_data['url'].startswith('http'):
            story_data['url'] = f"https://www.nytimes.com{story_data['url']}"
    else:
        story_data['url'] = None

    story_data['time'] = None
    story_data['source'] = 'The Athletic'
    return story_data

def format_news_tweet(articles):
    """Formats a list of articles into a tweet."""
    tweet_lines = []
    for article in articles:
        if article and article.get('title') and article.get('url'):
            tweet_lines.append(f"- {article['source']}: {article['title']} {article['url']}")
    return "\n\n".join(tweet_lines)

def save_news_to_json(articles, output_path='_data/latest_news.json'):
    """Saves the latest news articles to a JSON file for Jekyll to read."""
    la_tz = ZoneInfo("America/Los_Angeles")
    fetched_at = datetime.now(la_tz).strftime('%Y-%m-%d %H:%M:%S %Z')
    
    # Take only the first 3 articles
    latest_articles = articles[:3] if len(articles) > 3 else articles
    
    # Add fetched timestamp
    news_data = {
        'fetched_at': fetched_at,
        'articles': latest_articles
    }
    
    # Ensure directory exists
    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    
    # Write to file
    with open(output_path, 'w') as f:
        json.dump(news_data, f, indent=2)
    
    logging.info(f"Saved {len(latest_articles)} articles to {output_path}")
    return output_path

def should_post_news():
    """Determines if news should be posted based on time and whether it's been posted today."""
    la_tz = ZoneInfo("America/Los_Angeles")
    current_hour = datetime.now(la_tz).hour
    today_str = datetime.now(la_tz).strftime('%Y-%m-%d')
    
    # Check if already posted today
    last_tweet_date = get_last_tweet_date("news")
    if last_tweet_date == today_str:
        logging.info("News has already been posted today. Skipping.")
        return False
    
    # Post news during reasonable hours (8 AM to 6 PM PT)
    if 8 <= current_hour <= 18:
        logging.info(f"Good time to post news (hour: {current_hour})")
        return True
    else:
        logging.info(f"Outside prime news hours (hour: {current_hour}). Skipping news post.")
        return False

if __name__ == '__main__':
    parser = argparse.ArgumentParser(description="Fetch Dodgers news and optionally post to Twitter.")
    parser.add_argument("--post-tweet", action="store_true", help="Post the news roundup to Twitter.")
    parser.add_argument("--force", action="store_true", help="Force posting regardless of time (still respects daily limit).")
    parser.add_argument("--no-save", action="store_true", help="Skip writing _data/latest_news.json (default: always save).")
    args = parser.parse_args()

    tweet_type = "news"
    la_tz = ZoneInfo("America/Los_Angeles")
    today_str = datetime.now(la_tz).strftime('%Y-%m-%d')

    # Always fetch articles so the site has fresh data, regardless of tweet timing
    articles = []
    
    latimes_news = fetch_latimes_news()
    if latimes_news:
        articles.append(latimes_news)

    dodgers_nation_news = fetch_dodgers_nation_news()
    if dodgers_nation_news:
        articles.append(dodgers_nation_news)
    
    mlb_news = fetch_mlb_news()
    if mlb_news:
        articles.append(mlb_news)
    
    katie_woo_news = fetch_athletic_katie_woo_news()
    if katie_woo_news:
        articles.append(katie_woo_news)

    articles = [a for a in articles if a.get("title") and a.get("url")]
    if not articles:
        raise SystemExit("No usable articles found")

    # Save JSON by default so the homepage ticker stays fresh on every run
    if not args.no_save:
        path = save_news_to_json(articles)
        if is_github_actions and not args.post_tweet:
            s3_resource.Bucket(s3_bucket_name).upload_file(
                path, "dodgers/data/news/latest_news.json",
                ExtraArgs={"ContentType": "application/json"},
            )

    # Tweet posting is rate-limited separately (once/day during prime hours)
    if args.post_tweet:
        if args.force or should_post_news():
            tweet_text = format_news_tweet(articles)
            print("--- Generated Tweet ---")
            print(tweet_text)
            post_tweet(tweet_text, tweet_type)
        else:
            logging.info("Skipping tweet (already posted today or outside prime hours). JSON still saved.")
    else:
        tweet_text = format_news_tweet(articles)
        print("--- Generated Tweet ---")
        print(tweet_text)
        logging.info("Dry run: --post-tweet flag not provided. Not posting to Twitter.") 