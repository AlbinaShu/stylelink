from pathlib import Path


def with_russian_search_language(prompt: str, prompt_dir: Path) -> str:
    guidance = (prompt_dir / "ru_search_language.txt").read_text(encoding="utf-8").strip()
    # G06 in the frozen prompt allowed English style labels. The experimental
    # instruction supersedes that sentence, without changing its archived text.
    prompt = prompt.replace("Допустимы общепринятые термины smart casual, business и названия запрошенных брендов. ", "")
    return f"{prompt}\n\n{guidance}"
