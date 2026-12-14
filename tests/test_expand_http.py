"""HTTP 层：扩词必须经过模型，降级必须自己说出来。

纯逻辑用例在 test_llm_priority.py；这里守的是**接口契约**——前端拿到的东西
能不能看出「这次是借喻，还是词面兜底」，以及「保存并实测」能不能真的验出接通。
"""

import json
import os
import sys
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

# server.py 会把 sys.argv[1] 当端口；unittest 的模块名参数得先摘掉
sys.argv = [sys.argv[0]]

import server                                    # noqa: E402
from anlangen import llm                         # noqa: E402


def _post_json(port, path, body=None, headers=None):
    data = json.dumps(body or {}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data,
                                 headers={"Content-Type": "application/json",
                                          **(headers or {})}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return json.loads(e.read().decode("utf-8"))


def _reply(words):
    return {"choices": [{"message": {"content": json.dumps(words, ensure_ascii=False)}}]}


class ExpandHttpTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls.port = cls.srv.server_address[1]
        cls.t = threading.Thread(target=cls.srv.serve_forever, daemon=True)
        cls.t.start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def setUp(self):
        llm._cache.clear()
        self._env = mock.patch.dict(os.environ, {"ANLANGEN_LLM_KEY": ""}, clear=False)
        self._env.start()

    def tearDown(self):
        self._env.stop()
        llm._cache.clear()

    # ---- 没有模型时，接口必须承认「这不是借喻」 ---------------------------
    def test_degraded_response_declares_need_llm(self):
        got = _post_json(self.port, "/api/expand",
                         {"intent": "考研怎么选学校", "template": "实习"})
        self.assertNotEqual(got.get("source"), "llm")
        self.assertTrue(got.get("need_llm"), "降级必须显式标注，不能让人以为扩过词")
        self.assertTrue(got.get("hint"))
        self.assertTrue(got.get("keywords"))

    # ---- 有模型时，接口给的是模型生成的词 ---------------------------------
    def test_byok_response_is_llm(self):
        with mock.patch.object(llm, "_post",
                              return_value=_reply(["考研国家线", "复试细则", "调剂系统"])):
            got = _post_json(self.port, "/api/expand",
                             {"intent": "考研怎么选学校", "template": "实习"},
                             {"X-LLM-Key": "sk-test", "X-LLM-Provider": "deepseek"})
        self.assertEqual(got.get("source"), "llm")
        self.assertIn("考研国家线", got.get("keywords") or [])
        self.assertFalse(got.get("need_llm"))

    # ---- 自检要能证明「想得出词」，不是「环境变量非空」 -------------------
    def test_selftest_without_key_is_false_with_hint(self):
        got = _post_json(self.port, "/api/llm/selftest")
        self.assertFalse(got["ok"])
        self.assertIn("Key", got.get("hint") or "")

    def test_selftest_reports_model_and_latency(self):
        with mock.patch.object(llm, "_post", return_value=_reply(["校招", "网申截止"])):
            got = _post_json(self.port, "/api/llm/selftest", {},
                             {"X-LLM-Key": "sk-test", "X-LLM-Provider": "deepseek"})
        self.assertTrue(got["ok"])
        self.assertTrue(got["sample"])
        self.assertGreaterEqual(got["latency_ms"], 0)
        self.assertTrue(got["model"])

    def test_selftest_bad_key_is_false(self):
        with mock.patch.object(llm, "_post",
                              side_effect=urllib.error.HTTPError(
                                  "u", 401, "unauthorized", {}, None)):
            got = _post_json(self.port, "/api/llm/selftest", {},
                             {"X-LLM-Key": "sk-bad", "X-LLM-Provider": "deepseek"})
        self.assertFalse(got["ok"])
        self.assertIn("调用失败", got.get("error") or "")


if __name__ == "__main__":
    unittest.main()
