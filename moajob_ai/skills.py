"""F-02 공고 분석: 공고 제목·키워드에서 기술 스택을 뽑아 정규화합니다.

LLM을 쓰지 않는 규칙 기반이라 매일 배치로 수천 건을 돌려도 비용이 들지 않습니다.
공고 항목의 title, keywords, description, requirements, preferred 필드를 봅니다.
(크롤링 본문을 LLM으로 정리하는 부분은 analyze.py)
"""
import re

# 표준 이름 -> 공고·이력서에 나오는 다른 표기들 (소문자로 비교)
SKILL_ALIASES = {
    "Python": ["python", "파이썬"],
    "Java": ["java", "자바"],
    "JavaScript": ["javascript", "js", "자바스크립트"],
    "TypeScript": ["typescript", "ts", "타입스크립트"],
    "Kotlin": ["kotlin", "코틀린"],
    "Swift": ["swift", "스위프트"],
    "Go": ["go", "golang"],
    "C++": ["c++", "cpp"],
    "C#": ["c#", "csharp"],
    "SQL": ["sql"],
    "Spring": ["spring", "spring boot", "springboot", "스프링"],
    "Django": ["django", "장고"],
    "FastAPI": ["fastapi"],
    "Flask": ["flask"],
    "Node.js": ["node.js", "nodejs", "node"],
    "NestJS": ["nestjs", "nest.js"],
    "React": ["react", "react.js", "reactjs", "리액트"],
    "Vue": ["vue", "vue.js", "vuejs"],
    "Next.js": ["next.js", "nextjs"],
    "Android": ["android", "안드로이드"],
    "iOS": ["ios"],
    "Flutter": ["flutter", "플러터"],
    "MySQL": ["mysql"],
    "PostgreSQL": ["postgresql", "postgres"],
    "MongoDB": ["mongodb", "mongo"],
    "Redis": ["redis"],
    "AWS": ["aws", "amazon web services"],
    "Docker": ["docker", "도커"],
    "Kubernetes": ["kubernetes", "k8s", "쿠버네티스"],
    "Git": ["git", "github", "gitlab"],
    "Linux": ["linux", "리눅스"],
    "PyTorch": ["pytorch", "파이토치"],
    "TensorFlow": ["tensorflow", "텐서플로우"],
    "Spark": ["spark", "pyspark"],
    "Airflow": ["airflow"],
    "MLOps": ["mlops"],
    "LLM": ["llm"],
}

_LOOKUP = {alias: name for name, aliases in SKILL_ALIASES.items() for alias in aliases}
# 긴 표기부터 찾아야 "spring boot"가 "spring"보다 먼저 잡힙니다.
# 뒤쪽은 한글을 허용해 "PyTorch로", "파이썬을" 같은 조사 붙은 표기도 잡습니다.
# (그래서 '뷰', '노드'처럼 다른 낱말 속에 흔한 짧은 한글 표기는 사전에서 뺐습니다.)
_PATTERN = re.compile(
    r"(?<![a-z0-9가-힣+#.])("
    + "|".join(re.escape(a) for a in sorted(_LOOKUP, key=len, reverse=True))
    + r")(?![a-z0-9+#])"
)


def normalize_skill(raw):
    """한 개의 기술 표기를 표준 이름으로 바꿉니다. 사전에 없으면 원래 표기를 다듬어 돌려줍니다."""
    key = raw.strip().lower()
    return _LOOKUP.get(key, raw.strip())


def extract_skills(text):
    """자유 텍스트에서 사전에 있는 기술만 찾아 표준 이름 목록으로 돌려줍니다(등장 순서, 중복 제거)."""
    found = []
    for match in _PATTERN.finditer((text or "").lower()):
        name = _LOOKUP[match.group(1)]
        if name not in found:
            found.append(name)
    return found


def job_skills(job):
    """공고 하나의 기술 스택. keywords(쉼표 구분)와 제목을 함께 봅니다."""
    skills = []
    for part in (job.get("keywords") or "").split(","):
        part = part.strip()
        if not part:
            continue
        name = normalize_skill(part)
        # 사람인 keyword에는 '백엔드/서버개발' 같은 직무명도 섞여 있어,
        # 사전에 없는 한글 표기는 기술로 보지 않습니다.
        if name == part and re.search(r"[가-힣]", part):
            continue
        if name not in skills:
            skills.append(name)
    # 크롤링한 공고는 keywords 대신 상세 본문(description)과 analyze.py가 뽑은 필드를 가집니다.
    texts = [job.get("title", ""), job.get("description", "")]
    texts += job.get("requirements") or []
    texts += job.get("preferred") or []
    for text in texts:
        for name in extract_skills(text):
            if name not in skills:
                skills.append(name)
    return skills
