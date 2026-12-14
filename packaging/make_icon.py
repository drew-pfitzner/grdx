"""Draw the GRDX icon (dark square, natural ground in sand, the graded plane as a gold line) → packaging/icon.icns. Uses AppKit from pywebview's pyobjc."""
import subprocess
import sys
from pathlib import Path

from AppKit import (NSBezierPath, NSBitmapImageRep, NSColor, NSGraphicsContext, NSPNGFileType,
                    NSCalibratedRGBColorSpace)

HERE = Path(__file__).resolve().parent
SET = HERE / "icon.iconset"


def rgb(h, a=1.0):
    return NSColor.colorWithCalibratedRed_green_blue_alpha_(int(h[1:3], 16) / 255, int(h[3:5], 16) / 255, int(h[5:7], 16) / 255, a)


def draw(px, out):
    rep = NSBitmapImageRep.alloc().initWithBitmapDataPlanes_pixelsWide_pixelsHigh_bitsPerSample_samplesPerPixel_hasAlpha_isPlanar_colorSpaceName_bytesPerRow_bitsPerPixel_(
        None, px, px, 8, 4, True, False, NSCalibratedRGBColorSpace, 0, 0)
    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.setCurrentContext_(NSGraphicsContext.graphicsContextWithBitmapImageRep_(rep))
    s = px / 1024
    m = 100 * s                                    # macOS icon grid: 824 px body inside 1024
    body = ((m, m), (px - 2 * m, px - 2 * m))
    clip = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(body, 185 * s, 185 * s)
    rgb("#1c2227").setFill()
    clip.fill()
    clip.addClip()
    # natural ground: a wavy dark-sand fill
    g = NSBezierPath.bezierPath()
    g.moveToPoint_((100 * s, 100 * s))
    g.lineToPoint_((100 * s, 470 * s))
    g.curveToPoint_controlPoint1_controlPoint2_((520 * s, 470 * s), (230 * s, 640 * s), (380 * s, 300 * s))
    g.curveToPoint_controlPoint1_controlPoint2_((924 * s, 420 * s), (680 * s, 640 * s), (800 * s, 260 * s))
    g.lineToPoint_((924 * s, 100 * s))
    g.closePath()
    rgb("#8a6a3e").setFill()
    g.fill()
    # cut (above the plane) red, fill (below) blue: drawn as the plane band
    band = NSBezierPath.bezierPath()
    band.moveToPoint_((100 * s, 520 * s))
    band.lineToPoint_((924 * s, 400 * s))
    band.setLineWidth_(46 * s)
    band.setLineCapStyle_(1)
    rgb("#f0c050").setStroke()
    band.stroke()
    NSGraphicsContext.restoreGraphicsState()
    rep.representationUsingType_properties_(NSPNGFileType, {}).writeToFile_atomically_(str(out), True)


def main():
    SET.mkdir(exist_ok=True)
    for base in (16, 32, 128, 256, 512):
        draw(base, SET / f"icon_{base}x{base}.png")
        draw(base * 2, SET / f"icon_{base}x{base}@2x.png")
    import shutil; shutil.copy(SET / "icon_512x512@2x.png", HERE / "icon.png")   # for the Windows .ico (build_release.py)
    subprocess.run(["iconutil", "-c", "icns", str(SET), "-o", str(HERE / "icon.icns")], check=True)
    print("Wrote packaging/icon.icns")


if __name__ == "__main__":
    sys.exit(main())
