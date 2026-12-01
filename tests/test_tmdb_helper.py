from unittest import TestCase
from unittest.mock import patch

from trakt2notion.tmdb_helper import TMDBHelper


class _Response:
    def __init__(self, payload=None, status_code=200, text=None, headers=None):
        self._payload = payload
        self.status_code = status_code
        self.ok = 200 <= status_code < 300
        self.text = text or ""
        self.headers = headers or {}

    def json(self):
        return self._payload


class TMDBHelperTests(TestCase):
    @patch("trakt2notion.tmdb_helper.requests.get")
    def test_episode_resolves_show_from_imdb_when_trakt_has_no_tmdb_id(self, request_get):
        request_get.side_effect = [
            _Response({"tv_results": [{"id": 1399, "name": "权力的游戏", "poster_path": "/poster.jpg"}]}),
            _Response({
                "name": "凛冬将至",
                "overview": "简介",
                "runtime": 62,
                "still_path": "/still.jpg",
                "air_date": "2011-04-17",
            }),
        ]
        helper = TMDBHelper(api_key="test-key")

        details = helper.get_episode_details(None, 1, 1, show_imdb_id="tt0944947")

        self.assertEqual(details["title"], "凛冬将至")
        self.assertEqual(details["still_url"], "https://image.tmdb.org/t/p/original/still.jpg")
        self.assertEqual(details["tmdb_url"], "https://www.themoviedb.org/tv/1399/season/1/episode/1")
        self.assertEqual(request_get.call_args_list[0].args[0], "https://api.themoviedb.org/3/find/tt0944947")
        self.assertEqual(request_get.call_args_list[1].args[0], "https://api.themoviedb.org/3/tv/1399/season/1/episode/1")

    @patch("trakt2notion.tmdb_helper.requests.get")
    def test_show_details_keeps_tmdb_id_for_episode_enrichment(self, request_get):
        request_get.return_value = _Response({"id": 1399, "name": "权力的游戏"})

        details = TMDBHelper(api_key="test-key").get_show_details(1399)

        self.assertEqual(details["tmdb_id"], 1399)
        self.assertEqual(details["tmdb_url"], "https://www.themoviedb.org/tv/1399")

    @patch("trakt2notion.tmdb_helper.requests.get")
    def test_episode_details_fall_back_to_public_tmdb_page_without_api_key(self, request_get):
        request_get.return_value = _Response(text='''
            <meta property="og:title" content="凛冬将至">
            <meta property="og:description" content="简介">
            <meta property="og:image" content="https://media.themoviedb.org/t/p/w780/still.jpg">
            <meta property="og:url" content="https://www.themoviedb.org/tv/1399/season/1/episode/1">
            <div class="card" data-url="/tv/1399/season/1/episode/1?language=zh-CN">
              <img src="https://media.themoviedb.org/t/p/w227/still.jpg">
              <div class="episode_title"><h3><a>凛冬将至</a></h3></div>
              <div class="overview"><p>简介</p></div>
              <span class="runtime">1h 2m</span>
            </div>
        ''')
        helper = TMDBHelper()

        details = helper.get_episode_details(1399, 1, 1)

        self.assertEqual(details["title"], "凛冬将至")
        self.assertEqual(details["overview"], "简介")
        self.assertEqual(details["runtime"], 62)
        self.assertEqual(details["still_url"], "https://image.tmdb.org/t/p/original/still.jpg")
        self.assertEqual(request_get.call_args.args[0], "https://www.themoviedb.org/tv/1399/season/1/episode/1")

    @patch("trakt2notion.tmdb_helper.requests.get")
    def test_show_details_fall_back_to_public_tmdb_page_without_api_key(self, request_get):
        request_get.return_value = _Response(text='''
            <meta property="og:title" content="权力的游戏">
            <meta property="og:image" content="https://media.themoviedb.org/t/p/w500/poster.jpg">
        ''')

        details = TMDBHelper().get_show_details(1399)

        self.assertEqual(details["title"], "权力的游戏")
        self.assertEqual(details["poster_url"], "https://image.tmdb.org/t/p/original/poster.jpg")

    @patch("trakt2notion.tmdb_helper.time.sleep")
    @patch("trakt2notion.tmdb_helper.requests.get")
    def test_public_tmdb_page_retries_rate_limits(self, request_get, sleep):
        request_get.side_effect = [
            _Response(status_code=429, headers={"Retry-After": "2"}),
            _Response(text='<meta property="og:title" content="凛冬将至">'),
        ]

        details = TMDBHelper().get_episode_details(1399, 1, 1)

        self.assertEqual(details["title"], "凛冬将至")
        sleep.assert_called_once_with(2)

    @patch("trakt2notion.tmdb_helper.requests.get")
    def test_movie_details_fall_back_to_public_tmdb_page_without_api_key(self, request_get):
        request_get.return_value = _Response(text='''
            <meta property="og:title" content="电影">
            <meta property="og:description" content="电影简介">
            <meta property="og:image" content="https://media.themoviedb.org/t/p/w500/poster.jpg">
        ''')

        details = TMDBHelper().get_movie_details(123)

        self.assertEqual(details["title"], "电影")
        self.assertEqual(details["overview"], "电影简介")
        self.assertEqual(details["poster_url"], "https://image.tmdb.org/t/p/original/poster.jpg")
