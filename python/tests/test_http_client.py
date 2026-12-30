# @author ssrjkk | volley
"""Tests for HttpClient class."""

from email.message import Message
from unittest.mock import Mock, patch
from volley import HttpClient, HttpRequest


class TestHttpClient:
    """Test HttpClient HTTP requests."""

    def test_http_client_default_values(self) -> None:
        """Test HttpClient default initialization."""
        client = HttpClient()
        assert client.timeout_ms == 5000
        assert client.keep_alive is True

    @patch("urllib.request.urlopen")
    def test_request_success(self, mock_urlopen: Mock) -> None:
        """Test successful HTTP request."""
        mock_response = Mock()
        mock_response.status = 200
        mock_response.read.return_value = b'{"status": "ok"}'
        mock_response.headers = {"Content-Type": "application/json"}
        mock_urlopen.return_value = mock_response

        client = HttpClient()
        req = HttpRequest(method="GET", target="/api/test", host="example.com", port="80")
        result = client.request(req)

        assert result["status_code"] == 200
        assert result["body"] == '{"status": "ok"}'
        assert "latency_us" in result
        assert result["latency_us"] >= 0

    @patch("urllib.request.urlopen")
    def test_request_https_port_443(self, mock_urlopen: Mock) -> None:
        """Test HTTPS request on port 443."""
        mock_response = Mock()
        mock_response.status = 200
        mock_response.read.return_value = b"OK"
        mock_response.headers = {}
        mock_urlopen.return_value = mock_response

        client = HttpClient()
        req = HttpRequest(method="GET", target="/", host="example.com", port="443")
        result = client.request(req)

        assert result["status_code"] == 200

    @patch("urllib.request.urlopen")
    def test_request_with_body(self, mock_urlopen: Mock) -> None:
        """Test HTTP request with body."""
        mock_response = Mock()
        mock_response.status = 201
        mock_response.read.return_value = b"Created"
        mock_response.headers = {}
        mock_urlopen.return_value = mock_response

        client = HttpClient()
        req = HttpRequest(
            method="POST",
            target="/api/create",
            body='{"name": "test"}',
            host="example.com",
            port="80",
        )
        result = client.request(req)

        assert result["status_code"] == 201

    @patch("urllib.request.urlopen")
    def test_request_http_error(self, mock_urlopen: Mock) -> None:
        """Test HTTP error response."""
        import urllib.error

        error = urllib.error.HTTPError(
            url="http://example.com/notfound",
            code=404,
            msg="Not Found",
            hdrs=Message(),
            fp=Mock(read=Mock(return_value=b"Not Found")),
        )
        mock_urlopen.side_effect = error

        client = HttpClient()
        req = HttpRequest(method="GET", target="/notfound", host="example.com", port="80")
        result = client.request(req)

        assert result["status_code"] == 404
        assert result["body"] == "Not Found"

    @patch("urllib.request.urlopen")
    def test_request_connection_error(self, mock_urlopen: Mock) -> None:
        """Test connection error."""
        mock_urlopen.side_effect = Exception("Connection refused")

        client = HttpClient()
        req = HttpRequest(method="GET", target="/", host="example.com", port="80")
        result = client.request(req)

        assert result["status_code"] == 0
        assert "Connection refused" in result["body"]
        assert result["latency_us"] == 0

    @patch("urllib.request.urlopen")
    def test_request_with_headers(self, mock_urlopen: Mock) -> None:
        """Test request with custom headers."""
        mock_response = Mock()
        mock_response.status = 200
        mock_response.read.return_value = b"OK"
        mock_response.headers = {}
        mock_urlopen.return_value = mock_response

        client = HttpClient()
        req = HttpRequest(
            method="GET", target="/", host="example.com", port="80", headers={"X-Custom": "value"}
        )
        result = client.request(req)

        assert result["status_code"] == 200


@patch("urllib.request.urlopen")
def test_binary_success_is_not_misclassified_as_transport_failure(mock_urlopen: Mock) -> None:
    response = Mock()
    response.status = 200
    response.read.return_value = b"\xff"
    response.headers = {}
    mock_urlopen.return_value = response

    result = HttpClient().request(
        HttpRequest(method="GET", host="example.invalid", target="/", port="80")
    )
    assert result["status_code"] == 200
    assert result["body"] == "\ufffd"
    response.close.assert_called_once()


@patch("urllib.request.urlopen")
def test_binary_http_error_preserves_status_and_releases_response(mock_urlopen: Mock) -> None:
    import urllib.error

    body = Mock(read=Mock(return_value=b"\xff"))
    error = urllib.error.HTTPError(
        url="http://example.invalid", code=500, msg="Error", hdrs=Message(), fp=body
    )
    mock_urlopen.side_effect = error
    result = HttpClient().request(
        HttpRequest(method="GET", host="example.invalid", target="/", port="80")
    )
    assert result["status_code"] == 500
    assert result["body"] == "\ufffd"
    body.close.assert_called_once()


def test_mocked_response_latency_ignores_wall_clock_adjustment() -> None:
    import urllib.error

    req = HttpRequest(method="GET", host="example.invalid", port="80", target="/")
    for status in (200, 404):
        response = Mock()
        response.status = status
        response.read.return_value = b"fixture"
        response.headers = {}
        with patch("volley.core.time") as clock, patch("urllib.request.urlopen") as urlopen:
            clock.time.side_effect = [1000.0, 500.0]
            clock.perf_counter_ns.side_effect = [1_000_000_000, 1_000_123_000]
            if status == 200:
                urlopen.return_value = response
            else:
                urlopen.side_effect = urllib.error.HTTPError(
                    req.target, status, "fixture", Message(), response
                )
            result = HttpClient().request(req)
            assert result["status_code"] == status
            assert result["latency_us"] == 123
            response.close.assert_called_once()
