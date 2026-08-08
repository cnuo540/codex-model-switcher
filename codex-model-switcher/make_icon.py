"""生成切换器 EXE 图标：深蓝圆角方块 + 白色双向切换箭头 + 绿色运行状态点。"""
from PIL import Image, ImageDraw, ImageFont
import os

S = 256
img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
d = ImageDraw.Draw(img)

# 背景圆角方块（深蓝）
d.rounded_rectangle([10, 10, S - 10, S - 10], radius=52, fill=(23, 56, 142, 255))
# 内部渐变效果：上部浅蓝高光
overlay = Image.new("RGBA", (S, S), (0, 0, 0, 0))
od = ImageDraw.Draw(overlay)
od.rounded_rectangle([10, 10, S - 10, S - 10], radius=52, fill=(60, 110, 220, 70))
img = Image.alpha_composite(img, overlay)
d = ImageDraw.Draw(img)

# 双向切换箭头（⇄ 风格）：上箭头向右、下箭头向左
arrow_color = (255, 255, 255, 255)
# 上排：→ 箭头
d.line([52, 78, 196, 78], fill=arrow_color, width=16)
d.polygon([(196, 60), (224, 78), (196, 96)], fill=arrow_color)
d.line([52, 78, 52, 78], fill=arrow_color, width=1)
# 下排：← 箭头
d.line([60, 168, 204, 168], fill=arrow_color, width=16)
d.polygon([(60, 150), (32, 168), (60, 186)], fill=arrow_color)

# 底部右侧绿色运行状态点
d.ellipse([198, 200, 236, 238], fill=(46, 204, 113, 255))
d.ellipse([206, 208, 228, 230], fill=(120, 240, 170, 255))

# 保存多尺寸 ICO
ico_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "switcher.ico")
img.save(ico_path, sizes=[(256, 256), (64, 64), (48, 48), (32, 32), (16, 16)])
print("icon saved:", ico_path)
