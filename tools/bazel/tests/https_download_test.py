"""Build input downloads must stay on the selected HTTPS origin."""

from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from tools.bazel.ci import https_download


class HttpsDownloadTest(unittest.TestCase):
    def test_only_exact_https_origin_is_opened(self):
        with patch.object(https_download, "build_opener") as opener:
            for url in ("file:///tmp/archive", "http://api.github.com/resource",
                        "https://api.github.com@other.example/", "https://user@api.github.com/",
                        "https://api.github.com.other.example/", "https://api.github.com:442/"):
                with self.subTest(url=url), self.assertRaises(ValueError):
                    https_download.open_https(url, "api.github.com", timeout=5)
            opener.assert_not_called()
            url = "https://api.github.com/repos/example/project"
            https_download.open_https(url, "api.github.com", timeout=5, headers={"Authorization": "Bearer fixture"})
            request = opener.return_value.open.call_args.args[0]
            self.assertEqual(request.full_url, url)
            self.assertEqual(request.get_header("Authorization"), "Bearer fixture")
            redirects = opener.call_args.args[0]
            self.assertIsNone(redirects.redirect_request(request, None, 302, "Found", {}, "https://other.example/"))


if __name__ == "__main__":
    unittest.main()
