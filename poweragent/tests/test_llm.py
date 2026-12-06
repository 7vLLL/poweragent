"""模型调用层测试。

全部走本地 HTTP 服务（127.0.0.1 随机端口），不访问外网、不需要真实密钥。
这样既能验证请求的路径/头/体是否正确，也能验证 401、429、5xx、超时这些
真实网络里才会出现、但最难在本地复现的分支。
"""

import http.server
import json
import os
import sys
import threading
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from poweragent import llm  # noqa: E402
from poweragent.llm import (  # noqa: E402
    Budget, LLMConfig, LLMError, chat, extract_json_object, from_env, load_dotenv,
)


class _Handler(http.server.BaseHTTPRequestHandler):
    queue: list[tuple[int, object]] = []
    seen: list[dict] = []

    def do_POST(self):  # noqa: N802 - 需与基类同名
        length = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
        type(self).seen.append({
            "path": self.path,
            "auth": self.headers.get("Authorization", ""),
            "body": body,
        })
        status, payload = type(self).queue.pop(0) if type(self).queue else (200, {})
        raw = json.dumps(payload).encode("utf-8") if not isinstance(payload, str) else payload.encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, *args):  # 静音
        pass


class ServerCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        host, port = cls.server.server_address
        cls.base = f"http://{host}:{port}/v1"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        _Handler.queue = []
        _Handler.seen = []
        # 关掉缓存：这些用例断言的是「请求真的发出去了」，缓存命中会让计数为 0
        self._old_cache = os.environ.get("LLM_NO_CACHE")
        os.environ["LLM_NO_CACHE"] = "1"

    def tearDown(self):
        if self._old_cache is None:
            os.environ.pop("LLM_NO_CACHE", None)
        else:
            os.environ["LLM_NO_CACHE"] = self._old_cache

    def cfg(self, **kw):
        return LLMConfig(base_url=self.base, model="test-model",
                         api_key="sk-secret-123", **kw)

    @staticmethod
    def completion(text, pt=10, ct=5, finish="stop", reasoning=0):
        return {"choices": [{"message": {"content": text}, "finish_reason": finish}],
                "usage": {"prompt_tokens": pt, "completion_tokens": ct,
                          "completion_tokens_details": {"reasoning_tokens": reasoning}}}


