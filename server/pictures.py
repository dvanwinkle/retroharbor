"""Pictures a browser may keep, but has to ask about before each use."""

import hashlib

from fastapi import Request, Response


def picture(req: Request, body: bytes, media_type: str) -> Response:
    """Call this only after checking access: it runs again on every use, so
    signing out or a rule change also hides a picture the browser has kept."""
    tag = f'"{hashlib.sha256(body).hexdigest()}"'
    headers = {"ETag": tag, "Cache-Control": "private, no-cache"}
    # A proxy may send the tag back marked as weak, and there may be several.
    if tag in req.headers.get("if-none-match", ""):
        return Response(status_code=304, headers=headers)
    return Response(body, media_type=media_type, headers=headers)
