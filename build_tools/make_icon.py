from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

def generate_televault_ico(out_path: Path) -> Path:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    sizes = [256, 128, 64, 48, 32, 24, 16]
    base = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
    draw = ImageDraw.Draw(base)

    draw.rounded_rectangle((16, 32, 240, 224), radius=42, fill=(37, 99, 235, 255))
    draw.line((52, 150, 204, 150), fill=(255, 255, 255, 255), width=14)
    draw.ellipse((62, 174, 88, 200), fill=(255, 255, 255, 255))
    draw.ellipse((104, 174, 130, 200), fill=(255, 255, 255, 255))
    draw.rounded_rectangle((74, 68, 182, 120), radius=24, outline=(255, 255, 255, 255), width=12)

    icons = [base.resize((s, s), Image.Resampling.LANCZOS) for s in sizes]
    icons[0].save(
        out_path,
        format="ICO",
        sizes=[(s, s) for s in sizes],
    )
    return out_path

if __name__ == "__main__":
    dest = Path(__file__).resolve().parent / "televault.ico"
    print("Generated:", generate_televault_ico(dest))