class TestChat(ServerCase):
    def test_success_and_request_shape(self):
        _Handler.queue = [(200, self.completion("你好"))]
        r = chat(self.cfg(), [{"role": "user", "content": "hi"}])
        self.assertEqual(r.text, "你好")
        self.assertEqual(r.total_tokens, 15)
        sent = _Handler.seen[0]
        self.assertEqual(sent["path"], "/v1/chat/completions")
        self.assertEqual(sent["auth"], "Bearer sk-secret-123")
        self.assertEqual(sent["body"]["model"], "test-model")
        self.assertEqual(sent["body"]["messages"][0]["content"], "hi")
        self.assertFalse(sent["body"]["stream"])

    def test_401_reports_auth_failure_without_leaking_key(self):
        _Handler.queue = [(401, {"error": {"message": "invalid api key sk-secret-123"}})]
        with self.assertRaises(LLMError) as ctx:
            chat(self.cfg(), [{"role": "user", "content": "hi"}])
        msg = str(ctx.exception)
        self.assertIn("鉴权失败", msg)
        self.assertNotIn("sk-secret-123", msg)
        self.assertIn("***", msg)

    def test_retry_on_500_then_success(self):
        _Handler.queue = [(500, {"error": "boom"}), (200, self.completion("ok"))]
        r = chat(self.cfg(max_retries=1), [{"role": "user", "content": "hi"}])
        self.assertEqual(r.text, "ok")
        self.assertEqual(r.attempts, 2)
        self.assertEqual(len(_Handler.seen), 2)

    def test_no_retry_on_400(self):
        _Handler.queue = [(400, {"error": "bad request"})]
        with self.assertRaises(LLMError):
            chat(self.cfg(max_retries=2), [{"role": "user", "content": "hi"}])
        self.assertEqual(len(_Handler.seen), 1, "4xx 不应重试")

    def test_empty_choices_reported(self):
        _Handler.queue = [(200, {"choices": []})]
        with self.assertRaises(LLMError) as ctx:
            chat(self.cfg(), [{"role": "user", "content": "hi"}])
        self.assertIn("choices", str(ctx.exception))

    def test_non_json_reported(self):
        _Handler.queue = [(200, "not json")]
        with self.assertRaises(LLMError):
            chat(self.cfg(), [{"role": "user", "content": "hi"}])

    def test_empty_content_reported(self):
        _Handler.queue = [(200, {"choices": [{"message": {"content": "   "}}]})]
        with self.assertRaises(LLMError):
            chat(self.cfg(), [{"role": "user", "content": "hi"}])

    def test_missing_model_rejected(self):
        with self.assertRaises(LLMError):
            chat(LLMConfig(base_url=self.base, model=""), [{"role": "user", "content": "hi"}])

    def test_finish_reason_recorded(self):
        _Handler.queue = [(200, self.completion("完整回答"))]
        r = chat(self.cfg(), [{"role": "user", "content": "hi"}])
        self.assertEqual(r.finish_reason, "stop")

    def test_truncated_response_is_visible_to_caller(self):
        """推理模型会把 max_tokens 吃光，finish_reason=length 必须暴露出来。"""
        _Handler.queue = [(200, self.completion("因输入最高", finish="length", reasoning=460))]
        r = chat(self.cfg(), [{"role": "user", "content": "hi"}])
        self.assertEqual(r.finish_reason, "length")
        self.assertEqual(r.reasoning_tokens, 460)

    def test_reasoning_only_reports_budget_exhausted(self):
        payload = {"choices": [{"message": {"content": "", "reasoning_content": "想了很久"},
                                "finish_reason": "length"}],
                   "usage": {"completion_tokens_details": {"reasoning_tokens": 500}}}
        _Handler.queue = [(200, payload)]
        with self.assertRaises(LLMError) as ctx:
            chat(self.cfg(), [{"role": "user", "content": "hi"}])
        self.assertIn("推理", str(ctx.exception))
        self.assertIn("max_tokens", str(ctx.exception))

    def test_empty_messages_rejected(self):
        with self.assertRaises(LLMError):
            chat(self.cfg(), [])


class TestCacheAndBudget(ServerCase):
    """缓存与预算：直接对应「20 元额度」这件事。"""

    def setUp(self):
        super().setUp()
        os.environ.pop("LLM_NO_CACHE", None)      # 这组用例要验证缓存本身
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.cache = os.path.join(self.tmp.name, "cache.json")
        self.ledger = os.path.join(self.tmp.name, "usage.json")

    def tearDown(self):
        self.tmp.cleanup()
        os.environ["LLM_NO_CACHE"] = "1"
        super().tearDown()

    def test_second_identical_call_hits_cache(self):
        _Handler.queue = [(200, self.completion("答案"))]
        a = chat(self.cfg(), [{"role": "user", "content": "hi"}], cache_path=self.cache)
        b = chat(self.cfg(), [{"role": "user", "content": "hi"}], cache_path=self.cache)
        self.assertFalse(a.from_cache)
        self.assertTrue(b.from_cache)
        self.assertEqual(b.text, "答案")
        self.assertEqual(len(_Handler.seen), 1, "缓存命中不应再发请求")

    def test_different_prompt_not_cached(self):
        _Handler.queue = [(200, self.completion("一")), (200, self.completion("二"))]
        chat(self.cfg(), [{"role": "user", "content": "a"}], cache_path=self.cache)
        r = chat(self.cfg(), [{"role": "user", "content": "b"}], cache_path=self.cache)
        self.assertFalse(r.from_cache)
        self.assertEqual(len(_Handler.seen), 2)

    def test_budget_records_cost(self):
        _Handler.queue = [(200, self.completion("ok", pt=1_000_000, ct=0))]
        budget = Budget(limit_cny=20.0, path=self.ledger, price_in=2.0, price_out=8.0)
        chat(self.cfg(), [{"role": "user", "content": "hi"}],
             budget=budget, cache_path=self.cache)
        # 100 万输入 token × ¥2/M = ¥2
        self.assertAlmostEqual(budget.spent_cny, 2.0, places=6)
        self.assertEqual(budget.calls, 1)

    def test_budget_persists_and_blocks_when_exhausted(self):
        b = Budget(limit_cny=1.0, path=self.ledger)
        b.record(1_000_000, 0)          # 花掉 ¥2，超过上限
        reloaded = Budget.load(self.ledger, limit_cny=1.0)
        self.assertAlmostEqual(reloaded.spent_cny, 2.0, places=6)
        with self.assertRaises(LLMError) as ctx:
            reloaded.check()
        self.assertIn("预算已用完", str(ctx.exception))

    def test_cache_hit_does_not_charge(self):
        _Handler.queue = [(200, self.completion("x", pt=500_000, ct=0))]
        budget = Budget(limit_cny=20.0, path=self.ledger)
        chat(self.cfg(), [{"role": "user", "content": "hi"}],
             budget=budget, cache_path=self.cache)
        spent = budget.spent_cny
        chat(self.cfg(), [{"role": "user", "content": "hi"}],
             budget=budget, cache_path=self.cache)
        self.assertAlmostEqual(budget.spent_cny, spent, places=6)

    def test_no_budget_still_works(self):
        _Handler.queue = [(200, self.completion("ok"))]
        r = chat(self.cfg(), [{"role": "user", "content": "hi"}], cache_path=self.cache)
        self.assertEqual(r.text, "ok")


