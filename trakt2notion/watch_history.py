import pendulum
from notionhub.log import log

from trakt2notion.notion_helper import NotionHelper


class WatchHistoryNotion(NotionHelper):
    """Write media, episodes and individual plays to the current template."""

    def __init__(self):
        super().__init__(legacy_template=False)
        self.media_id = self.get_optional_env_value("MEDIA_DATA_SOURCE_ID")
        self.episode_id = self.get_optional_env_value("EPISODE_DATA_SOURCE_ID")
        self.history_id = self.get_optional_env_value("WATCH_HISTORY_DATA_SOURCE_ID")
        self.day_data_source_id = self.get_optional_env_value("DAY_DATA_SOURCE_ID")
        self.week_data_source_id = self.get_optional_env_value("WEEK_DATA_SOURCE_ID")
        self.month_data_source_id = self.get_optional_env_value("MONTH_DATA_SOURCE_ID")
        self.year_data_source_id = self.get_optional_env_value("YEAR_DATA_SOURCE_ID")
        self.all_data_source_id = self.get_optional_env_value("ALL_DATA_SOURCE_ID")
        self._check_schema("影视", self.media_id, {"标题": "title", "Trakt ID": "number", "类型": "select"})
        self._check_schema("单集", self.episode_id, {"标题": "title", "影视": "relation", "季": "number", "集": "number"})
        self._check_schema("观看记录", self.history_id, {
            "标题": "title", "ID": "number", "观看时间": "date", "影视": "relation", "单集": "relation"
        })

    def _check_schema(self, name, source_id, required):
        if not source_id:
            raise RuntimeError(f"Trakt 模板缺少「{name}」数据源。")
        source = self.retrieve_data_source(source_id)
        types = {key: prop.get("type") for key, prop in source["properties"].items()}
        invalid = [key for key, kind in required.items() if types.get(key) != kind]
        if invalid:
            raise RuntimeError(f"Trakt 模板「{name}」字段缺失或类型不符：{'、'.join(invalid)}")
        self._property_types[source_id] = types

    def _find(self, source_id, filter_obj):
        result = self.query(data_source_id=source_id, filter=filter_obj, page_size=1)
        return next(iter(result["results"]), None)

    def _save(self, source_id, row, raw, image_url=None):
        properties = self._build_properties(source_id, None, raw)
        image = self._prepare_image_url(image_url)
        if row:
            self.update_page(row["id"], properties, icon=image, cover=image)
            return row["id"]
        return self.create_page(self._parent(source_id, None), properties, icon=image, cover=image)["id"]

    @staticmethod
    def _has_image(row):
        """Return whether a Notion page already has an external icon or cover."""
        if not isinstance(row, dict):
            return False
        for key in ("icon", "cover"):
            value = row.get(key)
            if isinstance(value, dict) and value.get("type") == "external":
                external = value.get("external") or {}
                if external.get("url"):
                    return True
            elif isinstance(value, str) and value:
                return True
        return False

    def find_play(self, play_id):
        return self._find(self.history_id, {"property": "ID", "number": {"equals": play_id}})

    def save_media(self, kind, media, url, get_details, full):
        ids = media["ids"]
        trakt_id = ids["trakt"]
        row = self._find(self.media_id, {"and": [
            {"property": "Trakt ID", "number": {"equals": trakt_id}},
            {"property": "类型", "select": {"equals": kind}},
        ]})
        title = media.get("title") or f"Trakt {trakt_id}"
        if row and not full and self._has_image(row):
            return row["id"], title
        details = get_details(ids.get("tmdb")) or {}
        if row and not full and not details.get("poster_url"):
            return row["id"], title
        title = details.get("title") or title
        raw = {
            "标题": title,
            "Trakt ID": trakt_id,
            "类型": kind,
            "Trakt URL": url,
            "TMDB ID": ids.get("tmdb"),
            "TMDB": details.get("tmdb_url"),
            "IMDB": f"https://www.imdb.com/title/{ids['imdb']}/" if ids.get("imdb") else None,
            "原名": details.get("original_title"),
            "上映日期": details.get("release_date") or details.get("first_air_date"),
            "简介": details.get("overview"),
            "片长": details.get("runtime"),
            "剧集状态": details.get("status") if kind == "剧集" else None,
            "状态": ("看过" if kind == "电影" else "在看") if not row else None,
        }
        page_id = self._save(self.media_id, row, raw, details.get("poster_url"))
        return page_id, title

    def save_episode(self, episode, media_id, title, url, get_details, full):
        season, number = episode["season"], episode["number"]
        row = self._find(self.episode_id, {"and": [
            {"property": "影视", "relation": {"contains": media_id}},
            {"property": "季", "number": {"equals": season}},
            {"property": "集", "number": {"equals": number}},
        ]})
        label = f"{title} S{season:02d}E{number:02d}"
        if row and not full and self._has_image(row):
            return row["id"], label
        details = get_details(season, number) or {}
        if row and not full and not details.get("still_url"):
            return row["id"], label
        raw = {
            "标题": details.get("title") or episode.get("title") or label,
            "季": season,
            "集": number,
            "影视": media_id,
            "Trakt": url,
            "TMDB": details.get("tmdb_url"),
            "简介": details.get("overview"),
            "片长": details.get("runtime"),
        }
        page_id = self._save(self.episode_id, row, raw, details.get("still_url"))
        return page_id, label

    def save_play(self, play_id, watched_at, label, media_id, episode_id):
        properties = self._build_properties(self.history_id, None, {
            "标题": label,
            "ID": play_id,
            "观看时间": watched_at,
            "影视": media_id,
            "单集": episode_id,
        })
        self.get_date_relation(properties, pendulum.parse(watched_at).in_timezone("Asia/Shanghai"))
        return self.create_page(self._parent(self.history_id, None), properties)["id"]


