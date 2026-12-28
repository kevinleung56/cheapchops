IMPERVA_TEXT_MARKERS = ("pardon our interruption", "incapsula incident id", "request unsuccessful")


def looks_like_imperva_challenge(body: bytes | str) -> bool:
    text = body.decode("utf-8", errors="ignore") if isinstance(body, bytes) else body
    lowered = text.lower()
    if any(marker in lowered for marker in IMPERVA_TEXT_MARKERS):
        return True
    return "_incapsula_resource" in lowered and "__next_data__" not in lowered
