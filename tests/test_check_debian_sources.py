"""Tests for scripts/check_debian_sources.py, which compares the Debian sources of the Dockerfile with Debian 13."""

import http.client
import importlib.util
import io
import json
import sys
import urllib.error
from email.message import Message
from pathlib import Path
from types import ModuleType
from unittest.mock import call, patch

import pytest

SCRIPT = Path(__file__).parent.parent / "scripts" / "check_debian_sources.py"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("check_debian_sources", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


check_debian_sources = _load()
Source = check_debian_sources.Source


@pytest.mark.parametrize(
    ("left", "right", "expected"),
    [
        ("0.1.7-1", "0.1.7-1", 0),
        ("0.1.7-1+deb13u1", "0.1.7-1", 1),
        ("0.1.7-1+deb13u1", "0.1.7-1+deb13u2", -1),
        ("0.1.7-1", "0.1.11-1", -1),
        ("1.0~rc1-1", "1.0-1", -1),
        ("1.0-1", "1.0~rc1-1", 1),
        ("1:0.1-1", "2.0-1", 1),
        ("0.2.8+ds-3", "0.2.8+ds-3+b2", -1),
        ("1.1.0+ds-3", "1.1.0-3", 1),
        ("1.0a-1", "1.0-1", 1),
        ("1.0", "1.0-0", 0),
        ("10", "9", 1),
    ],
)
def test_compare_versions_follows_dpkg(left: str, right: str, expected: int) -> None:
    """The comparison gives what dpkg --compare-versions gives."""
    assert check_debian_sources.compare_versions(left, right) == expected


def test_sources_of_the_dockerfile_are_the_four_debian_sources() -> None:
    """The Dockerfile builds librevenge, libvisio, libuemf and libemf2svg from Debian 13 sources."""
    sources = check_debian_sources.sources_of((SCRIPT.parent.parent / "Dockerfile").read_text(encoding="utf-8"))
    assert [s.package for s in sources] == ["librevenge", "libvisio", "libuemf", "libemf2svg"]
    assert Source("libvisio", "0.1.7-1+deb13u1") in sources


def test_sources_of_decodes_the_version_and_drops_duplicates() -> None:
    """A version is URL-decoded, and a tarball named twice is one source."""
    url = "https://snapshot.debian.org/archive/debian/20220404T205647Z/pool/main/libe/libemf2svg/libemf2svg_1.1.0%2Bds-3.debian.tar.xz"
    assert check_debian_sources.sources_of(f"ADD {url} /src/\nADD {url} /src/\nADD https://example.org/x.orig.tar.xz /src/") == [Source("libemf2svg", "1.1.0+ds-3")]


def test_newest_in_suite_takes_the_update_suites_and_ignores_others() -> None:
    """A version of trixie or of a trixie update suite counts, one of forky or bookworm alone does not."""
    versions = [
        {"version": "0.1.12-1", "suites": ["forky", "sid"]},
        {"version": "0.1.7-1+deb13u1", "suites": ["trixie-proposed-updates"]},
        {"version": "0.1.7-1", "suites": ["bookworm", "trixie"]},
        {"version": "0.1.7-1+deb12u1", "suites": ["bookworm-security"]},
    ]
    assert check_debian_sources.newest_in_suite(versions) == "0.1.7-1+deb13u1"
    assert check_debian_sources.newest_in_suite([{"version": "1-1", "suites": ["sid"]}]) is None


def test_check_reports_current_outdated_and_failed_sources() -> None:
    """Each source gets the newest version of Debian 13, or the error that kept it unknown."""
    answers = {
        "current": [{"version": "1-1", "suites": ["trixie"]}],
        "outdated": [{"version": "1-1", "suites": ["trixie"]}, {"version": "1-1+deb13u1", "suites": ["trixie-security"]}],
        "missing": [{"version": "1-1", "suites": ["sid"]}],
    }

    def fetch(package: str) -> list[dict]:
        if package == "offline":
            raise OSError("no network")
        return answers[package]

    results = check_debian_sources.check([Source(p, "1-1") for p in ("current", "outdated", "missing", "offline")], fetch)
    assert [r.outdated for r in results] == [False, True, False, False]
    assert [r.error for r in results] == [None, None, "no version in trixie", "OSError: no network"]

    table, passed = check_debian_sources.report(results)
    assert not passed
    assert "| current | 1-1 | 1-1 | current |" in table
    assert "| outdated | 1-1 | 1-1+deb13u1 | newer in Debian |" in table
    assert "| offline | 1-1 | - | error: OSError: no network |" in table


def test_report_passes_when_every_source_is_current() -> None:
    """A table of current sources passes."""
    _, passed = check_debian_sources.report([check_debian_sources.Result(Source("a", "1-1"), newest="1-1")])
    assert passed


def test_fetch_versions_reads_the_versions_of_sources_debian_org() -> None:
    """The versions come from the API of sources.debian.org, with a User-Agent of the service."""
    body = io.BytesIO(json.dumps({"package": "libvisio", "versions": [{"version": "1-1", "suites": ["trixie"]}]}).encode())
    with patch.object(check_debian_sources.urllib.request, "urlopen", return_value=body) as urlopen:
        assert check_debian_sources.fetch_versions("libvisio") == [{"version": "1-1", "suites": ["trixie"]}]
    request = urlopen.call_args.args[0]
    assert request.full_url == "https://sources.debian.org/api/src/libvisio/"
    assert request.get_header("User-agent") == "weasyprint-service-check"


def _http_error(code: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError("https://sources.debian.org/api/src/libvisio/", code, "error", Message(), None)


@pytest.mark.parametrize("error", [_http_error(503), _http_error(429), urllib.error.URLError("timed out"), TimeoutError("timed out")])
def test_fetch_versions_asks_again_after_a_transient_error(error: OSError) -> None:
    """An overloaded server or a network error is retried after a pause, and the answer counts."""
    body = io.BytesIO(json.dumps({"versions": [{"version": "1-1", "suites": ["trixie"]}]}).encode())
    with patch.object(check_debian_sources.urllib.request, "urlopen", side_effect=[error, body]), patch.object(check_debian_sources.time, "sleep") as sleep:
        assert check_debian_sources.fetch_versions("libvisio") == [{"version": "1-1", "suites": ["trixie"]}]
    sleep.assert_called_once_with(check_debian_sources.RETRY_DELAYS[0])


def test_an_interrupted_answer_is_asked_again_and_then_an_error() -> None:
    """A connection closed in the middle of the body is no OSError of its own: it is retried, and never stops the check."""
    interrupted = http.client.IncompleteRead(b"{", 10)
    body = io.BytesIO(json.dumps({"versions": [{"version": "1-1", "suites": ["trixie"]}]}).encode())
    with patch.object(check_debian_sources.urllib.request, "urlopen"), patch.object(check_debian_sources.time, "sleep"):
        with patch.object(check_debian_sources.json, "load", side_effect=[interrupted, json.load(body)]):
            assert check_debian_sources.fetch_versions("libvisio") == [{"version": "1-1", "suites": ["trixie"]}]
        with patch.object(check_debian_sources.json, "load", side_effect=interrupted):
            (result,) = check_debian_sources.check([Source("libvisio", "1-1")])
    assert result.error is not None
    assert "IncompleteRead" in result.error


def test_check_fails_when_the_server_stays_unavailable() -> None:
    """After the last attempt the source is an error: an unknown version is no pass."""
    with patch.object(check_debian_sources.urllib.request, "urlopen", side_effect=_http_error(503)) as urlopen, patch.object(check_debian_sources.time, "sleep") as sleep:
        results = check_debian_sources.check([Source("libvisio", "1-1")])
    assert urlopen.call_count == len(check_debian_sources.RETRY_DELAYS) + 1
    assert sleep.call_args_list == [call(delay) for delay in check_debian_sources.RETRY_DELAYS]
    _, passed = check_debian_sources.report(results)
    assert not passed


def test_fetch_versions_does_not_retry_a_missing_package() -> None:
    """A 404 stays a 404: it fails at once."""
    with (
        patch.object(check_debian_sources.urllib.request, "urlopen", side_effect=_http_error(404)) as urlopen,
        patch.object(check_debian_sources.time, "sleep") as sleep,
        pytest.raises(urllib.error.HTTPError),
    ):
        check_debian_sources.fetch_versions("libvisio")
    urlopen.assert_called_once()
    sleep.assert_not_called()


def test_main_prints_the_table_and_fails_on_an_outdated_source(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """main exits 1 when a source is behind, 0 when all are current."""
    dockerfile = tmp_path / "Dockerfile"
    dockerfile.write_text("ADD https://snapshot.debian.org/archive/debian/1/pool/main/l/libx/libx_1-1.debian.tar.xz /src/\n", encoding="utf-8")
    with patch.object(check_debian_sources, "fetch_versions", return_value=[{"version": "1-2", "suites": ["trixie"]}]):
        assert check_debian_sources.main(["--dockerfile", str(dockerfile)]) == 1
    assert "| libx | 1-1 | 1-2 | newer in Debian |" in capsys.readouterr().out
    with patch.object(check_debian_sources, "fetch_versions", return_value=[{"version": "1-1", "suites": ["trixie"]}]):
        assert check_debian_sources.main(["--dockerfile", str(dockerfile)]) == 0


def test_main_fails_without_a_debian_source(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """A Dockerfile without a Debian source is an error, not a pass."""
    dockerfile = tmp_path / "Dockerfile"
    dockerfile.write_text("FROM scratch\n", encoding="utf-8")
    assert check_debian_sources.main(["--dockerfile", str(dockerfile)]) == 1
    assert "No Debian source" in capsys.readouterr().err
