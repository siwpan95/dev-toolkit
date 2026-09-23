#!/usr/bin/env python3
"""
全功能随机数学艺术生成器（纯 Python 标准库，输出 BMP）
支持类型：
  随机填充: noise, grid, circles, rectangles
  极坐标/参数方程: rose, cardioid, lemniscate, butterfly, spirograph, lissajous, spiral, wave
  分形: mandelbrot, julia, burning_ship, newton
  吸引子: lorenz (轨迹图)
  几何: voronoi
"""
import argparse
import random
import struct
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, Any, Optional

# ------------------------- 参数封装 -------------------------
@dataclass
class ArtParams:
    """统一参数容器（不同生成器用到的字段取子集）"""
    width: int = 256
    height: int = 256
    # 通用
    steps: int = 800           # 步数/迭代次数
    scale: float = 1.0
    # 玫瑰线
    rose_n: int = 5
    rose_d: int = 4
    # 心形线
    cardioid_a: float = 1.0
    # 双纽线
    lemniscate_a: float = 1.0
    # 蝴蝶曲线
    butterfly_scale: float = 4.0
    # 旋轮线 (Spirograph)
    spiro_R: float = 100.0
    spiro_r: float = 40.0
    spiro_d: float = 60.0
    # 利萨如
    liss_a: float = 3.0
    liss_b: float = 2.0
    liss_delta: float = math.pi / 2
    # 螺旋
    spiral_a: float = 1.0
    spiral_max_theta: float = 10 * math.pi
    # 波形叠加
    wave_layers: int = 3
    wave_base_amp: float = 30.0
    wave_base_freq: float = 0.02
    # 曼德勃罗/朱利亚/燃烧船
    mandel_max_iter: int = 100
    julia_c: complex = complex(-0.7, 0.27)
    # 牛顿分形
    newton_max_iter: int = 50
    # 洛伦兹
    lorenz_sigma: float = 10.0
    lorenz_rho: float = 28.0
    lorenz_beta: float = 8.0 / 3.0
    lorenz_dt: float = 0.01
    lorenz_points: int = 50000
    # 随机填充
    block_size: int = 64        # grid
    num_shapes: int = 10        # circles, rectangles
    # Voronoi
    voronoi_seeds: int = 30
    # 随机种子
    seed: Optional[int] = None

# ------------------------- BMP 输出 -------------------------
def save_bmp(pixels, width, height, filepath):
    """将像素数组（行优先，RGB元组）保存为 24 位 BMP"""
    row_padded = (width * 3 + 3) // 4 * 4
    padding = row_padded - width * 3
    pixel_data_size = row_padded * height
    file_size = 14 + 40 + pixel_data_size

    with open(filepath, 'wb') as f:
        f.write(b'BM')
        f.write(struct.pack('<I', file_size))
        f.write(struct.pack('<HH', 0, 0))
        f.write(struct.pack('<I', 14 + 40))
        f.write(struct.pack('<I', 40))
        f.write(struct.pack('<i', width))
        f.write(struct.pack('<i', height))
        f.write(struct.pack('<H', 1))
        f.write(struct.pack('<H', 24))
        f.write(struct.pack('<I', 0))
        f.write(struct.pack('<I', pixel_data_size))
        f.write(struct.pack('<I', 2835))
        f.write(struct.pack('<I', 2835))
        f.write(struct.pack('<I', 0))
        f.write(struct.pack('<I', 0))

        zero_pad = bytes(padding)
        for y in reversed(range(height)):
            row = bytearray()
            for x in range(width):
                r, g, b = pixels[y][x] if pixels[y][x] else (255, 255, 255)
                row.extend([b, g, r])  # BMP 为 BGR 顺序
            f.write(row + zero_pad)

# ------------------------- 1. 随机填充 -------------------------
def gen_noise(p: ArtParams):
    pixels = [[None]*p.width for _ in range(p.height)]
    for y in range(p.height):
        for x in range(p.width):
            pixels[y][x] = (random.randint(0,255), random.randint(0,255), random.randint(0,255))
    return pixels

