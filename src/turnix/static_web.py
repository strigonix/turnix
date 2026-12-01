"""Serve Vite builds with precompressed HTTP representations."""

import re
import stat
from mimetypes import guess_file_type
from os import PathLike, stat_result
from pathlib import Path

from starlette.datastructures import Headers
from starlette.exceptions import HTTPException
from starlette.responses import FileResponse, Response
from starlette.staticfiles import NotModifiedResponse, StaticFiles
from starlette.types import Scope

VARIANTS = {"br": ".br", "gzip": ".gz"}
COMPRESSIBLE = frozenset({".html", ".js", ".css", ".svg"})
FINGERPRINT = re.compile(r"-[A-Za-z0-9_-]{8}\.[^.]+$")


def encoding_weights(value: str) -> dict[str, float]:
    """Read the qualities of supported HTTP content encodings."""
    weights: dict[str, float] = {}
    for entry in value.lower().split(","):
        coding, _, parameter = entry.strip().partition(";")
        coding = coding.strip()
        if coding not in {*VARIANTS, "*", "identity"}:
            continue
        key, _, quality = parameter.strip().partition("=")
        try:
            weight = float(quality) if key.strip() == "q" else float(not parameter)
        except ValueError:
            weight = 0
        weights[coding] = weight if 0 <= weight <= 1 else 0
    return weights


class StaticWeb(StaticFiles):
    """Serve the web build with encoding negotiation and deployment-aware caching."""

    def __init__(self, directory: Path) -> None:
        self.root = directory.resolve()
        super().__init__(directory=self.root, html=True)

    async def get_response(self, path: str, scope: Scope) -> Response:
        """Expose the original URLs for both compressed and uncompressed responses."""
        if path.endswith(tuple(VARIANTS.values())):
            raise HTTPException(404)
        return await super().get_response(path, scope)

    def file_response(
        self,
        full_path: str | PathLike[str],
        stat_result: stat_result,
        scope: Scope,
        status_code: int = 200,
    ) -> Response:
        """Select a representation before constructing the response and its validators."""
        original = Path(full_path)
        relative = original.relative_to(self.root)
        request = Headers(scope=scope)
        cache = "no-cache"
        if relative.parts[0] == "assets" and FINGERPRINT.search(original.name):
            cache = "public, max-age=31536000, immutable"
        headers = {"Cache-Control": cache}
        encoding = "identity"

        if original.suffix in COMPRESSIBLE:
            headers["Vary"] = "Accept-Encoding"
            weights = encoding_weights(",".join(request.getlist("accept-encoding")))
            wildcard = weights.get("*", 0)
            identity = weights.get("identity", 0 if weights.get("*") == 0 else 1)

            def weight(coding: str) -> float:
                return weights.get(coding, wildcard)

            for candidate in sorted(VARIANTS, key=weight, reverse=True):
                quality = weight(candidate)
                if quality == 0 or quality < weights.get("identity", 0):
                    break
                path, info = self.lookup_path(str(relative) + VARIANTS[candidate])
                if info is not None and stat.S_ISREG(info.st_mode):
                    full_path, stat_result, encoding = path, info, candidate
                    headers["Content-Encoding"] = encoding
                    break
            if encoding == "identity" and identity == 0:
                return Response(status_code=406, headers={"Vary": "Accept-Encoding"})

        response = FileResponse(
            full_path,
            status_code=status_code,
            stat_result=stat_result,
            media_type=guess_file_type(original)[0],
            headers=headers,
        )
        if encoding != "identity":
            response.headers["etag"] = response.headers["etag"].removesuffix('"') + f'-{encoding}"'
        if self.is_not_modified(response.headers, request):
            return NotModifiedResponse(response.headers)
        return response
