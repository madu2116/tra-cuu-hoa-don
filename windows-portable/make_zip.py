"""Nén thư mục dist/TraCuuHoaDon thành gói portable, bỏ phần thư viện app không dùng.

Chỉ bỏ lúc đóng gói, thư mục dist giữ nguyên.
Cách chạy: python make_zip.py <thư mục TraCuuHoaDon> <file zip đầu ra>
"""
import fnmatch
import os
import sys
import zipfile

SITE = "runtime/Lib/site-packages/"
SKIP = [
    "ddddocr/common_det.onnx",              # mô hình nhận dạng vật thể (det=True), app chỉ dùng OCR
    "cv2/opencv_videoio_ffmpeg*.dll",       # đọc/ghi video
    "PIL/_avif*.pyd",                       # ảnh AVIF
    "sympy/*", "sympy-*", "isympy.py",      # chỉ onnxruntime/tools dùng
    "mpmath/*", "mpmath-*",                 # thư viện phụ của sympy
    "pip/*", "pip-*",                       # updater tự giải nén wheel, không dùng pip
    "*/tests/*",
]


def skip(rel: str) -> bool:
    """rel: đường dẫn tương đối trong TraCuuHoaDon, dùng dấu /."""
    if not rel.startswith(SITE):
        return False
    inner = rel[len(SITE):]
    return any(fnmatch.fnmatchcase(inner, pat) for pat in SKIP)


def make_zip(src: str, out: str) -> int:
    top = os.path.basename(os.path.normpath(src))
    skipped = 0
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for root, dirs, files in os.walk(src):
            dirs.sort()
            rel_dir = os.path.relpath(root, src).replace(os.sep, "/")
            rel_dir = "" if rel_dir == "." else rel_dir + "/"
            kept = 0
            for name in sorted(files):
                if skip(rel_dir + name):
                    skipped += 1
                    continue
                z.write(os.path.join(root, name), f"{top}/{rel_dir}{name}")
                kept += 1
            if not files and not dirs:       # giữ thư mục rỗng (app/output)
                z.writestr(f"{top}/{rel_dir}", "")
    return skipped


if __name__ == "__main__":
    print(f"Skipped {make_zip(sys.argv[1], sys.argv[2])} unused files")
