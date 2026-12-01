# -*- coding: utf-8 -*-
"""
file_categories.py — JDrop（原局域网传输助手）V4.7.2 统一文件分类字典

依据开发规范第 4.1 节与 docs/模块接口契约.md 第 2 节实现。
十类 + folder + other，顺序固定；扩展名大小写不敏感；复合后缀（tar.gz）优先；
目录优先于后缀；未知格式与无扩展名归入 other。

本模块只提供展示标签分类，不做内容真实性或安全认证，不自动执行/解压/打开文件。

版本：V4.2.1
署名：小囧同学
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

# ---------------------------------------------------------------------------
# 类别定义（顺序固定，与契约 §2 一致）
# ---------------------------------------------------------------------------

CATEGORY_IDS: tuple[str, ...] = (
    "video",
    "image",
    "audio",
    "project",
    "document",
    "subtitle",
    "spreadsheet",
    "archive",
    "folder",
    "other",
)

CATEGORY_NAMES: dict[str, str] = {
    "video": "视频",
    "image": "图片",
    "audio": "音频",
    "project": "工程文件",
    "document": "文档",
    "subtitle": "字幕",
    "spreadsheet": "表格",
    "archive": "压缩包",
    "folder": "文件夹",
    "other": "其他",
}

# 复合后缀：整体命中优先于单后缀解析（键为小写、无点）
COMPOUND_SUFFIXES: tuple[str, ...] = ("tar.gz",)

# 规范第 4.1 节扩展名示例逐字录入（小写、无点）。
_EXTENSION_LISTS: dict[str, tuple[str, ...]] = {
    "video": (
        "mp4", "mov", "avi", "mkv", "mxf", "m4v",
        "webm", "mts", "m2ts", "wmv",
    ),
    "image": (
        "jpg", "jpeg", "png", "webp", "heic", "heif",
        "tif", "tiff", "bmp", "gif", "svg", "dng",
        "cr2", "nef", "arw",
    ),
    "audio": (
        "mp3", "wav", "aac", "flac", "m4a", "ogg",
        "aiff", "wma",
    ),
    "project": (
        "prproj", "aep", "aepx", "drp", "dra", "blend",
        "psd", "psb", "ai", "fcpxml", "capcut",
    ),
    "document": (
        "doc", "docx", "pdf", "txt", "md", "rtf",
        "ppt", "pptx", "odt",
    ),
    "subtitle": (
        "srt", "ass", "ssa", "vtt", "sbv",
    ),
    "spreadsheet": (
        "xlsx", "xls", "csv", "tsv", "ods",
    ),
    "archive": (
        "zip", "rar", "7z", "tar", "gz", "bz2", "xz",
        "tar.gz",
    ),
}

EXTENSION_MAP: dict[str, str] = {}
for _cat, _exts in _EXTENSION_LISTS.items():
    for _ext in _exts:
        EXTENSION_MAP[_ext.lower()] = _cat

del _cat, _exts, _ext


# ---------------------------------------------------------------------------
# 扩展名解析
# ---------------------------------------------------------------------------

def _basename(name: str) -> str:
    """取文件名部分（兼容传入完整路径），去除尾部分隔符。"""
    if name is None:
        return ""
    text = str(name).replace("\\", "/").rstrip("/")
    return os.path.basename(text) if text else ""


def ext_of(name: str) -> str:
    """
    返回小写、无点扩展名；复合后缀优先。

    规则：
    - ``"archive.tar.gz"`` -> ``"tar.gz"``
    - ``"video.MP4"``       -> ``"mp4"``
    - ``"no_ext"``          -> ``""``
    - 以点开头的隐藏文件（如 ``.gitignore``）视为无扩展名。
    """
    base = _basename(name)
    if not base:
        return ""
    lowered = base.lower()

    # 复合后缀整体优先
    for compound in COMPOUND_SUFFIXES:
        if lowered.endswith("." + compound):
            return compound

    # 单后缀：os.path.splitext 取最后一个点之后的部分
    _, ext = os.path.splitext(lowered)
    if not ext:
        return ""
    ext = ext[1:]  # 去掉前导点
    if not ext:
        return ""
    # 形如 ".bashrc"：splitext 返回 ".bashrc"，basename 无有效后缀
    if base.startswith(".") and "." not in base[1:]:
        return ""
    return ext


# ---------------------------------------------------------------------------
# 分类入口
# ---------------------------------------------------------------------------

def classify(name: str, is_dir: bool = False) -> str:
    """
    按文件名分类。

    :param name: 文件名（可含路径）
    :param is_dir: 调用方已知为目录时传 True；目录永远归 ``folder``。
    :return: 类别 ID（见 CATEGORY_IDS）。
    """
    if is_dir:
        return "folder"
    ext = ext_of(name)
    if not ext:
        return "other"
    return EXTENSION_MAP.get(ext, "other")


def classify_path(path) -> str:
    """
    按路径分类：目录优先于后缀；路径不存在时退化为仅按名称判断，不抛异常。
    """
    if path is None or not str(path).strip():
        return "other"
    try:
        p = Path(path)
        if p.exists():
            if p.is_dir():
                return "folder"
            return classify(p.name, is_dir=False)
    except (OSError, ValueError, TypeError):
        pass
    return classify(str(path) if path is not None else "")


def backfill_category(name: str, is_dir: bool = False) -> str:
    """
    旧记录补算分类：不要求文件仍存在，只依据原文件名（与 classify 同规则）。
    """
    return classify(name, is_dir=is_dir)


# ---------------------------------------------------------------------------
# 辅助查询
# ---------------------------------------------------------------------------

def category_name(category_id: str) -> str:
    """返回类别中文名称；未知 ID 回退「其他」。"""
    return CATEGORY_NAMES.get(category_id, "其他")


def all_extensions_for(category_id: Optional[str] = None) -> dict[str, tuple[str, ...]]:
    """调试/测试用：返回类别 -> 扩展名元组的只读映射。"""
    if category_id is not None:
        return {category_id: _EXTENSION_LISTS.get(category_id, ())}
    return dict(_EXTENSION_LISTS)
