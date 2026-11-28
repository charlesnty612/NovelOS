"""F8（2026-11-28）：损坏 manifest 必须精准 fail-closed，不得把同一项目分叉成两份。

此前 ``_prepare_book_dir`` 对解析失败的 ``manifest.json`` 一律 ``continue``（静默跳过）
⇒ 同一项目已有一个健康目录时，仍会按 ``derive_slug`` 再建一个书目录 ⇒ 内容仓分叉。
判别点：**健康目录能匹配就照常复用**；只有「无法证明没有别的目录属于本项目」时才拒绝。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from packages.core.content_sync.paths import Manifest
from packages.core.content_sync.service import ContentSyncService

PROJECT_ID = "prj_f8corrupt"


def _write_manifest(book_dir: Path, project_id: str) -> None:
    book_dir.mkdir(parents=True, exist_ok=True)
    manifest = Manifest(
        project_id=project_id,
        name="合成书",
        slug=book_dir.name,
        genre=None,
        status=None,
        target_words=None,
        synced_at="2026-11-28T00:00:00Z",
        chapter_count=0,
        draft_count=0,
    )
    (book_dir / "manifest.json").write_text(
        json.dumps(manifest.to_dict(), ensure_ascii=False), encoding="utf-8"
    )


def _write_corrupt(book_dir: Path, raw: str = "{not json") -> None:
    book_dir.mkdir(parents=True, exist_ok=True)
    (book_dir / "manifest.json").write_text(raw, encoding="utf-8")


def _prepare(content_dir: Path) -> tuple[Path, Manifest]:
    svc = ContentSyncService(":memory:", content_dir)
    return svc._prepare_book_dir(
        {"project_id": PROJECT_ID, "name": "Synthetic Book A"}, [0]
    )


def test_healthy_dir_wins_over_corrupt_sibling(tmp_path: Path, caplog) -> None:
    """存在健康匹配目录时照常复用；损坏 sibling 只记 WARNING，不阻断。"""
    _write_manifest(tmp_path / "healthy-book", PROJECT_ID)
    _write_corrupt(tmp_path / "broken-book")

    book_dir, _manifest = _prepare(tmp_path)

    assert book_dir.name == "healthy-book"
    assert "broken-book" in caplog.text or "manifest" in caplog.text


def test_corrupt_manifest_without_match_refuses_to_create(tmp_path: Path) -> None:
    """无匹配 + 有损坏 manifest ⇒ 拒绝新建目录（否则可能分叉出第二份）。"""
    _write_corrupt(tmp_path / "broken-book")

    with pytest.raises(ValueError) as err:
        _prepare(tmp_path)
    assert "manifest.json" in str(err.value)
    assert PROJECT_ID in str(err.value)
    # 拒绝要发生在建目录之前：不得留下任何新书目录
    assert sorted(p.name for p in tmp_path.iterdir()) == ["broken-book"]


def test_corrupt_manifest_next_to_other_project_also_refuses(tmp_path: Path) -> None:
    """健康目录属于**别的**项目 ⇒ 不足以证明本项目无归属 ⇒ 同样拒绝。"""
    _write_manifest(tmp_path / "other-book", "prj_other")
    _write_corrupt(tmp_path / "broken-book")

    with pytest.raises(ValueError):
        _prepare(tmp_path)


def test_clean_content_dir_still_creates_unique_slug(tmp_path: Path) -> None:
    """无任何损坏 manifest 时行为不变（新建去重目录）。"""
    (tmp_path / "synthetic-book-a").mkdir()

    book_dir, _manifest = _prepare(tmp_path)
    assert book_dir.name == "synthetic-book-a-2"
