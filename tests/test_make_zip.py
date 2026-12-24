"""Danh sách loại trừ khi đóng gói portable: bỏ đúng phần thừa, giữ phần app cần."""
import sys
import zipfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "windows-portable"))
from make_zip import SITE, make_zip, skip  # noqa: E402

KEPT = [
    "ddddocr/common.onnx", "ddddocr/common_old.onnx", "cv2/cv2.pyd",
    "onnxruntime/capi/onnxruntime.dll", "playwright/driver/node.exe",
    "PIL/_imaging.cp310-win_amd64.pyd", "numpy/testing/__init__.py",
    "setuptools/__init__.py", "pypdf/__init__.py",
]
DROPPED = [
    "ddddocr/common_det.onnx", "cv2/opencv_videoio_ffmpeg510_64.dll",
    "PIL/_avif.cp310-win_amd64.pyd", "sympy/core/add.py", "sympy-1.14.0.dist-info/METADATA",
    "isympy.py", "mpmath/__init__.py", "pip/_internal/main.py", "numpy/_core/tests/test_a.py",
]


@pytest.mark.parametrize("path", KEPT)
def test_needed_files_are_kept(path):
    assert not skip(SITE + path)


@pytest.mark.parametrize("path", DROPPED)
def test_unused_files_are_dropped(path):
    assert skip(SITE + path)


def test_nothing_outside_site_packages_is_dropped():
    assert not skip("app/tests/x.py")
    assert not skip("TraCuuHoaDon.vbs")


def test_zip_keeps_layout_and_empty_output_folder(tmp_path):
    top = tmp_path / "TraCuuHoaDon"
    (top / "app" / "output").mkdir(parents=True)
    (top / SITE / "sympy").mkdir(parents=True)
    (top / SITE / "sympy" / "a.py").write_text("x")
    (top / "app" / "server.py").write_text("x")
    assert make_zip(str(top), str(tmp_path / "o.zip")) == 1
    names = zipfile.ZipFile(tmp_path / "o.zip").namelist()
    assert "TraCuuHoaDon/app/server.py" in names
    assert "TraCuuHoaDon/app/output/" in names
    assert not any("sympy/a.py" in n for n in names)
