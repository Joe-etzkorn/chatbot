import re

import autotyper


def test_version_is_semantic() -> None:
    assert re.fullmatch(r"\d+\.\d+\.\d+", autotyper.__version__)
