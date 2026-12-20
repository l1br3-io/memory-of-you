"""The built web page: mounted at `/` when its directory is there as the app is built, so one process and one port serve the whole product."""

from pathlib import Path

from fastapi import FastAPI

BUILD_COMMAND = "just web-build"


def mount_built_page(app: FastAPI, directory: Path | None) -> bool:
    """Mount what `directory` holds at `/`, under the API routes; say whether a page is served.

    Nothing is mounted for `None`, or for a directory that is not there: `/`
    then gets the API's own 404, in the envelope.
    """
    if directory is None or not directory.is_dir():
        return False
    # No fallback. With the framework's "auto", a browser's request for a
    # path that does not exist would be answered from the build, with its
    # 404.html or its index.html, where the contract has the envelope.
    # The directory was seen a moment ago and is not looked for again: one
    # that disappears later leaves `/` answering the 404 envelope.
    app.frontend("/", directory=directory, fallback=None, check_dir=False)
    return True
