import os
import re
import time
from functools import lru_cache
from html import unescape
from urllib.parse import urlsplit

import requests
from notionhub.log import log


class TMDBHelper:
    """Small TMDb client used only as metadata enrichment for Trakt items."""

    def __init__(self, api_key=None, access_token=None):
        self.api_key = api_key or os.getenv("TMDB_API_KEY")
        self.access_token = access_token or os.getenv("TMDB_ACCESS_TOKEN")
        self.base_url = os.getenv("TMDB_API", "https://api.themoviedb.org/3").rstrip("/")
        self.web_base_url = os.getenv("TMDB_WEB", "https://www.themoviedb.org").rstrip("/")
        self.language = os.getenv("TMDB_LANG", "zh-CN")
        self.image_base = os.getenv("TMDB_IMAGE_BASE", "https://image.tmdb.org/t/p/original").rstrip("/")

    def _enabled(self):
        return bool(self.api_key or self.access_token)

    def _image_url(self, path):
        if not path:
            return None
        return f"{self.image_base}/{str(path).lstrip('/')}"

    def _get_headers(self):
        headers = {"Accept": "application/json"}
        if self.access_token:
            headers["Authorization"] = f"Bearer {self.access_token}"
        return headers

    def _get_params(self):
        params = {"language": self.language}
        if self.api_key and not self.access_token:
            params["api_key"] = self.api_key
        return params

    def _get_json(self, path, params=None, timeout=20):
        if not self._enabled():
            return None
        merged_params = self._get_params()
        if params:
            merged_params.update(params)
        try:
            response = requests.get(
                f"{self.base_url}{path}",
                params=merged_params,
                headers=self._get_headers(),
                timeout=timeout,
            )
            if response.status_code == 404:
                return None
            if not response.ok:
                log(f"TMDb 请求失败: path={path} status={response.status_code}")
                return None
            return response.json() or {}
        except Exception as exc:
            log(f"TMDb 请求异常: path={path} error={exc}")
            return None

    def _get_html(self, path, params=None, timeout=20):
        query = {"language": self.language}
        if params:
            query.update(params)
        for attempt in range(4):
            try:
                response = requests.get(
                    f"{self.web_base_url}{path}",
                    params=query,
                    headers={
                        "Accept": "text/html,application/xhtml+xml",
                        "User-Agent": "NotionHub Trakt sync",
                    },
                    timeout=timeout,
                )
                if response.status_code == 429 and attempt < 3:
                    retry_after = (response.headers or {}).get("Retry-After")
                    try:
                        delay = max(1, min(30, int(retry_after))) if retry_after else 5 * (attempt + 1)
                    except (TypeError, ValueError):
                        delay = 5 * (attempt + 1)
                    time.sleep(delay)
                    continue
                if not response.ok:
                    log(f"TMDb 页面请求失败: path={path} status={response.status_code}")
                    return None
                return response.text or ""
            except Exception as exc:
                log(f"TMDb 页面请求异常: path={path} error={exc}")
                return None
        return None

    @staticmethod
    def _web_meta(document):
        values = {}
        for tag in re.findall(r"<meta\b[^>]*>", document or "", re.IGNORECASE):
            property_match = re.search(r"\bproperty=[\"']([^\"']+)[\"']", tag, re.IGNORECASE)
            content_match = re.search(r"\bcontent=[\"']([^\"']*)[\"']", tag, re.IGNORECASE)
            if property_match and content_match:
                values[property_match.group(1).lower()] = unescape(content_match.group(1)).strip()
        return values

    def _web_image_url(self, url):
        if not url:
            return None
        path = urlsplit(url).path
        match = re.search(r"/t/p/[^/]+/(.+)$", path)
        return self._image_url(match.group(1)) if match else url

    @staticmethod
    def _strip_html(value):
        return unescape(re.sub(r"<[^>]+>", "", value or "")).replace("\xa0", " ").strip()

    @staticmethod
    def _runtime_minutes(value):
        text = str(value or "")
        hours = re.search(r"(\d+)\s*h", text, re.IGNORECASE)
        minutes = re.search(r"(\d+)\s*m", text, re.IGNORECASE)
        if not hours and not minutes:
            return None
        return (int(hours.group(1)) * 60 if hours else 0) + (int(minutes.group(1)) if minutes else 0)

    def _get_show_details_from_web(self, tmdb_id):
        document = self._get_html(f"/tv/{int(tmdb_id)}")
        if not document:
            return None
        meta = self._web_meta(document)
        return {
            "title": meta.get("og:title"),
            "original_title": None,
            "overview": meta.get("og:description"),
            "poster_url": self._web_image_url(meta.get("og:image")),
            "genres": [],
            "status": None,
            "first_air_date": None,
            "tmdb_id": int(tmdb_id),
            "tmdb_url": f"https://www.themoviedb.org/tv/{int(tmdb_id)}",
        }

    def _get_movie_details_from_web(self, tmdb_id):
        document = self._get_html(f"/movie/{int(tmdb_id)}")
        if not document:
            return None
        meta = self._web_meta(document)
        return {
            "title": meta.get("og:title"),
            "original_title": None,
            "overview": meta.get("og:description"),
            "poster_url": self._web_image_url(meta.get("og:image")),
            "genres": [],
            "runtime": None,
            "release_date": None,
            "released": None,
            "tmdb_url": f"https://www.themoviedb.org/movie/{int(tmdb_id)}",
        }

    def _get_episode_details_from_web(self, show_tmdb_id, season_number, episode_number):
        path = f"/tv/{int(show_tmdb_id)}/season/{int(season_number)}/episode/{int(episode_number)}"
        document = self._get_html(path)
        if not document:
            return None
        meta = self._web_meta(document)
        marker = f"/season/{int(season_number)}/episode/{int(episode_number)}"
        marker_index = document.find(marker)
        card_start = document.rfind('<div class="card"', 0, marker_index) if marker_index >= 0 else -1
        next_card = document.find('<div class="card"', marker_index + len(marker)) if marker_index >= 0 else -1
        card = document[card_start:next_card if next_card >= 0 else None] if card_start >= 0 else document
        title_match = re.search(
            r'<div class="episode_title".*?<h3[^>]*>.*?<a[^>]*>(.*?)</a>',
            card,
            re.IGNORECASE | re.DOTALL,
        )
        overview_match = re.search(
            r'<div class="overview".*?<p>(.*?)</p>',
            card,
            re.IGNORECASE | re.DOTALL,
        )
        image_match = re.search(r'<img[^>]+src="([^"]+)"', card, re.IGNORECASE)
        runtime_match = re.search(r'<span class="runtime">\s*([^<]+)', card, re.IGNORECASE)
        return {
            "title": meta.get("og:title") or self._strip_html(title_match.group(1) if title_match else None),
            "overview": meta.get("og:description") or self._strip_html(overview_match.group(1) if overview_match else None),
            "still_url": self._web_image_url(meta.get("og:image") or (image_match.group(1) if image_match else None)),
            "runtime": self._runtime_minutes(runtime_match.group(1) if runtime_match else None),
            "air_date": None,
            "tmdb_url": meta.get("og:url") or f"https://www.themoviedb.org{path}",
        }

    @lru_cache(maxsize=512)
    def get_movie_details(self, tmdb_id):
        if not tmdb_id:
            return None
        data = self._get_json(f"/movie/{int(tmdb_id)}")
        if not data:
            return self._get_movie_details_from_web(tmdb_id)
        return {
            "title": data.get("title") or data.get("original_title"),
            "original_title": data.get("original_title"),
            "overview": data.get("overview"),
            "poster_url": self._image_url(data.get("poster_path")),
            "genres": [g.get("name") for g in data.get("genres", []) if g.get("name")],
            "runtime": data.get("runtime"),
            "release_date": data.get("release_date"),
            # Backward-compatible key used by the existing sync code.
            "released": data.get("release_date"),
            "tmdb_url": f"https://www.themoviedb.org/movie/{data.get('id') or tmdb_id}",
        }

    @lru_cache(maxsize=512)
    def get_show_details(self, tmdb_id=None, imdb_id=None):
        """Fetch a show by TMDb ID, or resolve it from its IMDb ID.

        Trakt does not guarantee a TMDb ID for every show in history.  The
        legacy client used the TMDb ``/find`` endpoint as a fallback, which
        also gives episode enrichment a stable show ID to use.
        """
        data = None
        requested_tmdb_id = tmdb_id
        if tmdb_id:
            try:
                data = self._get_json(f"/tv/{int(tmdb_id)}")
            except (TypeError, ValueError):
                data = None
        if not data and imdb_id:
            data = self._get_json(
                f"/find/{str(imdb_id).strip()}",
                {"external_source": "imdb_id"},
            )
            results = (data or {}).get("tv_results") or []
            data = results[0] if results else None
        if not data:
            if tmdb_id:
                return self._get_show_details_from_web(tmdb_id)
            return None
        resolved_tmdb_id = data.get("id") or requested_tmdb_id
        if not resolved_tmdb_id:
            return None
        return {
            "title": data.get("name") or data.get("original_name"),
            "original_title": data.get("original_name"),
            "overview": data.get("overview"),
            "poster_url": self._image_url(data.get("poster_path")),
            "genres": [g.get("name") for g in data.get("genres", []) if g.get("name")],
            "status": data.get("status"),
            "first_air_date": data.get("first_air_date"),
            "tmdb_id": resolved_tmdb_id,
            "tmdb_url": f"https://www.themoviedb.org/tv/{resolved_tmdb_id}",
        }

    @lru_cache(maxsize=1024)
    def get_episode_details(self, show_tmdb_id, season_number, episode_number, show_imdb_id=None):
        """Fetch episode metadata, resolving the parent show by IMDb when needed."""
        resolved_show_tmdb_id = show_tmdb_id
        if not resolved_show_tmdb_id and show_imdb_id:
            show = self.get_show_details(imdb_id=show_imdb_id) or {}
            resolved_show_tmdb_id = show.get("tmdb_id")
        if not resolved_show_tmdb_id or season_number is None or episode_number is None:
            return None
        try:
            resolved_show_tmdb_id = int(resolved_show_tmdb_id)
            season_number = int(season_number)
            episode_number = int(episode_number)
        except (TypeError, ValueError):
            return None
        data = self._get_json(f"/tv/{resolved_show_tmdb_id}/season/{season_number}/episode/{episode_number}")
        if not data:
            return self._get_episode_details_from_web(resolved_show_tmdb_id, season_number, episode_number)
        runtime = data.get("runtime")
        if runtime is None and os.getenv("TMDB_DEFAULT_EPISODE_RUNTIME"):
            try:
                runtime = int(os.getenv("TMDB_DEFAULT_EPISODE_RUNTIME"))
            except Exception:
                runtime = None
        return {
            "title": data.get("name") or os.getenv("TMDB_DEFAULT_EPISODE_TITLE"),
            "overview": data.get("overview") or os.getenv("TMDB_DEFAULT_EPISODE_OVERVIEW"),
            "still_url": self._image_url(data.get("still_path")) or os.getenv("TMDB_DEFAULT_EPISODE_STILL_URL"),
            "runtime": runtime,
            "air_date": data.get("air_date"),
            "tmdb_url": (
                f"https://www.themoviedb.org/tv/{resolved_show_tmdb_id}/season/{season_number}/episode/{episode_number}"
            ),
        }
