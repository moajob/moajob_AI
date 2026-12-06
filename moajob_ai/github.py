"""F-05 포트폴리오 링크 읽기: GitHub 저장소 링크에서 README를 가져옵니다.

  https://github.com/<owner>/<repo>  -> 그 저장소의 README
  https://github.com/<owner>         -> 프로필 README (<owner>/<owner> 저장소)

공개 저장소만 읽습니다. 노션 등 다른 링크는 텍스트로 내보내 portfolioText 로 넘겨 주세요.
요청은 api.github.com 한 곳으로만 보내고, 주소의 owner·repo 이름만 꺼내 씁니다.
"""
import os
import re
import urllib.error
import urllib.request
from urllib.parse import urlparse

MAX_CHARS = 30000
_NAME = re.compile(r"^[A-Za-z0-9_.-]{1,100}$")


def parse_repo(url):
    """GitHub 주소에서 (owner, repo)를 꺼냅니다. GitHub 주소가 아니면 ValueError."""
    parsed = urlparse((url or "").strip())
    if parsed.scheme not in ("http", "https") or parsed.hostname not in ("github.com", "www.github.com"):
        raise ValueError("GitHub 저장소 주소(https://github.com/아이디/저장소)만 읽을 수 있습니다.")
    parts = [p for p in parsed.path.split("/") if p]
    if not parts:
        raise ValueError("GitHub 주소에 아이디나 저장소 이름이 없습니다.")
    owner = parts[0]
    repo = parts[1] if len(parts) > 1 else owner
    repo = repo.removesuffix(".git")
    if not (_NAME.match(owner) and _NAME.match(repo)):
        raise ValueError("GitHub 주소 형식이 올바르지 않습니다.")
    return owner, repo


def fetch_readme(url, timeout=10):
    """공개 저장소의 README 원문을 돌려줍니다. {"repo": "owner/repo", "text": "..."}"""
    owner, repo = parse_repo(url)
    req = urllib.request.Request(
        f"https://api.github.com/repos/{owner}/{repo}/readme",
        headers={"Accept": "application/vnd.github.raw", "User-Agent": "moajob-ai"},
    )
    token = os.environ.get("GITHUB_TOKEN")  # (선택) 시간당 60회 제한을 늘리고 싶을 때
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as res:
            text = res.read(MAX_CHARS * 4).decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise ValueError(f"{owner}/{repo} 저장소나 README를 찾지 못했습니다. 공개 저장소인지 확인해 주세요.")
        raise ValueError(f"GitHub에서 README를 가져오지 못했습니다 (HTTP {e.code}). 잠시 뒤 다시 시도해 주세요.")
    except (urllib.error.URLError, TimeoutError):
        raise ValueError("GitHub에 연결하지 못했습니다. 잠시 뒤 다시 시도해 주세요.")
    text = text.strip()
    if not text:
        raise ValueError(f"{owner}/{repo} 의 README가 비어 있습니다.")
    return {"repo": f"{owner}/{repo}", "text": text[:MAX_CHARS]}
