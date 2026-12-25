from __future__ import annotations

import pytest

from scripts.update_claude_md import BEGIN, END, update, with_section

OTHERS = "# [CCENV MANAGED]\nccenv's rules\n# [/CCENV MANAGED]\n\n# mine\nno final newline"


def test_added_then_replaced_in_place_and_nothing_else_changes(tmp_path) -> None:
    path = tmp_path / "CLAUDE.md"
    path.write_text(OTHERS)
    path.chmod(0o600)
    assert update(path, "first") == "added"
    path.write_text(path.read_text() + "\n# added later by the user\n")
    before, _, rest = path.read_text().partition(BEGIN)
    after = rest.partition(END)[2]
    assert before.startswith(OTHERS)

    assert update(path, "second") == "updated"
    text = path.read_text()
    assert text.partition(BEGIN)[0] == before and text.partition(END)[2] == after
    assert "second" in text and "first" not in text
    assert text.count(BEGIN) == text.count(END) == 1
    assert update(path, "second") == "already up to date"
    assert path.stat().st_mode & 0o777 == 0o600


def test_file_is_created_and_a_symlink_kept(tmp_path) -> None:
    target, link = tmp_path / "dotfiles" / "CLAUDE.md", tmp_path / "CLAUDE.md"
    target.parent.mkdir()
    link.symlink_to(target)
    assert update(link, "text") == "added"
    assert link.is_symlink() and "text" in target.read_text()


@pytest.mark.parametrize("text", [
    f"{BEGIN}\nx\n", f"x\n{END}\n", f"{END}\n{BEGIN}\n", f"{BEGIN}\n{BEGIN}\n{END}\n",
])
def test_damaged_markers_change_nothing(text) -> None:
    with pytest.raises(ValueError):
        with_section(text, "new")


def test_a_mention_of_the_marker_is_not_the_marker() -> None:
    text = f"The section starts with `{BEGIN}`.\n"
    assert with_section(text, "new").startswith(text)
