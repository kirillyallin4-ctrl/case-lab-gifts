import unittest

from fastapi import HTTPException

from app.commerce import _validate_images


class ProductImageValidationTests(unittest.TestCase):
    def test_empty_gallery_is_allowed(self):
        self.assertEqual(_validate_images([]), [])

    def test_secure_remote_image_url_is_allowed(self):
        self.assertEqual(
            _validate_images(["https://cdn.example.com/gifts/box.webp"]),
            ["https://cdn.example.com/gifts/box.webp"],
        )

    def test_non_https_url_is_rejected(self):
        with self.assertRaises(HTTPException):
            _validate_images(["http://example.com/image.jpg"])

    def test_more_than_six_images_is_rejected(self):
        with self.assertRaises(HTTPException):
            _validate_images(["https://cdn.example.com/{}.jpg".format(i) for i in range(7)])

    def test_non_image_data_is_rejected(self):
        with self.assertRaises(HTTPException):
            _validate_images(["data:text/plain;base64,SGVsbG8="])


if __name__ == "__main__":
    unittest.main()
