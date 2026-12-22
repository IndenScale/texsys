"""Read back Chrome's two print files on macOS without installing a PDF reader."""

from contextlib import ExitStack
import ctypes as c
from hashlib import sha256
from math import isclose, isfinite
import os
import sys


# Both supported Macs use 64-bit CGFloat. Boxes are returned by value.
class _Point(c.Structure):
  _fields_ = [("x", c.c_double), ("y", c.c_double)]


class _Size(c.Structure):
  _fields_ = [("width", c.c_double), ("height", c.c_double)]


class _Rect(c.Structure):
  _fields_ = [("origin", _Point), ("size", _Size)]


def _read_pages(path, expected):
  """Quartz pages are one-based and remain owned by the open document."""
  if sys.platform != "darwin" or c.sizeof(c.c_void_p) != 8:
    raise ValueError("打印版回读需要 64 位 macOS 的 Core Graphics")
  cg = c.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
  ptr, size, real = c.c_void_p, c.c_size_t, c.c_double

  def bind(name, result, *args):
    fn = getattr(cg, name)
    fn.argtypes, fn.restype = args, result
    return fn

  def own(stack, ref, release):
    if not ref:
      raise ValueError(f"无法打开或绘制打印文件 {path.name}")
    stack.callback(bind(release, None, ptr), ref)
    return ref

  open_file = bind("CGDataProviderCreateWithFilename", ptr, c.c_char_p)
  open_pdf = bind("CGPDFDocumentCreateWithProvider", ptr, ptr)
  page_count = bind("CGPDFDocumentGetNumberOfPages", size, ptr)
  get_page = bind("CGPDFDocumentGetPage", ptr, ptr, size)
  get_box = bind("CGPDFPageGetBoxRect", _Rect, ptr, c.c_int)
  rotation = bind("CGPDFPageGetRotationAngle", c.c_int, ptr)
  gray = bind("CGColorSpaceCreateDeviceGray", ptr)
  bitmap = bind("CGBitmapContextCreate", ptr, ptr, size, size, size, size, ptr, c.c_uint32)
  scale = bind("CGContextScaleCTM", None, ptr, real, real)
  translate = bind("CGContextTranslateCTM", None, ptr, real, real)
  paint = bind("CGContextDrawPDFPage", None, ptr, ptr)
  with ExitStack() as stack:
    provider = own(stack, open_file(os.fsencode(path)), "CGDataProviderRelease")
    document = own(stack, open_pdf(provider), "CGPDFDocumentRelease")
    if page_count(document) != expected:
      raise ValueError(f"{path.name} 应为 {expected} 页，实际 {page_count(document)} 页")
    space = own(stack, gray(), "CGColorSpaceRelease")
    for i in range(1, expected+1):
      page = get_page(document, i)
      if not page or rotation(page) % 360:
        raise ValueError(f"{path.name} 第 {i} 页缺失或旋转错误")
      media, crop = (get_box(page, box) for box in (0, 1))
      origin, rect = media.origin, media.size
      values = (origin.x, origin.y, rect.width, rect.height)
      visible = (crop.origin.x, crop.origin.y, crop.size.width, crop.size.height)
      if (not all(isfinite(x) for x in values) or min(rect.width, rect.height) <= 0
          or any(not isclose(a, b, abs_tol=.1) for a, b in zip(values, visible, strict=True))):
        raise ValueError(f"{path.name} 第 {i} 页纸幅或裁切边界异常")
      width, height = 1024, 724
      pixels = (c.c_ubyte * (width * height))()
      c.memset(pixels, 255, len(pixels))
      with ExitStack() as drawing:
        ctx = own(drawing, bitmap(pixels, width, height, 8, width, space, 0), "CGContextRelease")
        scale(ctx, width/rect.width, height/rect.height)
        translate(ctx, -origin.x, -origin.y)
        paint(ctx, page)
      yield rect.width * 25.4/72, rect.height * 25.4/72, bytes(pixels)


def _audit(name, pages, expected, dimensions):
  seen = {}
  errors = []
  for index, (width, height, pixels) in enumerate(pages, 1):
    error = max(abs(width-dimensions[0]), abs(height-dimensions[1]))
    if not isfinite(width) or not isfinite(height) or error > .75:
      raise ValueError(f"{name} 第 {index} 页纸幅错误，实测 {width:.2f} × {height:.2f} mm")
    if not pixels or min(pixels) >= 240:
      raise ValueError(f"{name} 第 {index} 页为空白或无法呈现")
    digest = sha256(pixels).digest()
    if digest in seen:
      raise ValueError(f"{name} 第 {index} 页与第 {seen[digest]} 页回读图像重复")
    seen[digest] = index
    errors.append(error)
  if expected < 1 or len(errors) != expected:
    raise ValueError(f"{name} 页数与交付清单不一致")
  return {"pages": expected, "paper_mm": list(dimensions), "max_dimension_error_mm": round(max(errors), 4),
          "readback": "quartz-gray-1024x724/1"}


def printed_evidence(directory, summary):
  results = {}
  for name, total, dimensions in (("calculations.pdf", "chapters", (297, 210)), ("drawings.pdf", "drawings", (420, 297))):
    path = directory / name
    if path.is_symlink() or not path.is_file():
      raise ValueError(f"打印版缺少原件 {name}")
    pages = _read_pages(path, summary[total])
    try:
      results[name] = _audit(name, pages, summary[total], dimensions)
    finally:
      pages.close()
  return results
