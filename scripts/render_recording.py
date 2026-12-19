"""Render actual asciicast output into a paced terminal replay, not a UI recording.

Optional media-only dependency: uv run --with imageio-ffmpeg==0.6.0 python -m scripts.render_recording
"""
import json
import os
import re
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from src.settings import ROOT


def main():
    import imageio_ffmpeg
    records = [json.loads(line) for line in (ROOT / 'docs/demo.cast').read_text().splitlines()]
    raw = ''.join(r[2] for r in records[1:]).replace('\r', '')
    # Do not alter the run's result; hide framework diagnostics for readable slides.
    raw = re.sub(r'^.*(IncompleteFieldDefinitionWarning|warnings.warn|Processing request|UserWarning).*$\n?', '', raw, flags=re.M)
    start = raw.find('Ticket Copilot |')
    raw = raw[start:]
    blocks = re.split(r'(?=\[\d{2}/20\])', raw)
    font_path = os.getenv('DEMO_FONT', '/System/Library/Fonts/STHeiti Light.ttc')
    if not Path(font_path).exists():
        raise SystemExit('Set DEMO_FONT to a CJK TrueType font path.')
    font, small, title = [ImageFont.truetype(font_path, size) for size in (25, 19, 34)]
    duration = 180
    output = ROOT / 'docs/demo.mp4'
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    proc = subprocess.Popen([ffmpeg, '-y', '-f', 'rawvideo', '-vcodec', 'rawvideo', '-s', '1280x720',
                             '-pix_fmt', 'rgb24', '-r', '1', '-i', '-', '-an', '-vcodec', 'libx264',
                             '-pix_fmt', 'yuv420p', '-r', '24', '-movflags', '+faststart', str(output)],
                            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)

    def wrap(text, draw):
        lines, current = [], ''
        for char in text:
            if char == '\n' or draw.textlength(current + char, font=font) > 1160:
                lines.append(current)
                current = '' if char == '\n' else char
            else:
                current += char
        if current:
            lines.append(current)
        return lines

    for second in range(duration):
        index = min(len(blocks) - 1, int(second / duration * len(blocks)))
        canvas = Image.new('RGB', (1280, 720), '#111827')
        draw = ImageDraw.Draw(canvas)
        draw.text((48, 35), 'TICKET COPILOT  /  实际运行输出回放', font=title, fill='#f8fafc')
        draw.text((48, 90), '合成数据 · 离线模式 · FastAPI + LangGraph + Qdrant + MCP', font=small, fill='#93c5fd')
        draw.line((48, 130, 1230, 130), fill='#334155', width=2)
        lines = wrap(blocks[index].strip(), draw)
        # Select a scrolling window if a real output block is longer than one page.
        local = (second * len(blocks) / duration) % 1
        offset = int(max(0, len(lines) - 13) * local)
        for i, line in enumerate(lines[offset:offset + 13]):
            draw.text((48, 154 + i * 35), line, font=font, fill='#d1fae5' if i == 0 else '#e2e8f0')
        draw.text((48, 660), '来源：docs/demo.cast；为阅读放慢回放速度，不代表真实请求耗时。', font=small, fill='#94a3b8')
        draw.text((1120, 660), f'{second // 60:02}:{second % 60:02} / 3:00', font=small, fill='#94a3b8')
        proc.stdin.write(canvas.tobytes())
    proc.stdin.close()
    error = proc.stderr.read().decode()
    if proc.wait():
        raise SystemExit(error)
    print(f'Rendered {output.name}: {duration}s actual terminal-output replay.')


if __name__ == '__main__':
    main()