class TestParamFallback(ServerCase):
    """厂商参数不兼容时的降级：不能因为一家不支持 temperature 就整家不可用。"""

    def setUp(self):
        super().setUp()
        os.environ.pop("LLM_NO_CACHE", None)
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.cache = os.path.join(self.tmp.name, "c.json")

    def tearDown(self):
        self.tmp.cleanup()
        os.environ["LLM_NO_CACHE"] = "1"
        super().tearDown()

    def test_temperature_rejected_then_retried_without_it(self):
        _Handler.queue = [
            (400, {"error": {"message": "Parameter 'temperature'=0.2 is not supported"}}),
            (200, self.completion("ok")),
        ]
        r = chat(self.cfg(), [{"role": "user", "content": "hi"}],
                 temperature=0.2, cache_path=self.cache)
        self.assertEqual(r.text, "ok")
        self.assertEqual(len(_Handler.seen), 2)
        self.assertNotIn("temperature", _Handler.seen[1]["body"],
                         "第二次请求应去掉 temperature")

    def test_other_400_not_retried(self):
        _Handler.queue = [(400, {"error": {"message": "bad model"}})]
        with self.assertRaises(LLMError):
            chat(self.cfg(), [{"role": "user", "content": "hi"}], cache_path=self.cache)
        self.assertEqual(len(_Handler.seen), 1)

    def test_truncated_result_not_cached(self):
        """半截文本若进缓存，下次会直接命中，等于永久固化错误答案。"""
        _Handler.queue = [(200, self.completion("半句话", finish="length", reasoning=900)),
                          (200, self.completion("完整回答", finish="stop"))]
        a = chat(self.cfg(), [{"role": "user", "content": "hi"}], cache_path=self.cache)
        b = chat(self.cfg(), [{"role": "user", "content": "hi"}], cache_path=self.cache)
        self.assertEqual(a.finish_reason, "length")
        self.assertFalse(b.from_cache)
        self.assertEqual(b.text, "完整回答")
        self.assertEqual(len(_Handler.seen), 2)


