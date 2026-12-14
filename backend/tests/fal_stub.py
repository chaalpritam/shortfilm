"""A stand-in for fal's client: records requests and hands back local files."""

import shutil
from pathlib import Path

from shortfilm.providers.fal import FalSession


class Refusal(Exception):
    status_code = 422
    error_type = None

    def __init__(self):
        self.message = [{"type": "content_policy_violation", "msg": "flagged", "loc": ["body"]}]
        super().__init__("flagged")


class Handle:
    def __init__(self, result):
        self.result = result
        self.cancelled = False

    async def iter_events(self, interval=None):
        yield "done"

    async def get(self):
        if isinstance(self.result, Exception):
            raise self.result
        return self.result

    async def cancel(self):
        self.cancelled = True


class FalStub:
    """``answer(endpoint, arguments)`` returns the result dict, or an exception to raise."""

    def __init__(self, answer):
        self.answer = answer
        self.calls: list[tuple[str, dict]] = []
        self.uploads: list[Path] = []

    async def upload_file(self, path, lifecycle=None):
        assert lifecycle.expires_in == "1d"  # the user's pictures don't stay up for good
        assert Path(path).exists()
        self.uploads.append(Path(path))
        return f"https://fal.test/{Path(path).name}"

    async def submit(self, endpoint, arguments):
        self.calls.append((endpoint, arguments))
        return Handle(self.answer(endpoint, arguments))

    def session(self, _secrets):
        async def download(url, out):
            shutil.copyfile(url.removeprefix("file://"), out)

        return FalSession("k", client=self, download=download)


def video(path: Path) -> dict:
    return {"video": {"url": f"file://{path}", "content_type": "video/mp4"}, "seed": 5}
