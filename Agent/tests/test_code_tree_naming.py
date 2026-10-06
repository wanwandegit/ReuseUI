"""Regression tests for code-tree output file-name sanitization."""

from Agent.generation.code_tree import _file_path, _to_pascal


def test_to_pascal_removes_previewer_forbidden_punctuation():
    assert _to_pascal("Add Teammates: Empty") == "AddTeammatesEmpty"
    assert _file_path("Add Teammates: Empty", "page") == (
        "entry/src/main/ets/pages/AddTeammatesEmpty.ets"
    )


def test_to_pascal_treats_all_non_ascii_alnum_as_separators():
    assert _to_pascal("Trip:Picker@Dialog#1") == "TripPickerDialog1"
    assert _to_pascal("---") == "UnknownComponent"
