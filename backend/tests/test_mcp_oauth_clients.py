"""Which clients may connect, and how their metadata documents are fetched (never anything else)."""
import json
import unittest

import httpx

from app.mcp.oauth_clients import (
    MAX_DOCUMENT_BYTES,
    STALE_GRACE_SECONDS,
    ClientRejected,
    ClientResolver,
    ClientUnavailable,
    compile_allowlist,
)

CHATGPT_ALLOWLIST = ["https://chatgpt.com/oauth/client.json", "https://chatgpt.com/oauth/*/client.json"]
CLIENT_ID = "https://client.test/oauth/client.json"
DOCUMENT = {"client_id": CLIENT_ID, "client_name": "Test Client", "redirect_uris": ["https://client.test/callback"]}


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def serving(*responses):
    """A transport answering successive requests with the given responses; records every request."""
    requests = []
    queue = list(responses)

    def handle(request):
        requests.append(request)
        response = queue.pop(0) if len(queue) > 1 else queue[0]
        return response() if callable(response) else response

    return httpx.MockTransport(handle), requests


def ok(document=DOCUMENT, **headers):
    return httpx.Response(200, content=json.dumps(document).encode(), headers=headers)


class AllowlistTests(unittest.TestCase):
    def test_exact_urls_and_one_wildcard_path_segment_are_allowed(self):
        resolver = ClientResolver(CHATGPT_ALLOWLIST)
        for client_id in ("https://chatgpt.com/oauth/client.json", "https://chatgpt.com/oauth/cb_123-AB/client.json"):
            with self.subTest(client_id=client_id):
                self.assertTrue(resolver.is_allowed(client_id))
        for client_id in (
            "http://chatgpt.com/oauth/client.json",
            "https://chatgpt.com.evil.test/oauth/client.json",
            "https://evil.test/oauth/client.json",
            "https://chatgpt.com/oauth/a/b/client.json",
            "https://chatgpt.com/oauth/../client.json",
            "https://chatgpt.com/oauth/client.json?x=1",
            "https://chatgpt.com/oauth/client.json#x",
            "https://chatgpt.com/oauth//client.json",
            "https://chatgpt.com/oauth/" + "a" * 600 + "/client.json",
            None, 42,
        ):
            with self.subTest(client_id=client_id):
                self.assertFalse(resolver.is_allowed(client_id))

    def test_bad_allowlist_entries_fail_at_startup(self):
        for entry in ("http://chatgpt.com/oauth/client.json", "https://*.chatgpt.com/client.json",
                      "https://chatgpt.com/oauth/client*.json", "https://chatgpt.com/x?y=1", "chatgpt.com/client.json", ""):
            with self.subTest(entry=entry), self.assertRaises(ValueError):
                compile_allowlist([entry])


class FetchTests(unittest.IsolatedAsyncioTestCase):
    async def test_a_valid_document_is_fetched_once_and_cached_for_its_max_age(self):
        transport, requests = serving(ok(**{"Cache-Control": "max-age=600"}))
        clock = Clock()
        resolver = ClientResolver([CLIENT_ID], transport=transport, clock=clock)
        client = await resolver.resolve(CLIENT_ID)
        self.assertEqual((client.client_name, client.redirect_uris, client.host),
                         ("Test Client", ("https://client.test/callback",), "client.test"))
        clock.now += 599
        await resolver.resolve(CLIENT_ID)
        self.assertEqual(len(requests), 1)
        clock.now += 2
        await resolver.resolve(CLIENT_ID)
        self.assertEqual(len(requests), 2)

    async def test_unlisted_clients_are_never_fetched(self):
        transport, requests = serving(ok())
        resolver = ClientResolver(CHATGPT_ALLOWLIST, transport=transport)
        with self.assertRaises(ClientRejected):
            await resolver.resolve("http://169.254.169.254/latest/meta-data/client.json")
        self.assertEqual(requests, [])

    async def test_redirects_are_not_followed(self):
        transport, requests = serving(httpx.Response(302, headers={"Location": "http://127.0.0.1/admin"}))
        with self.assertRaises(ClientUnavailable):
            await ClientResolver([CLIENT_ID], transport=transport).resolve(CLIENT_ID)
        self.assertEqual([str(r.url) for r in requests], [CLIENT_ID])

    async def test_documents_that_do_not_describe_this_client_are_rejected(self):
        for name, response in (
            ("not json", httpx.Response(200, content=b"<html>")),
            ("not an object", ok(["x"])),
            ("other client_id", ok({**DOCUMENT, "client_id": "https://other.test/client.json"})),
            ("no redirect", ok({**DOCUMENT, "redirect_uris": []})),
            ("http redirect", ok({**DOCUMENT, "redirect_uris": ["http://client.test/callback"]})),
        ):
            with self.subTest(name):
                transport, _ = serving(response)
                with self.assertRaises(ClientRejected):
                    await ClientResolver([CLIENT_ID], transport=transport).resolve(CLIENT_ID)

    async def test_an_oversized_document_is_refused_even_when_it_is_valid(self):
        transport, _ = serving(ok({**DOCUMENT, "client_name": "x" * MAX_DOCUMENT_BYTES}))
        with self.assertRaisesRegex(ClientRejected, "too large"):
            await ClientResolver([CLIENT_ID], transport=transport).resolve(CLIENT_ID)

    async def test_a_missing_name_falls_back_to_the_host_and_control_characters_are_dropped(self):
        transport, _ = serving(ok({**DOCUMENT, "client_name": "Evil‮\n\tApp"}))
        self.assertEqual((await ClientResolver([CLIENT_ID], transport=transport).resolve(CLIENT_ID)).client_name, "EvilApp")
        transport, _ = serving(ok({key: value for key, value in DOCUMENT.items() if key != "client_name"}))
        self.assertEqual((await ClientResolver([CLIENT_ID], transport=transport).resolve(CLIENT_ID)).client_name,
                         "client.test")

    async def test_an_outage_serves_the_last_good_document_for_a_while_but_never_a_rejected_one(self):
        def unreachable():
            raise httpx.ConnectError("down")

        clock = Clock()
        transport, _ = serving(ok(**{"Cache-Control": "max-age=300"}), unreachable)
        resolver = ClientResolver([CLIENT_ID], transport=transport, clock=clock)
        first = await resolver.resolve(CLIENT_ID)
        clock.now += 301
        self.assertEqual(await resolver.resolve(CLIENT_ID), first)
        clock.now += STALE_GRACE_SECONDS
        with self.assertRaises(ClientUnavailable):
            await resolver.resolve(CLIENT_ID)

        transport, _ = serving(ok(**{"Cache-Control": "max-age=300"}), ok({**DOCUMENT, "client_id": "https://x.test/y"}))
        resolver = ClientResolver([CLIENT_ID], transport=transport, clock=clock)
        await resolver.resolve(CLIENT_ID)
        clock.now += 301
        with self.assertRaises(ClientRejected):
            await resolver.resolve(CLIENT_ID)


if __name__ == "__main__":
    unittest.main()