def sync_watch_history(sync, progress=None):
    policy = sync.sync_policy
    notion = sync.notion_helper
    full = sync.is_full_sync()
    limit = policy.remaining("history") * 2 if policy.is_trial else None
    plays = [(item, "movie") for item in sync.fetch_history("movies", max_items=limit)]
    plays.extend((item, "show") for item in sync.fetch_history("episodes", max_items=limit))
    plays.sort(key=lambda play: play[0].get("watched_at") or "", reverse=True)
    stats = {"total": len(plays), "created": 0, "existing": 0}
    media_pages = {}
    episode_pages = {}
    show_details_cache = {}

    def ensure_media(media_type, media, ids):
        media_key = (media_type, ids["trakt"])
        if media_key in media_pages:
            return media_key, media_pages[media_key]
        if media_type == "movie":
            kind, url_kind, details = "电影", "movies", sync.tmdb_helper.get_movie_details
        else:
            kind, url_kind = "剧集", "shows"
            show_details = sync.tmdb_helper.get_show_details(ids.get("tmdb"), ids.get("imdb")) or {}
            show_details_cache[media_key] = show_details
            details = lambda _tmdb_id, show_details=show_details: show_details
        media_pages[media_key] = notion.save_media(
            kind,
            media,
            sync._trakt_url(url_kind, ids.get("slug")),
            details,
            full,
        )
        return media_key, media_pages[media_key]

    def ensure_episode(media_key, media_id, label, ids, episode):
        episode_key = (media_id, episode["season"], episode["number"])
        if episode_key not in episode_pages:
            url = sync._episode_url(ids.get("slug"), episode["season"], episode["number"])
            show_details = show_details_cache.get(media_key) or {}
            show_tmdb_id = show_details.get("tmdb_id") or ids.get("tmdb")
            episode_pages[episode_key] = notion.save_episode(
                episode,
                media_id,
                label,
                url,
                lambda season, number: sync.tmdb_helper.get_episode_details(
                    show_tmdb_id,
                    season,
                    number,
                    show_imdb_id=ids.get("imdb"),
                ),
                full,
            )
        return episode_pages[episode_key]

    seen_play_ids = set()
    for play, media_type in plays:
        if policy.is_trial and policy.remaining("history") <= 0:
            break
        play_id, watched_at = play.get("id"), play.get("watched_at")
        media = play.get(media_type) or {}
        ids = media.get("ids") or {}
        episode = play.get("episode") or {}
        if not isinstance(play_id, int) or play_id <= 0 or not watched_at or not ids.get("trakt"):
            raise RuntimeError("Trakt 返回的观看记录缺少 ID、观看时间或影视 ID。")
        if media_type == "show" and not all(isinstance(episode.get(key), int) for key in ("season", "number")):
            raise RuntimeError("Trakt 返回的观看记录缺少季或集编号。")
        if play_id in seen_play_ids:
            continue
        seen_play_ids.add(play_id)
        existing_play = notion.find_play(play_id)
        if existing_play:
            stats["existing"] += 1
            if not full:
                if media_type == "show":
                    media_key, (media_id, label) = ensure_media(media_type, media, ids)
                    ensure_episode(media_key, media_id, label, ids, episode)
                continue
        item_id = f"history:{play_id}"
        if not existing_play and not policy.can_create("history", item_id):
            continue
        media_key, (media_id, label) = ensure_media(media_type, media, ids)
        episode_id = None
        if media_type == "show":
            episode_id, label = ensure_episode(media_key, media_id, label, ids, episode)
        if existing_play:
            continue
        page_id = notion.save_play(play_id, watched_at, label, media_id, episode_id)
        policy.record_success("history", item_id, occurred_at=watched_at, heatmap_type="trakt", created=True)
        stats["created"] += 1
        if progress:
            progress.add(label, page_id=page_id, status="已新增观看记录")
    log("Trakt 观看记录同步完成：读取 {total} 条，新增 {created} 条，已存在 {existing} 条。".format(**stats))
    return stats
