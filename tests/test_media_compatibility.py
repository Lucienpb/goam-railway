import asyncio
import gzip
import unittest

from streamlit.web.server.starlette.starlette_gzip_middleware import (
    SelectiveGZipMiddleware,
)


class MediaCompatibilityTests(unittest.TestCase):
    def test_image_responses_include_headers_and_body(self):
        body = b"image content" * 100

        async def app(scope, receive, send):
            await send({
                "type": "http.response.start",
                "status": 200,
                "headers": [(b"content-type", b"image/png")],
            })
            await send({"type": "http.response.body", "body": body})

        async def request(accept_encoding):
            messages = []

            async def receive():
                return {"type": "http.request"}

            async def send(message):
                messages.append(message)

            scope = {
                "type": "http",
                "path": "/media/logo.png",
                "headers": [(b"accept-encoding", accept_encoding)],
            }
            await SelectiveGZipMiddleware(app)(scope, receive, send)
            return messages

        for encoding in (b"identity", b"gzip"):
            with self.subTest(encoding=encoding):
                messages = asyncio.run(request(encoding))
                self.assertEqual(
                    [message["type"] for message in messages],
                    ["http.response.start", "http.response.body"],
                )
                self.assertEqual(messages[0]["status"], 200)
                headers = dict(messages[0]["headers"])
                self.assertEqual(headers[b"content-type"], b"image/png")
                response_body = messages[1]["body"]
                if headers.get(b"content-encoding") == b"gzip":
                    response_body = gzip.decompress(response_body)
                self.assertEqual(response_body, body)


if __name__ == "__main__":
    unittest.main()
