from __future__ import annotations

from .domain import CodingError


DEFAULT_TEA_HOSTS = ("git.starintel.actor",)
DEFAULT_GH_HOSTS = ("github.com",)
MAX_REMOTES = 16
MAX_REMOTE_LINE_CHARS = 512
MAX_SLUG_CHARS = 256


class HostClassifier:
    def __init__(
        self,
        *,
        tea_hosts: tuple[str, ...] = DEFAULT_TEA_HOSTS,
        gh_hosts: tuple[str, ...] = DEFAULT_GH_HOSTS,
    ) -> None:
        self._tea_hosts = _validated_hosts(tea_hosts, "tea_hosts")
        self._gh_hosts = _validated_hosts(gh_hosts, "gh_hosts")

    def classify(self, url: str) -> str:
        if not isinstance(url, str) or not url.strip():
            return "unclassified"
        host = _host_of(url)
        if host in self._tea_hosts:
            return "tea"
        if host in self._gh_hosts:
            return "gh"
        return "unclassified"

    def classify_remotes(self, remotes_text: str) -> list[dict[str, str]]:
        if not isinstance(remotes_text, str):
            raise CodingError("git remote inventory must be text")
        classified: dict[str, dict[str, str]] = {}
        order: list[str] = []
        for line in remotes_text.splitlines():
            if not line.strip():
                continue
            if len(line) > MAX_REMOTE_LINE_CHARS:
                raise CodingError("git remote inventory line exceeds length limit")
            name, url = _parse_remote_line(line)
            host = self.classify(url)
            known = classified.get(name)
            if known is None:
                classified[name] = {"name": name, "url": url, "host": host}
                order.append(name)
            elif known["url"] != url:
                if known["host"] != host:
                    raise CodingError("git remote fetch and push hosts disagree")
                if host == "unclassified":
                    continue
                known["host"] = host
        if len(order) > MAX_REMOTES:
            raise CodingError(f"git remote inventory exceeds remote limit of {MAX_REMOTES}")
        return [classified[name] for name in order]


def repo_slug(url: str) -> str:
    if not isinstance(url, str) or not url.strip():
        raise CodingError("remote URL must be non-empty text")
    candidate = url.strip()
    if "://" in candidate:
        rest = candidate.split("://", 1)[1]
        authority, _, path = rest.partition("/")
        candidate = path
    else:
        candidate = candidate.partition(":")[2]
    candidate = candidate.removesuffix("/")
    candidate = candidate.removesuffix(".git")
    segments = [segment for segment in candidate.split("/") if segment]
    if len(segments) < 2:
        raise CodingError("remote URL does not contain an owner/repository path")
    slug = "/".join(segments[-2:])
    if len(slug) > MAX_SLUG_CHARS or any(character in slug for character in ("\x00", "\n", "\r")):
        raise CodingError("remote URL owner/repository path is malformed")
    return slug


def _validated_hosts(hosts: object, field: str) -> tuple[str, ...]:
    if isinstance(hosts, str) or not isinstance(hosts, tuple):
        raise ValueError(f"{field} must be a tuple of host names")
    for host in hosts:
        if not isinstance(host, str) or not host or host != host.strip():
            raise ValueError(f"{field} entries must be non-empty clean host names")
        if any(character in host for character in ("\x00", "\n", "\r", " ", "/")):
            raise ValueError(f"{field} entries must be plain host names")
    return tuple(host.lower() for host in hosts)


def _parse_remote_line(line: str) -> tuple[str, str]:
    name, separator, rest = line.partition("\t")
    if not separator:
        raise CodingError("git remote inventory returned malformed line")
    url, separator, direction = rest.rpartition(" (")
    if not separator or not direction.endswith(")") or direction[:-1] not in {"fetch", "push"}:
        raise CodingError("git remote inventory returned malformed line")
    if not name.strip() or not url.strip():
        raise CodingError("git remote inventory returned malformed line")
    return name.strip(), url.strip()


def _host_of(url: str) -> str:
    rest = url.strip().lower()
    if "://" in rest:
        rest = rest.split("://", 1)[1]
        authority = rest.split("/", 1)[0]
    else:
        authority = rest.split(":", 1)[0]
    authority = authority.split("@")[-1]
    host = authority.split(":")[0].strip()
    return host
