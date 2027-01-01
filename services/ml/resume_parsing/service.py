import asyncio
import re
import sys
from io import BytesIO

from packages.contracts.resumes import ParsedResume


class InvalidPDF(ValueError):
    pass


def extract_text(content: bytes) -> str:
    from pypdf import PdfReader

    reader = PdfReader(BytesIO(content))
    if reader.is_encrypted:
        raise InvalidPDF
    text = "\n".join(page.extract_text() for page in reader.pages)
    text = text.replace("\x00", "").strip()
    if not text:
        raise InvalidPDF
    return text


def describe(resume_id: str, text: str) -> ParsedResume:
    lines = [line.strip() for line in text.splitlines() if line.strip()]

    def find_label(pattern):
        for index, line in enumerate(lines):
            match = re.fullmatch(pattern + r"\s*(?:[:—–-]\s*(.+))?", line, re.I)
            if match:
                value = match[1]
                if not value and index + 1 < len(lines):
                    value = lines[index + 1]
                if value:
                    return value[:500]
        return None

    title = find_label(
        r"(?:желаемая должность(?: и зарплата)?|позиция|target position|job title)"
    )
    position = find_label(
        r"(?:последняя должность|должность|last position|current position)"
    )
    if not position:
        # In hh exports the role typically follows the dates and company name.
        for i, line in enumerate(lines):
            if re.match(r"^(опыт работы|experience|work experience)\b", line, re.I):
                position = next(
                    (
                        s[:500]
                        for s in lines[i + 1 : i + 10]
                        if len(s) < 100
                        and re.search(
                            r"\b(?:разработчик|инженер|аналитик|тестировщик|дизайнер|developer|engineer|analyst|manager)\b",
                            s,
                            re.I,
                        )
                    ),
                    None,
                )
                break
    return ParsedResume(
        resume_id=resume_id,
        text=text,
        title=title or position or "Резюме",
        last_position_title=position,
    )


async def parse(resume_id: str, content: bytes) -> ParsedResume:
    if not content.startswith(b"%PDF-"):
        raise InvalidPDF
    # Keep decompression and malformed PDF failures outside the HTTP process.
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "services.ml.resume_parsing.service",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        try:
            async with asyncio.timeout(30):
                output, _ = await process.communicate(content)
        except TimeoutError as error:
            raise InvalidPDF from error
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
    if process.returncode == 2 or process.returncode < 0:
        raise InvalidPDF
    if process.returncode:
        raise RuntimeError("Resume parser unavailable")
    return describe(resume_id, output.decode("utf-8"))


if __name__ == "__main__":
    import resource

    resource.setrlimit(resource.RLIMIT_AS, (512 * 1024**2, 512 * 1024**2))
    resource.setrlimit(resource.RLIMIT_CPU, (20, 20))
    try:
        sys.stdout.buffer.write(extract_text(sys.stdin.buffer.read()).encode("utf-8"))
    except ImportError:
        raise
    except Exception:
        sys.exit(2)
