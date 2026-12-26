import pytest

from scripts.check_logs import flagged_lines

pytestmark = pytest.mark.unit


def test_log_scanner_detects_sensitive_values_without_treating_event_names_as_content():
    logs = "\n".join((
        "operation=ingest_failed stage=prepare", "value=CANARY%2DHR%2D7731",
        "phrase=Canary Exec, two two eight six", "secret=fixture-credential",
        "token=eyJabcdefghijk.eyJabcdefghijklmn.validlongsignature",
    ))
    assert flagged_lines(logs, {"fixture-credential", ""}) == 4
    assert flagged_lines("vector_search_failed", {""}) == 0
