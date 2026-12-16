"""多国多语种扩词 + 国家官方信源包测试。"""
import json
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from anlangen import llm, source_packs  # noqa: E402


def _reply(content):
    if not isinstance(content, str):
        content = json.dumps(content, ensure_ascii=False)
    return {"choices": [{"message": {"content": content}}]}


class MultilingualExpandTest(unittest.TestCase):
    def setUp(self):
        llm._cache.clear()
        llm._CACHE_MULTI.clear()
        self._env = mock.patch.dict(os.environ, {
            "ANLANGEN_LLM_KEY": "sk-test", "ANLANGEN_LLM_PROVIDER": "deepseek",
        }, clear=False)
        self._env.start()
        os.environ.pop("ANLANGEN_LLM_BASE", None)
        os.environ.pop("ANLANGEN_LLM_MODEL", None)

    def tearDown(self):
        self._env.stop()
        llm._cache.clear()
        llm._CACHE_MULTI.clear()

    def test_returns_kw_lang_country_and_prompt_has_markets(self):
        items = [
            {"kw": "مقاولات إنشائية", "lang": "ar", "country": "sa"},
            {"kw": "construction tenders", "lang": "en", "country": "SA"},
            {"kw": "customs clearance", "lang": "en", "country": "GLOBAL"},
            {"kw": "bad", "lang": "english", "country": "Saudi"},  # 非法，应被丢弃
        ]
        with mock.patch.object(llm, "_post", return_value=_reply(items)) as post:
            got = llm.expand_keywords_i18n("沙特建材采购", "商机", countries=["SA", "AE"])
        self.assertEqual(len(got), 3)
        self.assertEqual(got[0], {"kw": "مقاولات إنشائية", "lang": "ar", "country": "SA"})
        payload = post.call_args[0][1]
        user_msg = payload["messages"][1]["content"]
        self.assertIn("目标市场：SA、AE", user_msg)
        self.assertIn("kw", payload["messages"][0]["content"])
        self.assertIn("country", payload["messages"][0]["content"])
        self.assertEqual(payload.get("thinking"), {"type": "disabled"})

    def test_marks_global_and_fixes_uk(self):
        got = llm._parse_keywords_i18n('[{"kw":"customs broker","lang":"en","country":"UK"}]')
        self.assertEqual(got[0]["country"], "GB")
        got = llm._parse_keywords_i18n('```json\n[{"kw":"Freight forwarder","lang":"en","country":"global"}]\n```')
        self.assertEqual(got[0]["country"], "GLOBAL")

    def test_cache_separated_by_markets(self):
        with mock.patch.object(llm, "_post", return_value=_reply(
                [{"kw": "import duty", "lang": "en", "country": "US"}])) as post:
            llm.expand_keywords_i18n("关税", countries=["US"])
            llm.expand_keywords_i18n("关税", countries=["US"])
            llm.expand_keywords_i18n("关税", countries=["BR"])
        self.assertEqual(post.call_count, 2)

    def test_no_key_never_calls_network(self):
        with mock.patch.dict(os.environ, {"ANLANGEN_LLM_KEY": ""}):
            with mock.patch.object(llm, "_post") as post:
                self.assertIsNone(llm.expand_keywords_i18n("找商机", countries=["US"]))
            post.assert_not_called()

    def test_non_json_reply_returns_none(self):
        with mock.patch.object(llm, "_post", return_value=_reply("抱歉，我无法完成这个任务。")):
            self.assertIsNone(llm.expand_keywords_i18n("找商机"))


class SourcePacksTest(unittest.TestCase):
    def test_packs_listed_and_loadable(self):
        packs = source_packs.list_packs()
        codes = {p["country"] for p in packs}
        for must in ("US", "DE", "AE", "SA", "BR", "JP", "VN", "EU"):
            self.assertIn(must, codes)
        p = source_packs.load("美国")
        self.assertEqual(p["country"], "US")
        self.assertTrue(p["sources"])
        self.assertEqual(source_packs.load("不存在的国家"), None)

    def test_all_pack_files_valid(self):
        d = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                         "data", "sources")
        files = [f for f in os.listdir(d) if f.endswith(".json")]
        self.assertGreaterEqual(len(files), 15)
        for fn in files:
            with open(os.path.join(d, fn), encoding="utf-8") as f:
                p = json.load(f)
            self.assertEqual(p["country"], fn[:-5])
            self.assertTrue(p.get("country_name_zh"))
            self.assertTrue(p.get("languages"))
            self.assertTrue(p["sources"])
            for s in p["sources"]:
                self.assertTrue(s["url"].startswith("https://"), fn)
                self.assertTrue(s.get("name") and s.get("name_zh"), fn)
                self.assertIn(s.get("category"),
                              ("customs", "trade_policy", "gazette", "regulator",
                               "statistics", "procurement"), fn)
                self.assertTrue(s.get("lang"), fn)

    def test_sources_for_merges_and_dedupes(self):
        got = source_packs.sources_for(["US", "德国", "US"])
        self.assertTrue(got)
        urls = [x["url"] for x in got]
        self.assertEqual(len(urls), len(set(urls)))
        self.assertTrue(any(x["country"] == "US" for x in got))
        self.assertTrue(any(x["country"] == "DE" for x in got))
        self.assertTrue(all(x.get("country_name_zh") for x in got))
        self.assertEqual(source_packs.resolve_countries(["美国", "DE", "火星"]), ["US", "DE"])


if __name__ == "__main__":
    unittest.main()
