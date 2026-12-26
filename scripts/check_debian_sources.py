#!/usr/bin/env python3
"""Check that the Debian source packages the Dockerfile builds are the newest of Debian 13.

The Visio stage builds librevenge, libvisio, libuemf and libemf2svg from their Debian 13 sources, by the URL of
each debian.tar.xz on snapshot.debian.org. A scan of their SBOM finds the vulnerabilities Debian tracks. This
check finds a newer revision of a source in trixie or in one of its update suites, which may fix what no
advisory names.

Usage:
    python scripts/check_debian_sources.py [--dockerfile Dockerfile]

Exits 1 when a source is behind Debian 13 or when Debian cannot be asked.
"""

from __future__ import annotations

import argparse
import http.client
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from http import HTTPStatus
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

SUITE = "trixie"
SOURCES_API = "https://sources.debian.org/api/src/{package}/"
# sources.debian.org answers 503 for minutes at a time: the pauses in seconds before the second, third and fourth attempt
RETRY_DELAYS = (10, 30, 60)
DEBIAN_TARBALL = re.compile(r"https://snapshot\.debian\.org/archive/[^\s]+/(?P<package>[a-z0-9][a-z0-9.+-]+)_(?P<version>[^/\s_]+)\.debian\.tar\.xz")


@dataclass(frozen=True)
class Source:
    """A Debian source package the Dockerfile builds."""

    package: str
    version: str


@dataclass(frozen=True)
class Result:
    """The check of one source: the newest version of Debian 13, or the error that kept it unknown."""

    source: Source
    newest: str | None = None
    error: str | None = None

    @property
    def outdated(self) -> bool:
        """Debian 13 has a newer version than the one the Dockerfile builds."""
        return self.newest is not None and compare_versions(self.newest, self.source.version) > 0


def sources_of(dockerfile: str) -> list[Source]:
    """The Debian sources of a Dockerfile, in their order, by the debian.tar.xz each one downloads."""
    found = [Source(m["package"], urllib.parse.unquote(m["version"])) for m in DEBIAN_TARBALL.finditer(dockerfile)]
    return list(dict.fromkeys(found))


def _order(character: str) -> int:
    """The weight dpkg gives a character of the non-digit part of a version: ~ sorts before anything, even the end."""
    if character == "~":
        return -1
    if character.isalpha():
        return ord(character)
    return ord(character) + 256


def _leading(pattern: re.Pattern[str], text: str) -> str:
    """The run at the start of the text that the pattern matches, empty when there is none."""
    match = pattern.match(text)
    return match.group(0) if match else ""


NON_DIGITS = re.compile(r"[^0-9]*")
DIGITS = re.compile(r"[0-9]*")


def _compare_text(left: str, right: str) -> int:
    """Compare two non-digit runs character by character, by the weights of dpkg."""
    for position in range(max(len(left), len(right))):
        left_weight = _order(left[position]) if position < len(left) else 0
        right_weight = _order(right[position]) if position < len(right) else 0
        if left_weight != right_weight:
            return -1 if left_weight < right_weight else 1
    return 0


def _compare_part(left: str, right: str) -> int:
    """Compare an upstream version or a Debian revision as dpkg does: non-digit runs, then numbers, in turn."""
    while left or right:
        left_text, right_text = _leading(NON_DIGITS, left), _leading(NON_DIGITS, right)
        if result := _compare_text(left_text, right_text):
            return result
        left, right = left[len(left_text) :], right[len(right_text) :]
        left_number, right_number = _leading(DIGITS, left), _leading(DIGITS, right)
        if int(left_number or 0) != int(right_number or 0):
            return -1 if int(left_number or 0) < int(right_number or 0) else 1
        left, right = left[len(left_number) :], right[len(right_number) :]
    return 0


def _split(version: str) -> tuple[int, str, str]:
    """The epoch, upstream version and Debian revision of a version."""
    epoch, _, rest = version.rpartition(":") if ":" in version else ("0", "", version)
    upstream, _, revision = rest.rpartition("-") if "-" in rest else (rest, "", "")
    return int(epoch), upstream, revision


