"""Tests for GEOweb"""

import os
import time

import pandas as pd
import pytest
import requests

from pysradb.geoweb import GEOweb
from tests.conftest import skip_on_network_failure


class NetworkTolerantGEOweb:
    def __init__(self, client):
        self._client = client

    def __getattr__(self, name):
        attr = getattr(self._client, name)
        if not callable(attr):
            return attr

        return skip_on_network_failure(attr)


@pytest.fixture(scope="module")
def geoweb_connection():
    client = GEOweb()
    time.sleep(2)
    return NetworkTolerantGEOweb(client)


def test_valid_download_links(geoweb_connection):
    """Test if all links for a project are scraped"""
    links, url = geoweb_connection.get_download_links("GSE161707")
    assert links == ["GSE161707_RAW.tar", "filelist.txt"]


def test_invalid_download_links(geoweb_connection):
    """Test if invalid GEO ID raises the expected error"""
    with pytest.raises(KeyError):
        links, url = geoweb_connection.get_download_links("GSE1691709")


def test_file_download(geoweb_connection):
    """Test if file actually gets downloaded"""
    geoweb_connection.download(
        links=["GSE161707_RAW.tar", "filelist.txt"],
        root_url="https://ftp.ncbi.nlm.nih.gov/geo/series/GSE161nnn/GSE161707/suppl/",
        gse="GSE161707",
        out_dir="geoweb_downloads",
    )
    assert os.path.getsize("geoweb_downloads/GSE161707/GSE161707_RAW.tar")
    assert os.path.getsize("geoweb_downloads/GSE161707/GSE161707_filelist.txt")


@pytest.fixture
def mock_geo_listing(monkeypatch):
    """Serve deterministic GEO directory responses without network access."""
    responses = []

    def add(status, body):
        responses.append((status, body))

    calls = []

    def fake_get(url, **kwargs):
        calls.append(url)
        status, body = responses.pop(0)
        response = requests.Response()
        response.status_code = status
        response.url = url
        response._content = body.encode()
        return response

    monkeypatch.setattr("pysradb.geoweb.requests.get", fake_get)
    return add, calls


def test_offline_valid_download_links(mock_geo_listing):
    add, calls = mock_geo_listing
    add(
        200,
        '<html><a href="/geo/series/GSE1nnn/GSE1234/">Parent Directory</a>'
        '<a href="GSE1234_RAW.tar">Raw</a><a href="filelist.txt">File list</a>'
        '<a href="https://www.hhs.gov/vulnerability-disclosure-policy/index.html">'
        "Disclosure policy</a></html>",
    )
    links, url = GEOweb().get_download_links("GSE1234")
    assert links == ["GSE1234_RAW.tar", "filelist.txt"]
    assert url.endswith("/GSE1234/suppl/")
    assert calls == [url]


def test_offline_existing_series_without_supplementary_directory(mock_geo_listing):
    add, calls = mock_geo_listing
    add(404, '<html><a href="/">Home</a>Not found</html>')
    add(200, '<html><a href="matrix/">Matrix</a></html>')
    with pytest.raises(FileNotFoundError, match="No downloadable supplementary files"):
        GEOweb().get_download_links("GSE1234")
    assert calls[0].endswith("/GSE1234/suppl/")
    assert calls[1].endswith("/GSE1234/")
    assert len(calls) == 2


def test_offline_unavailable_series(mock_geo_listing):
    add, calls = mock_geo_listing
    add(404, '<html><a href="/">Home</a>Not found</html>')
    add(404, '<html><a href="/">Home</a>Not found</html>')
    with pytest.raises(KeyError, match="GSE1234"):
        GEOweb().get_download_links("GSE1234")
    assert calls[0].endswith("/GSE1234/suppl/")
    assert calls[1].endswith("/GSE1234/")
    assert len(calls) == 2


def test_offline_http_error(mock_geo_listing):
    add, calls = mock_geo_listing
    add(503, '<html><a href="/">Home</a>Unavailable</html>')
    with pytest.raises(requests.HTTPError) as error:
        GEOweb().get_download_links("GSE1234")
    assert error.value.response.status_code == 503
    assert len(calls) == 1


def test_offline_parent_http_error(mock_geo_listing):
    add, calls = mock_geo_listing
    add(404, '<html><a href="/">Home</a>Not found</html>')
    add(503, '<html><a href="/">Home</a>Unavailable</html>')
    with pytest.raises(requests.HTTPError) as error:
        GEOweb().get_download_links("GSE1234")
    assert error.value.response.status_code == 503
    assert len(calls) == 2


def test_offline_empty_download_listing(mock_geo_listing):
    add, calls = mock_geo_listing
    add(200, '<html><a href="/geo/series/GSE1nnn/GSE1234/">Parent Directory</a></html>')
    links, url = GEOweb().get_download_links("GSE1234")
    assert links == []
    assert calls == [url]


def test_offline_parent_homepage(mock_geo_listing):
    add, calls = mock_geo_listing
    add(404, '<html><a href="/">Home</a>Not found</html>')
    add(200, '<html><a href="/">Home</a>Unknown series</html>')
    with pytest.raises(KeyError, match="GSE1234"):
        GEOweb().get_download_links("GSE1234")
    assert len(calls) == 2


def test_offline_parent_timeout(monkeypatch):
    calls = []

    def fake_get(url, timeout=None):
        calls.append(url)
        if url.endswith("/suppl/"):
            response = requests.Response()
            response.status_code = 404
            response.url = url
            return response
        assert timeout is not None and timeout > 0
        raise requests.Timeout("parent lookup timed out")

    monkeypatch.setattr("pysradb.geoweb.requests.get", fake_get)
    with pytest.raises(requests.Timeout, match="parent lookup timed out"):
        GEOweb().get_download_links("GSE1234")
    assert len(calls) == 2
