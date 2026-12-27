from __future__ import annotations

import unittest
from unittest.mock import AsyncMock, patch

import httpx

from exercise_extractor.web_health import _probe_service, check_ocr_status


class WebHealthTests(unittest.IsolatedAsyncioTestCase):
    async def test_unconfigured_services_do_not_probe(self):
        with patch("exercise_extractor.web_health._probe_service", new_callable=AsyncMock) as probe:
            result = await check_ocr_status({})
        self.assertEqual(result["toc"]["state"], "unconfigured")
        self.assertEqual(result["page"]["state"], "unconfigured")
        probe.assert_not_awaited()

    async def test_services_are_probed_concurrently_and_fail_independently(self):
        async def probe(base_url: str, _model: str, _key: str):
            if "toc" in base_url:
                raise RuntimeError("private-secret-must-not-escape")
            return "online", "正文模型可用。"

        values = {
            "toc_api_base_url": "https://toc.example/v1",
            "toc_vllm_name": "toc-model",
            "toc_api_key": "toc-key",
            "vl_rec_server_url": "https://page.example/v1",
            "vl_rec_api_model_name": "page-model",
            "vl_rec_api_key": "page-key",
        }
        with patch("exercise_extractor.web_health._probe_service", new=probe):
            result = await check_ocr_status(values)
        self.assertEqual(result["toc"]["state"], "unknown")
        self.assertEqual(result["page"]["state"], "online")
        self.assertNotIn("private-secret", result["toc"]["detail"])

    async def test_probe_uses_models_endpoint_and_bearer_key(self):
        requests: list[httpx.Request] = []

        async def handler(request: httpx.Request) -> httpx.Response:
            requests.append(request)
            return httpx.Response(200, json={"data": [{"id": "ocr-model"}]})

        original_client = httpx.AsyncClient

        def client_factory(**options):
            return original_client(transport=httpx.MockTransport(handler), **options)

        with patch("exercise_extractor.web_health.httpx.AsyncClient", side_effect=client_factory):
            result = await _probe_service("https://service.example/v1/", "ocr-model", "probe-key")
        self.assertEqual(result[0], "online")
        self.assertEqual(str(requests[0].url), "https://service.example/v1/models")
        self.assertEqual(requests[0].headers["Authorization"], "Bearer probe-key")

    async def test_missing_model_and_unsupported_endpoint(self):
        async def missing_model(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"data": [{"id": "other-model"}]})

        async def unsupported(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(404, text="sensitive body")

        original_client = httpx.AsyncClient

        for handler, expected_state in ((missing_model, "offline"), (unsupported, "unknown")):
            with self.subTest(expected_state=expected_state):
                factory = lambda **options: original_client(
                    transport=httpx.MockTransport(handler), **options
                )
                with patch("exercise_extractor.web_health.httpx.AsyncClient", side_effect=factory):
                    result = await _probe_service(
                        "https://service.example/v1", "wanted-model", "secret-key"
                    )
                self.assertEqual(result[0], expected_state)
                self.assertNotIn("secret-key", result[1])
                self.assertNotIn("sensitive body", result[1])

    async def test_authentication_failure_and_redirect_are_sanitized_and_not_followed(self):
        requests: list[httpx.Request] = []

        async def handler(request: httpx.Request) -> httpx.Response:
            requests.append(request)
            if request.url.host == "service.example":
                return httpx.Response(302, headers={"Location": "https://redirect.example/models"})
            return httpx.Response(401, text="secret-key")

        original_client = httpx.AsyncClient
        factory = lambda **options: original_client(transport=httpx.MockTransport(handler), **options)
        with patch("exercise_extractor.web_health.httpx.AsyncClient", side_effect=factory):
            redirect = await _probe_service(
                "https://service.example/v1", "wanted", "secret-key"
            )
        self.assertEqual(redirect[0], "unknown")
        self.assertEqual(len(requests), 1)
        self.assertNotIn("secret-key", redirect[1])

        async def unauthorized(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(401, text="secret-key")

        factory = lambda **options: original_client(
            transport=httpx.MockTransport(unauthorized), **options
        )
        with patch("exercise_extractor.web_health.httpx.AsyncClient", side_effect=factory):
            auth = await _probe_service("https://service.example/v1", "wanted", "secret-key")
        self.assertEqual(auth[0], "offline")
        self.assertIn("鉴权失败", auth[1])
        self.assertNotIn("secret-key", auth[1])

    async def test_rejects_query_credentials_and_invalid_ports(self):
        with patch("exercise_extractor.web_health.httpx.AsyncClient") as client:
            query = await _probe_service(
                "https://service.example/v1?api_key=private", "wanted", "secret-key"
            )
            userinfo = await _probe_service(
                "https://secret-key@service.example/v1", "wanted", "secret-key"
            )
            port = await _probe_service("http://service.example:70000/v1", "wanted", "",)
        self.assertEqual(query[0], "offline")
        self.assertEqual(userinfo[0], "offline")
        self.assertEqual(port[0], "offline")
        client.assert_not_called()


if __name__ == "__main__":
    unittest.main()
