from unittest import TestCase
from unittest.mock import patch

from trakt2notion.tmdb_helper import TMDBHelper


class _Response:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code
        self.ok = 200 <= status_code < 300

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