def gen_grid(p: ArtParams):
    block = max(1, p.block_size)
    blocks_x = (p.width + block - 1) // block
    blocks_y = (p.height + block - 1) // block
    colors = [[(random.randint(0,255), random.randint(0,255), random.randint(0,255))
               for _ in range(blocks_x)] for _ in range(blocks_y)]
    pixels = [[None]*p.width for _ in range(p.height)]
    for y in range(p.height):
        by = y // block
        for x in range(p.width):
            pixels[y][x] = colors[by][x // block]
    return pixels

def gen_circles(p: ArtParams):
    pixels = [[(random.randint(0,255), random.randint(0,255), random.randint(0,255))
               for _ in range(p.width)] for _ in range(p.height)]
    for _ in range(p.num_shapes):
        cx = random.randint(0, p.width-1)
        cy = random.randint(0, p.height-1)
        r = random.randint(5, min(p.width, p.height)//4)
        color = (random.randint(0,255), random.randint(0,255), random.randint(0,255))
        x0, x1 = max(0, cx-r), min(p.width-1, cx+r)
        y0, y1 = max(0, cy-r), min(p.height-1, cy+r)
        for y in range(y0, y1+1):
            dy = y - cy
            dy2 = dy*dy
            for x in range(x0, x1+1):
                if (x-cx)*(x-cx) + dy2 <= r*r:
                    pixels[y][x] = color
    return pixels

def gen_rectangles(p: ArtParams):
    pixels = [[(random.randint(0,255), random.randint(0,255), random.randint(0,255))
               for _ in range(p.width)] for _ in range(p.height)]
    for _ in range(p.num_shapes):
        x1 = random.randint(0, p.width-1)
        y1 = random.randint(0, p.height-1)
        x2 = random.randint(x1, p.width-1)
        y2 = random.randint(y1, p.height-1)
        color = (random.randint(0,255), random.randint(0,255), random.randint(0,255))
        for y in range(y1, y2+1):
            for x in range(x1, x2+1):
                pixels[y][x] = color
    return pixels

# ------------------------- 2. 数学公式（极坐标/参数方程） -------------------------
def _draw_parametric(p: ArtParams, fx, fy, t_range, steps=None):
    """辅助：根据参数方程绘制连续曲线（白色背景）"""
    width, height = p.width, p.height
    pixels = [[(255,255,255) for _ in range(width)] for _ in range(height)]
    color = (random.randint(0,200), random.randint(0,200), random.randint(0,200))
    steps = steps or p.steps
    for i in range(steps):
        t = t_range[0] + (t_range[1]-t_range[0]) * i / steps
        x = int(fx(t))
        y = int(fy(t))
        if 0 <= x < width and 0 <= y < height:
            pixels[y][x] = color
    return pixels

def gen_rose(p: ArtParams):
    cx, cy = p.width//2, p.height//2
    size = min(p.width, p.height)//2 - 10
    def fx(t): return cx + size * math.sin(p.rose_n/p.rose_d * t) * math.cos(t) * p.scale
    def fy(t): return cy + size * math.sin(p.rose_n/p.rose_d * t) * math.sin(t) * p.scale
    return _draw_parametric(p, fx, fy, (0, 2*math.pi))

def gen_cardioid(p: ArtParams):
    cx, cy = p.width//2, p.height//2
    size = min(p.width, p.height)//3 * p.cardioid_a
    def fx(t): return cx + size * (1 - math.cos(t)) * math.cos(t) * p.scale
    def fy(t): return cy + size * (1 - math.cos(t)) * math.sin(t) * p.scale
    return _draw_parametric(p, fx, fy, (0, 2*math.pi))

def gen_lemniscate(p: ArtParams):
    cx, cy = p.width//2, p.height//2
    size = min(p.width, p.height)//3 * p.lemniscate_a
    def fx(t): return cx + size * math.cos(t) / (1 + math.sin(t)**2) * p.scale
    def fy(t): return cy + size * math.sin(t)*math.cos(t) / (1 + math.sin(t)**2) * p.scale
    return _draw_parametric(p, fx, fy, (0, 2*math.pi))

def gen_butterfly(p: ArtParams):
    cx, cy = p.width//2, p.height//2
    size = min(p.width, p.height)//4 * p.butterfly_scale
    def fx(t): return cx + size * (math.exp(math.sin(t)) - 2*math.cos(4*t) + math.sin((2*t-math.pi)/24)**5) * math.cos(t) * p.scale
    def fy(t): return cy + size * (math.exp(math.sin(t)) - 2*math.cos(4*t) + math.sin((2*t-math.pi)/24)**5) * math.sin(t) * p.scale
    return _draw_parametric(p, fx, fy, (0, 24*math.pi), steps=2000)

def gen_spirograph(p: ArtParams):
    cx, cy = p.width//2, p.height//2
    R, r, d = p.spiro_R, p.spiro_r, p.spiro_d
    def fx(t): return cx + (R-r)*math.cos(t) + d*math.cos((R-r)/r * t) * p.scale
    def fy(t): return cy + (R-r)*math.sin(t) - d*math.sin((R-r)/r * t) * p.scale
    return _draw_parametric(p, fx, fy, (0, 20*math.pi), steps=3000)

def gen_lissajous(p: ArtParams):
    width, height = p.width, p.height
    cx, cy = width//2, height//2
    ax, ay = width//2 - 10, height//2 - 10
    def fx(t): return cx + ax * math.sin(p.liss_a*t + p.liss_delta) * p.scale
    def fy(t): return cy + ay * math.sin(p.liss_b*t) * p.scale
    return _draw_parametric(p, fx, fy, (0, 2*math.pi))

def gen_spiral(p: ArtParams):
    cx, cy = p.width//2, p.height//2
    def fx(t): return cx + p.spiral_a * t * math.cos(t) * p.scale
    def fy(t): return cy + p.spiral_a * t * math.sin(t) * p.scale
    return _draw_parametric(p, fx, fy, (0, p.spiral_max_theta))

def gen_wave(p: ArtParams):
    width, height = p.width, p.height
    pixels = [[(255,255,255) for _ in range(width)] for _ in range(height)]
    base_y = height//2
    for layer in range(p.wave_layers):
        amp = p.wave_base_amp * (layer+1)
        freq = p.wave_base_freq * (layer+1)
        phase = random.uniform(0, 2*math.pi)
        color = (random.randint(0,200), random.randint(0,200), random.randint(0,200))
        for x in range(width):
            y = int(base_y + amp * math.sin(freq*x + phase))
            if 0 <= y < height:
                pixels[y][x] = color
    return pixels

# ------------------------- 3. 分形 -------------------------
def _escape_time(width, height, max_iter, pixel_func):
    """像素迭代框架"""
    pixels = [[(0,0,0) for _ in range(width)] for _ in range(height)]
    for py in range(height):
        for px in range(width):
            iter, z = pixel_func(px, py)
            if iter < max_iter:
                t = iter / max_iter
                # 通用渐变色（可自定义）
                r = int(9*(1-t)*t*t*t*255) % 256
                g = int(15*(1-t)*(1-t)*t*t*255) % 256
                b = int(8.5*(1-t)*(1-t)*(1-t)*t*255) % 256
            else:
                r, g, b = 0,0,0
            pixels[py][px] = (r,g,b)
    return pixels

def gen_mandelbrot(p: ArtParams):
    xmin, xmax = -2.0, 1.0
    ymin, ymax = -1.5, 1.5
    def pixel_func(px, py):
        x0 = xmin + (xmax-xmin)*px/(p.width-1)
        y0 = ymin + (ymax-ymin)*py/(p.height-1)
        x, y = 0.0, 0.0
        for i in range(p.mandel_max_iter):
            if x*x + y*y > 4: return i, complex(x,y)
            x, y = x*x - y*y + x0, 2*x*y + y0
        return p.mandel_max_iter, complex(x,y)
    return _escape_time(p.width, p.height, p.mandel_max_iter, pixel_func)

def gen_julia(p: ArtParams):
    c = p.julia_c
    xmin, xmax = -1.5, 1.5
    ymin, ymax = -1.5, 1.5
    def pixel_func(px, py):
        zx = xmin + (xmax-xmin)*px/(p.width-1)
        zy = ymin + (ymax-ymin)*py/(p.height-1)
        for i in range(p.mandel_max_iter):
            if zx*zx + zy*zy > 4: return i, complex(zx,zy)
            zx, zy = zx*zx - zy*zy + c.real, 2*zx*zy + c.imag
        return p.mandel_max_iter, complex(zx,zy)
    return _escape_time(p.width, p.height, p.mandel_max_iter, pixel_func)

def gen_burning_ship(p: ArtParams):
    xmin, xmax = -2.0, 1.5
    ymin, ymax = -2.0, 1.0
    def pixel_func(px, py):
        x0 = xmin + (xmax-xmin)*px/(p.width-1)
        y0 = ymin + (ymax-ymin)*py/(p.height-1)
        x, y = 0.0, 0.0
        for i in range(p.mandel_max_iter):
            if x*x + y*y > 4: return i, complex(x,y)
            x, y = x*x - y*y + x0, 2*abs(x*y) + y0
        return p.mandel_max_iter, complex(x,y)
    return _escape_time(p.width, p.height, p.mandel_max_iter, pixel_func)

def gen_newton(p: ArtParams):
    """牛顿分形: f(z)=z^3-1，收敛根: 1, -0.5±i√3/2"""
    roots = [complex(1,0), complex(-0.5, math.sqrt(3)/2), complex(-0.5, -math.sqrt(3)/2)]
    colors_root = [(255,0,0), (0,255,0), (0,0,255)]
    width, height = p.width, p.height
    max_iter = p.newton_max_iter
    pixels = [[(0,0,0) for _ in range(width)] for _ in range(height)]
    xmin, xmax = -2.0, 2.0
    ymin, ymax = -2.0, 2.0
    for py in range(height):
        for px in range(width):
            zx = xmin + (xmax-xmin)*px/(width-1)
            zy = ymin + (ymax-ymin)*py/(height-1)
            z = complex(zx, zy)
            for i in range(max_iter):
                # f(z)=z^3-1, f'(z)=3z^2
                z = z - (z**3 - 1) / (3 * z**2)
                # 检查收敛
                for j, root in enumerate(roots):
                    if abs(z - root) < 1e-6:
                        pixels[py][px] = colors_root[j]
                        break
                else:
                    continue
                break
    return pixels

# ------------------------- 4. 吸引子 -------------------------
def gen_lorenz(p: ArtParams):
    width, height = p.width, p.height
    pixels = [[(255,255,255) for _ in range(width)] for _ in range(height)]
    # 洛伦兹参数
    sigma, rho, beta = p.lorenz_sigma, p.lorenz_rho, p.lorenz_beta
    dt = p.lorenz_dt
    x, y, z = 0.1, 0.0, 0.0
    color = (random.randint(0,200), random.randint(0,200), random.randint(0,200))
    # 变换到画布坐标的范围
    xs, ys, zs = [], [], []
    for _ in range(p.lorenz_points):
        dx = sigma * (y - x)
        dy = x * (rho - z) - y
        dz = x * y - beta * z
        x += dx * dt
        y += dy * dt
        z += dz * dt
        xs.append(x); ys.append(y); zs.append(z)
    # 归一化映射到画布
    min_x, max_x = min(xs), max(xs)
    min_y, max_y = min(ys), max(ys)
    scale_x = (width-1) / (max_x - min_x) if max_x != min_x else 1
    scale_y = (height-1) / (max_y - min_y) if max_y != min_y else 1
    for xi, yi in zip(xs, ys):
        px = int((xi - min_x) * scale_x)
        py = int((yi - min_y) * scale_y)
        if 0 <= px < width and 0 <= py < height:
            pixels[py][px] = color
    return pixels

# ------------------------- 5. 几何: Voronoi 图 -------------------------
def gen_voronoi(p: ArtParams):
    width, height = p.width, p.height
    seeds = [(random.randint(0, width-1), random.randint(0, height-1),
              (random.randint(0,255), random.randint(0,255), random.randint(0,255)))
             for _ in range(p.voronoi_seeds)]
    pixels = [[(0,0,0) for _ in range(width)] for _ in range(height)]
    for py in range(height):
        for px in range(width):
            min_dist = float('inf')
            closest_color = (0,0,0)
            for sx, sy, col in seeds:
                d = (px-sx)*(px-sx) + (py-sy)*(py-sy)
                if d < min_dist:
                    min_dist = d
                    closest_color = col
            pixels[py][px] = closest_color
    return pixels

# ------------------------- 调度器与主程序 -------------------------
GENERATORS: Dict[str, Callable[[ArtParams], Any]] = {
    "noise": gen_noise,
    "grid": gen_grid,
    "circles": gen_circles,
    "rectangles": gen_rectangles,
    "rose": gen_rose,
    "cardioid": gen_cardioid,
    "lemniscate": gen_lemniscate,
    "butterfly": gen_butterfly,
    "spirograph": gen_spirograph,
    "lissajous": gen_lissajous,
    "spiral": gen_spiral,
    "wave": gen_wave,
    "mandelbrot": gen_mandelbrot,
    "julia": gen_julia,
    "burning_ship": gen_burning_ship,
    "newton": gen_newton,
    "lorenz": gen_lorenz,
    "voronoi": gen_voronoi,
}

def show_instructions(p: ArtParams, gen_type: str):
    """前置步骤：打印即将执行的生成指令摘要"""
    # 图片类型说明
    type_descriptions = {
        "rose":        "玫瑰曲线方程生成的精美花瓣图案",
        "cardioid":    "心形曲线，浪漫的数学艺术",
        "lemniscate":  "伯努利双纽线∞形状",
        "butterfly":   "蝴蝶曲线，翼展对称图案",
        "spirograph":  "万花尺曲线，旋转对称艺术",
        "lissajous":   "李萨如曲线，物理振动图案",
        "spiral":      "对数螺旋，自然黄金比例",
        "wave":        "多层波浪叠加的动态图案",
        "mandelbrot":  "曼德博集合，分形艺术经典",
        "julia":       "朱利亚集合，精美的分形图案",
        "burning_ship": "燃烧船分形，独特海岸线",
        "newton":      "牛顿分形，方程根域图",
        "lorenz":      "洛伦兹吸引子，混沌轨迹",
        "voronoi":     "沃罗诺伊图，几何填充艺术",
        "grid":        "网格图案，彩色方块构成",
        "circles":     "随机圆形图案，重叠透明效果",
        "rectangles":  "随机矩形图案，重叠色彩",
        "noise":       "纯随机噪声，彩色静态画面",
    }

    print("\n" + "="*50)
    print(f"🎨 即将生成图像")
    print("="*50)
    print(f"  类型       : {gen_type}")
    if gen_type in type_descriptions:
        print(f"  描述       : {type_descriptions[gen_type]}")
    print(f"  图像尺寸   : {p.width} × {p.height}")
    print(f"  输出文件   : {getattr(p, 'output', 'art.bmp')}")
    print(f"  随机种子   : {p.seed if p.seed is not None else '无(随机)'}")

    # 根据不同类型显示专用参数
    param_map = {
        "rose":        [("花瓣分子 n", p.rose_n), ("分母 d", p.rose_d), ("步数", p.steps)],
        "cardioid":    [("缩放 a", p.cardioid_a), ("步数", p.steps)],
        "lemniscate":  [("缩放 a", p.lemniscate_a), ("步数", p.steps)],
        "butterfly":   [("缩放", p.butterfly_scale), ("步数", p.steps)],
        "spirograph":  [("R", p.spiro_R), ("r", p.spiro_r), ("d", p.spiro_d), ("步数", p.steps)],
        "lissajous":   [("a/b/δ", f"{p.liss_a}/{p.liss_b}/{p.liss_delta:.3f}"), ("步数", p.steps)],
        "spiral":      [("a", p.spiral_a), ("最大θ", p.spiral_max_theta), ("步数", p.steps)],
        "wave":        [("层数", p.wave_layers), ("基振幅", p.wave_base_amp), ("基频率", p.wave_base_freq)],
        "mandelbrot":  [("最大迭代", p.mandel_max_iter)],
        "julia":       [("c 值", p.julia_c), ("最大迭代", p.mandel_max_iter)],
        "burning_ship":[("最大迭代", p.mandel_max_iter)],
        "newton":      [("最大迭代", p.newton_max_iter)],
        "lorenz":      [("点数", p.lorenz_points), ("dt", p.lorenz_dt)],
        "voronoi":     [("种子数", p.voronoi_seeds)],
        "grid":        [("块大小", p.block_size)],
        "circles":     [("形状数", p.num_shapes)],
        "rectangles":  [("形状数", p.num_shapes)],
        "noise":       [],
    }
    for name, value in param_map.get(gen_type, []):
        print(f"  {name:12}: {value}")
    print("="*50)


def list_available_types():
    """列出所有可用的图片类型"""
    print("\n" + "="*50)
    print("📋 可用的图片类型：")
    print("="*50)
    types = list(GENERATORS.keys())
    for i, t in enumerate(types, 1):
        print(f"  {i:2}. {t}")
    print("="*50)
    print("输入类型名称切换，或按 Ctrl+C 取消")
    print()


def interactive_confirm(p: ArtParams, gen_type: str) -> str:
    """交互式确认，可切换类型"""
    show_instructions(p, gen_type)
    while True:
        user_input = input("按 Enter 确认生成，输入 'l' 查看类型列表，输入类型名切换: ").strip()

        if user_input == "":
            return gen_type
        elif user_input.lower() in ["l", "list", "?"]:
            list_available_types()
            show_instructions(p, gen_type)
        elif user_input.lower() in GENERATORS:
            gen_type = user_input.lower()
            show_instructions(p, gen_type)
        else:
            print(f"⚠️ 未知类型 '{user_input}'，请输入有效类型名或按 'l' 查看列表")

def main():
    parser = argparse.ArgumentParser(description="多功能随机数学艺术生成器")
    parser.add_argument("-t", "--type", choices=list(GENERATORS.keys()), default="rose",
                        help="生成类型")
    parser.add_argument("-W", "--width", type=int, default=512,
                        help="图像宽度 (默认 512)")
    parser.add_argument("-H", "--height", type=int, default=512,
                        help="图像高度 (默认 512)")
    parser.add_argument("-o", "--output", type=str,
                        default=str(Path(__file__).resolve().parent / "art.bmp"),
                        help="输出文件路径 (默认 <本脚本同级>/art.bmp)")
    parser.add_argument("-s", "--seed", type=int, default=None)
    parser.add_argument("--steps", type=int, default=2000,
                        help="曲线步数，越高越精细 (默认 2000)")
    parser.add_argument("--scale", type=float, default=1.0)
    parser.add_argument("--rose-n", type=int, default=5)
    parser.add_argument("--rose-d", type=int, default=4)
    parser.add_argument("--cardioid-a", type=float, default=1.0)
    parser.add_argument("--lemniscate-a", type=float, default=1.0)
    parser.add_argument("--butterfly-scale", type=float, default=4.0)
    parser.add_argument("--spiro-R", type=float, default=100.0)
    parser.add_argument("--spiro-r", type=float, default=40.0)
    parser.add_argument("--spiro-d", type=float, default=60.0)
    parser.add_argument("--liss-a", type=float, default=3.0)
    parser.add_argument("--liss-b", type=float, default=2.0)
    parser.add_argument("--liss-delta", type=float, default=1.5708)
    parser.add_argument("--spiral-a", type=float, default=1.0)
    parser.add_argument("--spiral-max-theta", type=float, default=31.4159)
    parser.add_argument("--wave-layers", type=int, default=8,
                        help="波浪层数，越多越复杂 (默认 8)")
    parser.add_argument("--wave-base-amp", type=float, default=30.0)
    parser.add_argument("--wave-base-freq", type=float, default=0.02)
    parser.add_argument("--mandel-max-iter", type=int, default=500,
                        help="曼德博迭代次数，越高越精细 (默认 500)")
    parser.add_argument("--julia-c", type=complex, default="-0.7+0.27j")
    parser.add_argument("--newton-max-iter", type=int, default=100,
                        help="牛顿分形迭代次数 (默认 100)")
    parser.add_argument("--lorenz-points", type=int, default=100000,
                        help="洛伦兹轨迹点数 (默认 100000)")
    parser.add_argument("--lorenz-dt", type=float, default=0.01)
    parser.add_argument("--block-size", type=int, default=32,
                        help="网格块大小，越小越密集 (默认 32)")
    parser.add_argument("--num-shapes", type=int, default=50,
                        help="随机形状数量 (默认 50)")
    parser.add_argument("--voronoi-seeds", type=int, default=100,
                        help="Voronoi种子数，越多越复杂 (默认 100)")
    parser.add_argument("--batch", nargs='+', help="批量生成多种类型，例如 --batch rose mandelbrot")
    parser.add_argument("--no-confirm", action="store_true", help="跳过生成前的确认步骤")

    args = parser.parse_args()

    # 准备要生成的类型列表
    if args.batch:
        gen_types = args.batch
        if not all(t in GENERATORS for t in gen_types):
            print("错误：无效的批量类型")
            return
    else:
        gen_types = [args.type]

    # 为每个类型生成（可共用大部分参数，但输出文件名需动态调整）
    for idx, gen_type in enumerate(gen_types):
        if args.seed is not None:
            random.seed(args.seed)  # 每轮重置种子，保证可复现

        # 构造参数对象
        p = ArtParams(
            width=args.width, height=args.height,
            steps=args.steps, scale=args.scale,
            rose_n=args.rose_n, rose_d=args.rose_d,
            cardioid_a=args.cardioid_a,
            lemniscate_a=args.lemniscate_a,
            butterfly_scale=args.butterfly_scale,
            spiro_R=args.spiro_R, spiro_r=args.spiro_r, spiro_d=args.spiro_d,
            liss_a=args.liss_a, liss_b=args.liss_b, liss_delta=args.liss_delta,
            spiral_a=args.spiral_a, spiral_max_theta=args.spiral_max_theta,
            wave_layers=args.wave_layers, wave_base_amp=args.wave_base_amp, wave_base_freq=args.wave_base_freq,
            mandel_max_iter=args.mandel_max_iter, julia_c=args.julia_c,
            newton_max_iter=args.newton_max_iter,
            lorenz_points=args.lorenz_points, lorenz_dt=args.lorenz_dt,
            block_size=args.block_size, num_shapes=args.num_shapes,
            voronoi_seeds=args.voronoi_seeds,
            seed=args.seed,
        )
        # 注入输出文件名（批量时自动加序号）
        if len(gen_types) > 1:
            base = args.output.rsplit('.', 1)[0]
            ext = args.output.rsplit('.', 1)[-1] if '.' in args.output else 'bmp'
            output_file = f"{base}_{gen_type}.{ext}"
        else:
            output_file = args.output
        p.output = output_file

        # ▶️ 前置步骤：交互式确认
        if args.no_confirm:
            show_instructions(p, gen_type)
            confirmed_type = gen_type
        else:
            confirmed_type = interactive_confirm(p, gen_type)

        # 更新输出文件名（如果类型被更改）
        if confirmed_type != gen_type:
            gen_type = confirmed_type
            if len(gen_types) > 1:
                base = args.output.rsplit('.', 1)[0]
                ext = args.output.rsplit('.', 1)[-1] if '.' in args.output else 'bmp'
                output_file = f"{base}_{gen_type}.{ext}"
            else:
                output_file = args.output

        # 生成并保存
        print(f"⏳ 正在生成 {gen_type} ...")
        pixels = GENERATORS[gen_type](p)
        save_bmp(pixels, p.width, p.height, output_file)
        print(f"✅ 已保存至 {output_file}\n")

if __name__ == "__main__":
    main()