def compare_versions(left: str, right: str) -> int:
    """Compare two Debian versions as dpkg --compare-versions does: -1, 0 or 1."""
    left_epoch, left_upstream, left_revision = _split(left)
    right_epoch, right_upstream, right_revision = _split(right)
    if left_epoch != right_epoch:
        return -1 if left_epoch < right_epoch else 1
    return _compare_part(left_upstream, right_upstream) or _compare_part(left_revision, right_revision)


def newest_in_suite(versions: Iterable[dict], suite: str = SUITE) -> str | None:
    """The newest version in the suite or one of its update suites, such as trixie-proposed-updates."""
    candidates = [v["version"] for v in versions if any(s == suite or s.startswith(suite + "-") for s in v.get("suites", []))]
    newest = None
    for candidate in candidates:
        if newest is None or compare_versions(candidate, newest) > 0:
            newest = candidate
    return newest


def _is_transient(error: OSError) -> bool:
    """A later attempt may succeed: the server is overloaded or failing, or the network is."""
    return not isinstance(error, urllib.error.HTTPError) or error.code == HTTPStatus.TOO_MANY_REQUESTS or error.code >= HTTPStatus.INTERNAL_SERVER_ERROR


def fetch_versions(package: str) -> list[dict]:
    """The versions sources.debian.org knows of a source package, asked again after a transient error."""
    for delay in RETRY_DELAYS:
        try:
            return _request_versions(package)
        except OSError as error:
            if not _is_transient(error):
                raise
            print(f"{package}: {error}, next attempt in {delay} s", file=sys.stderr)
        time.sleep(delay)
    return _request_versions(package)


def _request_versions(package: str) -> list[dict]:
    """The versions sources.debian.org knows of a source package, with their suites, in one request."""
    url = SOURCES_API.format(package=urllib.parse.quote(package))
    request = urllib.request.Request(url, headers={"User-Agent": "weasyprint-service-check"})  # noqa: S310 - a fixed https URL
    try:
        with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310 - a fixed https URL
            return json.load(response).get("versions", [])
    except http.client.HTTPException as error:  # an answer cut off in its middle, which is no OSError
        raise ConnectionError(f"{type(error).__name__}: {error}") from error


def check(sources: Iterable[Source], fetch: Callable[[str], list[dict]] | None = None) -> list[Result]:
    """Check each source against Debian 13, asking sources.debian.org unless another fetch is given."""
    fetch = fetch or fetch_versions
    results = []
    for source in sources:
        try:
            newest = newest_in_suite(fetch(source.package))
        except (OSError, ValueError) as error:
            results.append(Result(source, error=f"{type(error).__name__}: {error}"))
            continue
        results.append(Result(source, newest=newest, error=None if newest else f"no version in {SUITE}"))
    return results


def report(results: Iterable[Result]) -> tuple[str, bool]:
    """A Markdown table of the results, and whether all of them pass."""
    lines = ["| Source | Dockerfile | Debian 13 | State |", "|---|---|---|---|"]
    passed = True
    for result in results:
        if result.error:
            state, passed = f"error: {result.error}", False
        elif result.outdated:
            state, passed = "newer in Debian", False
        else:
            state = "current"
        lines.append(f"| {result.source.package} | {result.source.version} | {result.newest or '-'} | {state} |")
    return "\n".join(lines), passed


def main(argv: list[str] | None = None) -> int:
    """Check the Dockerfile and print the table."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dockerfile", type=Path, default=Path("Dockerfile"))
    arguments = parser.parse_args(argv)
    sources = sources_of(arguments.dockerfile.read_text(encoding="utf-8"))
    if not sources:
        print(f"No Debian source in {arguments.dockerfile}", file=sys.stderr)
        return 1
    table, passed = report(check(sources))
    print(table)
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
