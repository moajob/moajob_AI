"""파일 글 뽑기(F-01), GitHub README(F-05), 희망 기업 우선 추천(F-07 연계) 테스트. 네트워크·API 키 없이 돕니다."""
import base64
import io
import json
import os
import struct
import sys
import zipfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest  # noqa: E402

import lambda_function  # noqa: E402
from moajob_ai import extract, github, portfolio, recommend  # noqa: E402


def make_pdf(text):
    """글자가 들어 있는 한 쪽짜리 PDF를 손으로 만듭니다."""
    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
         b"/Resources << /Font << /F1 5 0 R >> >> >>"),
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out, offsets = io.BytesIO(), []
    out.write(b"%PDF-1.4\n")
    for i, body in enumerate(objs, 1):
        offsets.append(out.tell())
        out.write(b"%d 0 obj\n" % i + body + b"\nendobj\n")
    xref = out.tell()
    out.write(b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1))
    for off in offsets:
        out.write(b"%010d 00000 n \n" % off)
    out.write(b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref))
    return out.getvalue()


def make_docx(paragraphs):
    w = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    body = "".join(f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in paragraphs)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml", f'<w:document xmlns:w="{w}"><w:body>{body}</w:body></w:document>')
    return buf.getvalue()


def test_extract_pdf_docx_txt():
    r = extract.extract_text("resume.pdf", make_pdf("Python Backend Developer"))
    assert r["type"] == "pdf" and "Python Backend Developer" in r["text"]

    r = extract.extract_text("이력서.docx", make_docx(["김모아", "기술: Python, AWS"]))
    assert r["type"] == "docx" and r["text"] == "김모아\n기술: Python, AWS"

    r = extract.extract_text("readme.md", "# 프로젝트\n\n\n\n설명".encode())
    assert r == {"filename": "readme.md", "type": "text", "text": "# 프로젝트\n\n설명", "chars": 10, "truncated": False}


def test_extract_rejects_bad_files():
    with pytest.raises(ValueError, match="지원하지 않는"):
        extract.extract_text("a.png", b"\x89PNG....")
    with pytest.raises(ValueError, match="빈 파일"):
        extract.extract_text("a.pdf", b"")
    with pytest.raises(ValueError, match="10MB"):
        extract.extract_text("a.txt", b"x" * (extract.MAX_BYTES + 1))
    with pytest.raises(ValueError, match="읽지 못했"):
        extract.extract_text("a.pdf", b"%PDF-broken")


def test_hwp_paragraph_skips_control_chars():
    # '가' + 확장 제어문자(코드 2, 8글자) + '나' + 탭(인라인, 8글자) + 'A' + 문단 끝(13)
    chunk = (
        "가".encode("utf-16-le")
        + struct.pack("<H", 2) + b"\x00" * 14
        + "나".encode("utf-16-le")
        + struct.pack("<H", 9) + b"\x00" * 14
        + b"A\x00" + struct.pack("<H", 13)
    )
    assert extract._hwp_para(chunk) == "가나\tA"


def test_lambda_extract_route():
    body = {"filename": "r.txt", "fileBase64": base64.b64encode("이력서 내용".encode()).decode()}
    res = lambda_function.lambda_handler({"rawPath": "/ai/extract-text", "body": json.dumps(body)}, None)
    assert res["statusCode"] == 200 and json.loads(res["body"])["text"] == "이력서 내용"

    bad = {"filename": "r.txt", "fileBase64": "@@@"}
    res = lambda_function.lambda_handler({"rawPath": "/ai/extract-text", "body": json.dumps(bad)}, None)
    assert res["statusCode"] == 400


def test_github_url_parsing():
    assert github.parse_repo("https://github.com/moajob/moajob_AI") == ("moajob", "moajob_AI")
    assert github.parse_repo("https://github.com/moajob/moajob_AI.git") == ("moajob", "moajob_AI")
    assert github.parse_repo("https://github.com/moajob/moajob_AI/tree/main/docs") == ("moajob", "moajob_AI")
    assert github.parse_repo("https://github.com/hangyeol") == ("hangyeol", "hangyeol")
    for bad in ("https://evil.com/a/b", "file:///etc/passwd", "https://github.com/", "https://github.com/a/b%2F..",
                "https://github.com.evil.com/a/b"):
        with pytest.raises(ValueError):
            github.parse_repo(bad)


def test_portfolio_reads_github_readme(monkeypatch):
    seen = {}
    monkeypatch.setattr(portfolio, "fetch_readme", lambda url: {"repo": "moajob/moajob_AI", "text": "# README 본문"})

    def fake_ask(system, user, schema, **kw):
        seen["user"] = user
        return {"scores": {k: {"score": 9, "evidence": ""} for k in portfolio.CRITERIA},
                "strengths": [], "improvements": [], "suggestions": []}

    monkeypatch.setattr(portfolio.llm, "ask_json", fake_ask)
    result = portfolio.review_portfolio(portfolio_url="https://github.com/moajob/moajob_AI")
    assert "# README 본문" in seen["user"]
    assert result["source"] == "moajob/moajob_AI"
    assert all(v["score"] == 5 for v in result["scores"].values())

    with pytest.raises(ValueError):
        portfolio.review_portfolio("")


def test_recommend_puts_wish_companies_first():
    base = {"title": "백엔드 개발자", "experience": "신입", "location": "서울", "keywords": "Python"}
    jobs = [
        dict(base, id="a", company="다른회사", keywords="Python,AWS,Docker"),
        dict(base, id="b", company="(주)당근마켓", keywords="Python,AWS,Docker,Kotlin"),
    ]
    profile = {"skills": ["Python", "AWS"], "years": 0, "wish_companies": ["당근"]}
    result = recommend.recommend(profile, jobs, now=0)
    assert [j["id"] for j in result] == ["b", "a"]
    assert result[0]["wishCompany"] is True and result[1]["wishCompany"] is False
    # 화면에 보이는 적합도는 그대로
    assert result[0]["score"] < result[1]["score"]

    no_wish = recommend.recommend({"skills": ["Python", "AWS"], "years": 0}, jobs, now=0)
    assert [j["id"] for j in no_wish] == ["a", "b"]
