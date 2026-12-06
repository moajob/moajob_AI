"""F-01 이력서·포트폴리오 파일에서 텍스트 뽑기.

기획안 F-01의 "이력서 파일에서 텍스트 추출"을 맡습니다. 뽑은 텍스트를 /ai/resume, /ai/portfolio,
/ai/company 의 resumeText·portfolioText 로 그대로 넘기면 됩니다.

지원 형식: PDF, Word(.docx), 한글(.hwp, 5.0), 텍스트(.txt, .md)
- 스캔한 PDF처럼 글자가 이미지인 파일은 텍스트가 없어 ValueError 를 냅니다 (OCR은 하지 않음).
- .doc(옛 Word), .hwpx 는 지원하지 않습니다. 사용자에게 PDF로 저장해 올려 달라고 안내하면 됩니다.
"""
import io
import re
import struct
import zipfile
import zlib
from xml.etree import ElementTree

MAX_BYTES = 10 * 1024 * 1024  # 10MB
MAX_CHARS = 30000  # LLM에 넘길 만큼만. 이력서·포트폴리오는 보통 이보다 훨씬 짧습니다.

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _kind(filename, data):
    """확장자보다 파일 앞부분(매직 넘버)을 먼저 봅니다."""
    if data[:5] == b"%PDF-":
        return "pdf"
    if data[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":  # OLE: hwp 또는 옛 doc
        return "hwp" if filename.lower().endswith(".hwp") else "ole"
    if data[:2] == b"PK":
        return "docx" if filename.lower().endswith(".docx") else "zip"
    if filename.lower().endswith((".txt", ".md")):
        return "text"
    return "unknown"


def _pdf(data):
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    if reader.is_encrypted:
        try:
            reader.decrypt("")
        except Exception:
            raise ValueError("암호가 걸린 PDF는 읽을 수 없습니다. 암호를 풀고 다시 올려 주세요.")
    return "\n".join((page.extract_text() or "") for page in reader.pages)


def _docx(data):
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        root = ElementTree.fromstring(z.read("word/document.xml"))
    lines = []
    for para in root.iter(_W + "p"):
        parts = []
        for node in para.iter():
            if node.tag == _W + "t" and node.text:
                parts.append(node.text)
            elif node.tag == _W + "tab":
                parts.append("\t")
        lines.append("".join(parts))
    return "\n".join(lines)


def _hwp(data):
    """HWP 5.0: BodyText/Section* 스트림의 문단 텍스트 레코드(tag 67)를 읽습니다."""
    import olefile

    ole = olefile.OleFileIO(io.BytesIO(data))
    header = ole.openstream("FileHeader").read()
    flags = struct.unpack("<I", header[36:40])[0]
    if flags & 0x02:
        raise ValueError("암호가 걸린 한글 파일은 읽을 수 없습니다. 암호를 풀거나 PDF로 저장해 올려 주세요.")
    compressed = bool(flags & 0x01)
    sections = sorted(
        (e for e in ole.listdir() if e[0] == "BodyText" and e[1].startswith("Section")),
        key=lambda e: int(e[1][len("Section"):] or 0),
    )
    lines = []
    for entry in sections:
        raw = ole.openstream(entry).read()
        if compressed:
            raw = zlib.decompress(raw, -15)
        i = 0
        while i + 4 <= len(raw):
            head = struct.unpack("<I", raw[i:i + 4])[0]
            tag, size = head & 0x3FF, (head >> 20) & 0xFFF
            i += 4
            if size == 0xFFF:
                size = struct.unpack("<I", raw[i:i + 4])[0]
                i += 4
            if tag == 67:  # HWPTAG_PARA_TEXT
                lines.append(_hwp_para(raw[i:i + size]))
            i += size
    return "\n".join(lines)


def _hwp_para(chunk):
    """문단 텍스트(UTF-16LE). 제어 문자는 길이에 맞게 건너뜁니다."""
    out = []
    i = 0
    while i + 2 <= len(chunk):
        code = struct.unpack("<H", chunk[i:i + 2])[0]
        if code < 32:
            if code in (0, 10, 13, 24, 25, 26, 27, 28, 29, 30, 31):
                i += 2  # 한 글자짜리 제어 문자
            else:
                i += 16  # 인라인·확장 제어 문자 (8글자)
            if code == 9:
                out.append("\t")
            continue
        out.append(chr(code))
        i += 2
    return "".join(out)


def _clean(text):
    text = text.replace("\x00", "").replace("\r", "\n")
    text = re.sub(r"[ \t]+\n", "\n", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def extract_text(filename, data):
    """파일 이름과 내용(bytes)을 받아 {"filename", "type", "text", "chars", "truncated"}를 돌려줍니다."""
    filename = filename or ""
    if not data:
        raise ValueError("빈 파일입니다.")
    if len(data) > MAX_BYTES:
        raise ValueError("파일이 너무 큽니다. 10MB 이하로 올려 주세요.")

    kind = _kind(filename, data)
    try:
        if kind == "pdf":
            text = _pdf(data)
        elif kind == "docx":
            text = _docx(data)
        elif kind == "hwp":
            text = _hwp(data)
        elif kind == "text":
            text = data.decode("utf-8-sig", errors="replace")
        else:
            raise ValueError("지원하지 않는 파일 형식입니다. PDF, Word(.docx), 한글(.hwp), 텍스트 파일만 올릴 수 있습니다.")
    except ValueError:
        raise
    except Exception:
        raise ValueError("파일을 읽지 못했습니다. 파일이 손상되지 않았는지 확인하거나 PDF로 저장해 올려 주세요.")

    text = _clean(text)
    if not text:
        raise ValueError("파일에서 글자를 찾지 못했습니다. 스캔한 이미지 PDF라면 글자를 복사할 수 있는 PDF로 다시 저장해 주세요.")
    return {
        "filename": filename,
        "type": kind,
        "text": text[:MAX_CHARS],
        "chars": min(len(text), MAX_CHARS),
        "truncated": len(text) > MAX_CHARS,
    }