class TestEnvConfig(unittest.TestCase):
    def setUp(self):
        # 置为已加载，避免读到工作目录里真实的 .env.local（会让用例随环境变化）
        llm._DOTENV = {}
        llm._DOTENV_LOADED = True

    def tearDown(self):
        llm._DOTENV = {}
        llm._DOTENV_LOADED = False

    def test_specific_provider(self):
        with mock.patch.dict(os.environ, {"DEEPSEEK_API_KEY": "sk-x"}, clear=False):
            cfg = from_env("deepseek")
        self.assertEqual(cfg.provider, "deepseek")
        self.assertEqual(cfg.model, "deepseek-chat")
        self.assertIn("api.deepseek.com", cfg.base_url)
        self.assertNotIn("sk-x", cfg.describe(), "配置摘要不能含密钥")

    def test_auto_picks_first_available(self):
        env = {"MOONSHOT_API_KEY": "sk-m"}
        with mock.patch.dict(os.environ, env, clear=False):
            for name in ("DEEPSEEK_API_KEY", "OPENAI_API_KEY", "ZHIPU_API_KEY", "LLM_API_KEY"):
                os.environ.pop(name, None)
            cfg = from_env("auto")
        self.assertEqual(cfg.provider, "moonshot")

    def test_missing_key_gives_actionable_help(self):
        for name in ("DEEPSEEK_API_KEY", "OPENAI_API_KEY", "MOONSHOT_API_KEY",
                     "ZHIPU_API_KEY", "LLM_API_KEY"):
            os.environ.pop(name, None)
        os.environ.pop("LLM_BASE_URL", None)
        with self.assertRaises(LLMError) as ctx:
            from_env("auto")
        self.assertIn("DEEPSEEK_API_KEY", str(ctx.exception))
        self.assertIn(".env.local", str(ctx.exception))

    def test_default_timeout_allows_slow_reasoning_models(self):
        """推理型模型可能思考数十秒；30 秒默认值会把它误判为失败。"""
        with mock.patch.dict(os.environ, {"DEEPSEEK_API_KEY": "sk-x"}, clear=False):
            cfg = from_env("deepseek")
        self.assertGreaterEqual(cfg.timeout, 60)

    def test_timeout_can_be_overridden(self):
        with mock.patch.dict(os.environ, {"DEEPSEEK_API_KEY": "sk-x",
                                          "LLM_TIMEOUT": "150"}, clear=False):
            cfg = from_env("deepseek")
        self.assertEqual(cfg.timeout, 150)

    def test_generic_provider(self):
        with mock.patch.dict(os.environ, {"LLM_API_KEY": "k", "LLM_BASE_URL": "http://x/v1",
                                          "LLM_MODEL": "m"}, clear=False):
            cfg = from_env("generic")
        self.assertEqual((cfg.base_url, cfg.model, cfg.api_key), ("http://x/v1", "m", "k"))

    def test_unknown_provider_lists_options(self):
        with self.assertRaises(LLMError) as ctx:
            from_env("nope")
        self.assertIn("deepseek", str(ctx.exception))


class TestDotenv(unittest.TestCase):
    def setUp(self):
        llm._DOTENV = {}
        llm._DOTENV_LOADED = False
        for name in ("DEEPSEEK_API_KEY", "LLM_API_KEY", "LLM_BASE_URL", "LLM_TIMEOUT"):
            os.environ.pop(name, None)

    def tearDown(self):
        llm._DOTENV = {}
        llm._DOTENV_LOADED = False

    def test_reads_env_file(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, ".env.local")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("# 注释\nDEEPSEEK_API_KEY=sk-from-file\n\nBAD_LINE\n")
            with mock.patch.dict(os.environ, {"POWERAGENT_ENV_FILE": path}, clear=False):
                cfg = from_env("deepseek")
        self.assertEqual(cfg.api_key, "sk-from-file")

    def test_real_env_wins_over_file(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, ".env.local")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("DEEPSEEK_API_KEY=sk-file\n")
            with mock.patch.dict(os.environ, {"POWERAGENT_ENV_FILE": path,
                                              "DEEPSEEK_API_KEY": "sk-env"}, clear=False):
                cfg = from_env("deepseek")
        self.assertEqual(cfg.api_key, "sk-env")

    def test_quoted_values_stripped(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, ".env.local")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write('LLM_API_KEY="quoted-key"\nLLM_BASE_URL=http://y/v1\n')
            with mock.patch.dict(os.environ, {"POWERAGENT_ENV_FILE": path}, clear=False):
                got = load_dotenv()
        self.assertEqual(got["LLM_API_KEY"], "quoted-key")


class TestExtractJson(unittest.TestCase):
    def test_plain(self):
        self.assertEqual(extract_json_object('{"a": 1}'), {"a": 1})

    def test_fenced_code_block(self):
        self.assertEqual(extract_json_object('```json\n{"a": 2}\n```'), {"a": 2})

    def test_prose_around(self):
        self.assertEqual(extract_json_object('好的，结果：{"a": 3} 完毕'), {"a": 3})

    def test_none_when_absent(self):
        self.assertIsNone(extract_json_object("没有 JSON"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
