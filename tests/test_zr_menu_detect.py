#!/usr/bin/env python3
"""Unit tests for P6 PPM pixel stats and Nikon menu highlight detection."""
from __future__ import annotations

from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.zr_mcu_peer import _analyze_ppm_pixels, _detect_menu_highlight


def _write_solid_ppm(path: Path, rgb: tuple[int, int, int] = (0, 0, 0), edits: list[tuple[int, int, tuple[int, int, int]]] | None = None) -> Path:
    buf = bytearray(bytes(rgb) * (1280 * 800))
    for x, y, col in edits or []:
        off = (y * 1280 + x) * 3
        buf[off : off + 3] = bytes(col)
    path.write_bytes(b"P6\n1280 800\n255\n" + bytes(buf))
    return path


def test_analyze_ppm_pixels_all_black(tmp_path: Path) -> None:
    p = _write_solid_ppm(tmp_path / "black.ppm")
    stats = _analyze_ppm_pixels(p)
    assert stats["width"] == 1280
    assert stats["height"] == 800
    assert stats["nonzero_bytes"] == 0
    assert stats["bright_edge_pixels"] == 0
    assert stats["dark_edge_pixels"] == 256000
    assert stats["visible_ui_ready"] is False
    assert _detect_menu_highlight(p) == {"active_tab": None, "active_row": None}


def test_analyze_ppm_pixels_visible_ui_ready(tmp_path: Path) -> None:
    edits = [(x, 10, (240, 240, 240)) for x in range(300)]
    p = _write_solid_ppm(tmp_path / "hud.ppm", (0, 0, 0), edits)
    stats = _analyze_ppm_pixels(p)
    assert stats["nonzero_bytes"] == 300 * 3
    assert stats["bright_edge_pixels"] == 300
    assert stats["dark_edge_pixels"] == 256000 - 300
    assert stats["visible_ui_ready"] is True


def test_detect_menu_highlight_tab4(tmp_path: Path) -> None:
    y = 60 + 112 * 4
    edits = [(x, y, (246, 215, 80)) for x in range(52, 68, 2)]
    p = _write_solid_ppm(tmp_path / "tab4.ppm", (0, 0, 0), edits)
    assert _detect_menu_highlight(p) == {"active_tab": 4, "active_row": None}


def test_detect_menu_highlight_row6(tmp_path: Path) -> None:
    y = 144 + 96 * 6
    edits = [(x, y, (147, 128, 45)) for x in range(1170, 1190, 2)]
    p = _write_solid_ppm(tmp_path / "row6.ppm", (0, 0, 0), edits)
    assert _detect_menu_highlight(p) == {"active_tab": None, "active_row": 6}
