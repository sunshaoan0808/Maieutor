import base64
import unittest

from fastapi import HTTPException

from app.routers.chat import _image_data_url


def _b64(data: bytes) -> str:
    return base64.b64encode(data + b"\0" * 32).decode()


class ChatImageMediaTypeTests(unittest.TestCase):
    def test_media_type_follows_the_image_bytes(self):
        cases = {
            b"\x89PNG\r\n\x1a\n": "image/png",
            b"\xff\xd8\xff\xe0": "image/jpeg",
            b"GIF89a": "image/gif",
            b"RIFF\x00\x00\x00\x00WEBPVP8 ": "image/webp",
        }
        for magic, media_type in cases.items():
            payload = _b64(magic)
            self.assertEqual(_image_data_url(payload), f"data:{media_type};base64,{payload}")

    def test_mislabelled_data_url_is_corrected(self):
        payload = _b64(b"\xff\xd8\xff\xe0")
        self.assertEqual(_image_data_url(f"data:image/png;base64,{payload}"), f"data:image/jpeg;base64,{payload}")

    def test_unsupported_or_invalid_images_are_rejected(self):
        for image in (_b64(b"<svg xmlns"), "not base64 at all!", ""):
            with self.assertRaises(HTTPException) as caught:
                _image_data_url(image)
            self.assertEqual(caught.exception.status_code, 400)


if __name__ == "__main__":
    unittest.main()
