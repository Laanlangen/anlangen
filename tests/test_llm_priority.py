"""锁死卖点：关键词必须由大模型生成，分类树只能是坐标。

这套用例存在的原因很具体：`llm.py` 曾经把 `_parse_keywords` / `_post` 弄丢了，
裸 `except Exception` 把 NameError 吞成「模型超时」，于是「接了模型却永远不出词」
——界面照常降级，看起来一切正常。现在用测试把顺序和分工钉死：

  模型有 key 且调通        → source=llm，词典哪怕命中也不许抢先
  模型失败 / 无 key        → 如实降级成 dict / split，绝不许冒充 llm
  分类树                   → 只进 prompt 当赛道坐标，不直接当关键词返回
"""

import os
import sys
import unittest
import urllib.error
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from anlangen import llm                          # noqa: E402
from anlangen.pro import KeywordBorrow            # noqa: E402

KEY = "sk-test-not-a-real-key"


def _reply(words):
    """伪造 OpenAI 兼容响应体。"""
    import json
    return {"choices": [{"message": {"content": json.dumps(words, ensure_ascii=False)}}]}


class LlmPriorityTest(unittest.TestCase):

    def setUp(self):
        llm._cache.clear()
        self._env = mock.patch.dict(os.environ, {
            "ANLANGEN_LLM_KEY": KEY,
            "ANLANGEN_LLM_PROVIDER": "deepseek",
        }, clear=False)
        self._env.start()
        os.environ.pop("ANLANGEN_LLM_BASE", None)
        os.environ.pop("ANLANGEN_LLM_MODEL", None)

    def tearDown(self):
        self._env.stop()
        llm._cache.clear()

    # ---- 1. 模型是出词的唯一来源 -------------------------------------------
    def test_model_generates_keywords(self):
        with mock.patch.object(llm, "_post", return_value=_reply(
                ["考研数学", "复试线", "调剂", "招生简章"])) as post:
            got = llm.expand_keywords("考研", "实习")
        self.assertEqual(got, ["考研数学", "复试线", "调剂", "招生简章"])
        self.assertEqual(post.call_count, 1, "有 key 时必须真的打一次模型")

    def test_model_wins_over_dictionary(self):
        """「考研」这种词典里根本没有的词，只能靠模型——词典不许抢先。"""
        llm_callable = llm.make_callable("实习")
        with mock.patch.object(llm, "_post", return_value=_reply(["考研国家线", "推免"])):
            kb = KeywordBorrow(llm_callable)
            got = kb.expand("考研")
        self.assertEqual(kb.source, "llm")
        self.assertIn("考研国家线", got)

    # ---- 2. 分类树只做坐标，不做答案 ---------------------------------------
    def test_branch_goes_into_prompt_not_into_answer(self):
        branch = {"path": ["D 外贸出海", "市场准入", "医疗器械注册"],
                  "terms": ["ANVISA", "注册证", "510k"]}
        with mock.patch.object(llm, "_post", return_value=_reply(["巴西ANVISA注册"])) as post:
            llm.expand_keywords("帮我看巴西那边能不能卖", "医疗器械注册", branch=branch)
        payload = post.call_args[0][1]
        user_msg = payload["messages"][1]["content"]
        self.assertIn("D 外贸出海 › 市场准入 › 医疗器械注册", user_msg, "赛道坐标要带上")
        self.assertIn("ANVISA", user_msg, "该枝词条给模型做行业先验")
        self.assertIn("不要把旧词表原样复述", user_msg, "必须要求模型自己生成，别照抄")

    def test_tree_terms_are_never_returned_directly(self):
        """模型只回一个词时，不能拿树的词条补足——那就是把卖点换成查表。"""
        branch = {"path": ["A 求职", "实习"], "terms": ["网申", "校招", "见习"]}
        with mock.patch.object(llm, "_post", return_value=_reply(["暑期实习"])):
            got = llm.expand_keywords("想找实习", "实习", branch=branch)
        self.assertEqual(got, ["暑期实习"])

    def test_same_intent_different_branch_not_cached_together(self):
        a = {"path": ["A 求职", "实习"], "terms": []}
        b = {"path": ["B 政策", "补贴"], "terms": []}
        with mock.patch.object(llm, "_post", return_value=_reply(["截止时间"])) as post:
            llm.expand_keywords("截止时间", "", branch=a)
            llm.expand_keywords("截止时间", "", branch=b)
        self.assertEqual(post.call_count, 2, "换赛道必须重新问模型，不能吃旧缓存")

    # ---- 3. 断电时如实降级，绝不冒充模型 -----------------------------------
    def test_network_failure_falls_back_and_says_so(self):
        with mock.patch.object(llm, "_post",
                              side_effect=urllib.error.URLError("no network")):
            self.assertIsNone(llm.expand_keywords("考研", "实习"))
            kb = KeywordBorrow(llm.make_callable("实习"))
            got = kb.expand("考研")
        self.assertNotEqual(kb.source, "llm", "模型失败时不许标成 llm")
        self.assertIn(kb.source, ("dict", "split"))
        self.assertTrue(got, "兜底可以少，但不能是空词表")

    def test_no_key_never_calls_network(self):
        # 显式置空 = 模拟本进程禁用 Key（会盖过 Windows 注册表里的用户级设置）
        with mock.patch.dict(os.environ, {"ANLANGEN_LLM_KEY": ""}):
            self.assertFalse(llm.available())
            with mock.patch.object(llm, "_post") as post:
                self.assertIsNone(llm.expand_keywords("考研"))
            post.assert_not_called()

    def test_garbage_reply_degrades_instead_of_crashing(self):
        with mock.patch.object(llm, "_post",
                              return_value={"choices": [{"message": {"content": "抱歉，我无法"}}]}):
            self.assertIsNone(llm.expand_keywords("考研"))

    def test_empty_array_degrades(self):
        with mock.patch.object(llm, "_post", return_value=_reply([])):
            self.assertIsNone(llm.expand_keywords("考研"))

    # ---- 4. 硬错误要留痕，不能假装超时 -------------------------------------
    def test_programming_error_is_logged_not_swallowed(self):
        with mock.patch.object(llm, "_post", side_effect=NameError("_post")), \
             mock.patch.object(llm, "_warn") as warn:
            self.assertIsNone(llm.expand_keywords("考研"))
        self.assertEqual(warn.call_count, 1, "NameError 这类硬错误必须写进 stderr")


class ParseKeywordsTest(unittest.TestCase):

    def test_plain_array(self):
        self.assertEqual(llm._parse_keywords('["考研","复试线"]'), ["考研", "复试线"])

    def test_fenced_json(self):
        raw = '```json\n["校招", "网申截止"]\n```'
        self.assertEqual(llm._parse_keywords(raw), ["校招", "网申截止"])

    def test_explanation_wrapped(self):
        raw = '以下是关键词：[ "调剂", "国家线" ] 希望有帮助'
        self.assertEqual(llm._parse_keywords(raw), ["调剂", "国家线"])

    def test_not_json_still_splits(self):
        got = llm._parse_keywords("考研, 复试线\n调剂")
        self.assertIn("考研", got)
        self.assertIn("调剂", got)


if __name__ == "__main__":
    unittest.main()
