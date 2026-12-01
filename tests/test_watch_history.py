from unittest import TestCase
from unittest.mock import Mock

from trakt2notion.sync import TraktSync
from trakt2notion.watch_history import WatchHistoryNotion, sync_watch_history


class WatchHistoryTests(TestCase):
    def test_rewatches_have_separate_events_and_share_media_and_episode(self):
        sync = TraktSync.__new__(TraktSync)
        sync.sync_mode = "incremental"
        sync.sync_policy = Mock(is_trial=False)
        sync.notion_helper = notion = Mock()
        sync.tmdb_helper = Mock()
        notion.find_play.side_effect = lambda key: key == 4
        notion.save_media.side_effect = [("movie-page", "电影"), ("show-page", "剧集")]
        notion.save_episode.return_value = ("episode-page", "剧集 S01E02")
        movie = {"title": "电影", "ids": {"trakt": 8, "slug": "movie"}}
        show = {"title": "剧集", "ids": {"trakt": 8, "slug": "show"}}
        episode = {"season": 1, "number": 2}
        sync.fetch_history = Mock(side_effect=[
            [{"id": 4, "watched_at": "2026-12-01T10:10:00Z", "movie": movie},
             {"id": 3, "watched_at": "2026-12-01T10:00:00Z", "movie": movie}],
            [{"id": 2, "watched_at": "2026-11-30T10:00:00Z", "show": show, "episode": episode},
             {"id": 1, "watched_at": "2026-11-29T10:00:00Z", "show": show, "episode": episode}],
        ])

        self.assertEqual(sync_watch_history(sync), {"total": 4, "created": 3, "existing": 1})
        self.assertEqual(notion.save_episode.call_count, 1)
        self.assertEqual([call.args[0] for call in notion.save_play.call_args_list], [3, 2, 1])
        self.assertEqual([call.args[3:] for call in notion.save_play.call_args_list], [
            ("movie-page", None), ("show-page", "episode-page"), ("show-page", "episode-page")
        ])
        self.assertEqual([call.args[1] for call in sync.sync_policy.record_success.call_args_list], [
            "history:3", "history:2", "history:1"
        ])

    def test_play_writes_date_and_relations_in_one_create(self):
        notion = WatchHistoryNotion.__new__(WatchHistoryNotion)
        notion.history_id = "history"
        notion._property_types = {"history": {
            "标题": "title", "ID": "number", "观看时间": "date", "影视": "relation", "单集": "relation"
        }}
        notion.get_date_relation = Mock()
        notion.create_page = Mock(return_value={"id": "watch-page"})

        self.assertEqual(
            notion.save_play(7, "2026-11-30T18:12:00Z", "节目", "media-page", "episode-page"), "watch-page"
        )
        parent, properties = notion.create_page.call_args.args
        self.assertEqual(parent["data_source_id"], "history")
        self.assertEqual(properties["ID"], {"number": 7})
        self.assertEqual(properties["影视"], {"relation": [{"id": "media-page"}]})
        self.assertEqual(properties["单集"], {"relation": [{"id": "episode-page"}]})
        self.assertEqual(notion.get_date_relation.call_args.args[1].to_date_string(), "2026-12-01")

    def test_existing_episode_without_image_is_enriched(self):
        notion = WatchHistoryNotion.__new__(WatchHistoryNotion)
        notion.episode_id = "episode"
        notion._property_types = {"episode": {
            "标题": "title", "影视": "relation", "季": "number", "集": "number",
            "简介": "rich_text", "片长": "number", "TMDB": "url", "Trakt": "url",
        }}
        notion.upload_to_notion = False
        notion._image_cache = {}
        notion._find = Mock(return_value={"id": "episode-page", "icon": None, "cover": None})
        notion.update_page = Mock()

        page_id, label = notion.save_episode(
            {"season": 1, "number": 2, "title": "原始标题"},
            "show-page",
            "剧集",
            "https://trakt.tv/shows/show/seasons/1/episodes/2",
            lambda season, number: {
                "title": "TMDB 标题",
                "still_url": "https://image.tmdb.org/t/p/original/still.jpg",
                "overview": "简介",
                "runtime": 42,
                "tmdb_url": "https://www.themoviedb.org/tv/1/season/1/episode/2",
            },
            False,
        )

        self.assertEqual((page_id, label), ("episode-page", "剧集 S01E02"))
        self.assertEqual(notion.update_page.call_args.kwargs["icon"], "https://image.tmdb.org/t/p/original/still.jpg")
        self.assertEqual(notion.update_page.call_args.kwargs["cover"], "https://image.tmdb.org/t/p/original/still.jpg")

    def test_existing_movie_without_image_is_enriched(self):
        notion = WatchHistoryNotion.__new__(WatchHistoryNotion)
        notion.media_id = "media"
        notion._find = Mock(return_value={"id": "movie-page", "icon": None, "cover": None})
        notion._save = Mock(return_value="movie-page")

        page_id, title = notion.save_media(
            "电影",
            {"title": "电影", "ids": {"trakt": 8, "tmdb": 752}},
            "https://trakt.tv/movies/movie",
            lambda tmdb_id: {
                "title": "电影（中文）",
                "poster_url": "https://image.tmdb.org/t/p/original/poster.jpg",
                "overview": "简介",
            },
            False,
        )

        self.assertEqual((page_id, title), ("movie-page", "电影（中文）"))
        self.assertEqual(notion._save.call_args.args[-1], "https://image.tmdb.org/t/p/original/poster.jpg")

    def test_existing_show_play_backfills_episode_before_skipping_history(self):
        sync = TraktSync.__new__(TraktSync)
        sync.sync_mode = "incremental"
        sync.sync_policy = Mock(is_trial=False)
        sync.notion_helper = notion = Mock()
        sync.tmdb_helper = Mock()
        notion.find_play.return_value = {"id": "history-page"}
        notion.save_media.return_value = ("show-page", "剧集")
        notion.save_episode.return_value = ("episode-page", "剧集 S01E02")
        sync.fetch_history = Mock(side_effect=[[], [{
            "id": 1,
            "watched_at": "2026-11-30T10:00:00Z",
            "show": {"title": "剧集", "ids": {"trakt": 8, "slug": "show", "imdb": "tt1234567"}},
            "episode": {"season": 1, "number": 2},
        }]])

        self.assertEqual(sync_watch_history(sync), {"total": 1, "created": 0, "existing": 1})
        self.assertEqual(notion.save_episode.call_count, 1)
        notion.save_play.assert_not_called()
