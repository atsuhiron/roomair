"""計算結果を画像と数値にまとめるスクリプト（ParaView の pvpython で動かす）。

実行方法（PowerShell, プロジェクトのフォルダで）:
    & "C:\\blueCFD-Core-2024\\AddOns\\ParaView\\bin\\pvpython.exe" cfd\\view_results.py [ケースのフォルダ名]

フォルダ名を省略すると room1_heating。部屋の寸法や置いたものは、そのケースの conditions.json から読む。
出力: cfd/<ケースのフォルダ名>/results/ に画像と summary.json
"""

import json
import os
import sys

from paraview import servermanager
from paraview.simple import *

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, sys.argv[1] if len(sys.argv) > 1 else "room1_heating")
OUT = os.path.join(ROOT, "results")
os.makedirs(OUT, exist_ok=True)
with open(os.path.join(ROOT, "conditions.json"), encoding="utf-8") as f:
    COND = json.load(f)
ROOM = COND["room"]

W, D, H = ROOM["width"], ROOM["depth"], ROOM["height"]
MID = W / 2
TARGET = COND["target_temp_C"]
FONT = "C:/Windows/Fonts/meiryo.ttc"
INK, INK2 = [0.098] * 3, [0.4] * 3


def rgb(value):
    return [int(value[i:i + 2], 16) / 255 for i in (1, 3, 5)]


def ramp(points):
    return [v for position, color in points for v in [position] + rgb(color)]


def read_case():
    reader = OpenFOAMReader(FileName=os.path.join(ROOT, "case", "pv.foam"))
    reader.CaseType = "Decomposed Case"
    reader.MeshRegions = ["internalMesh"]
    reader.CellArrays = ["T", "U"]
    reader.UpdatePipelineInformation()
    # 壁の熱流だけが保存された時刻もあるので、温度と風速がそろった最後の時刻を使う
    parts = os.path.join(ROOT, "case", "processor0")
    times = [t for t in reader.TimestepValues
             if t > 0 and os.path.exists(os.path.join(parts, "{:g}".format(t), "U"))]
    calc = Calculator(Input=reader)
    calc.AttributeType = "Cell Data"
    calc.ResultArrayName = "TC"
    calc.Function = "T-273.15"
    calc.UpdatePipeline(times[-1])
    return calc, times[-1]


def setup_view(width, height, time):
    view = CreateRenderView()
    view.ViewSize = [width, height]
    view.UseColorPaletteForBackground = 0
    view.Background = [1, 1, 1]
    view.OrientationAxesVisibility = 0
    view.CameraParallelProjection = 1
    view.ViewTime = time
    return view


def caption(view, text, x, y, size=15, color=INK, bold=False):
    label = Text(Text=text)
    shown = Show(label, view)
    shown.FontFamily, shown.FontFile = "File", FONT
    shown.FontSize, shown.Color, shown.Bold = size, color, int(bold)
    shown.WindowLocation = "Any Location"
    shown.Position = [x, y]


def color_by(shown, view, name, title, points, labels, where="CELLS"):
    lut = GetColorTransferFunction(name)
    lut.AutomaticRescaleRangeMode = "Never"
    ColorBy(shown, (where, name, "Magnitude") if name == "U" else (where, name))
    lut.ColorSpace = "RGB"
    lut.RGBPoints = ramp(points)   # ColorBy が範囲を変えることがあるので、必ずその後に設定する
    bar = GetScalarBar(lut, view)
    bar.Title, bar.ComponentTitle = title, ""
    bar.TitleFontFamily = bar.LabelFontFamily = "File"
    bar.TitleFontFile = bar.LabelFontFile = FONT
    bar.TitleFontSize, bar.LabelFontSize = 13, 13
    bar.TitleColor, bar.LabelColor = INK2, INK2
    bar.WindowLocation = "Any Location"
    bar.Position = [0.89, 0.2]
    bar.ScalarBarLength = 0.55
    bar.ScalarBarThickness = 14
    bar.UseCustomLabels, bar.CustomLabels = 1, labels
    bar.AddRangeLabels = 0
    bar.AutomaticLabelFormat, bar.LabelFormat = 0, "%.4g"
    shown.SetScalarBarVisibility(view, True)


def temperature_colors(shown, view, spread=3.0, where="CELLS"):
    low, high = TARGET - spread, TARGET + spread
    color_by(shown, view, "TC", "温度 [℃]",
             [(low, "#1757ac"), (TARGET - spread / 2, "#6aabf1"), (TARGET, "#efefef"),
              (TARGET + spread / 2, "#f08a8b"), (high, "#b52a2b")],
             [low + i for i in range(int(2 * spread) + 1)], where)


def speed_colors(shown, view, high=1.0):
    color_by(shown, view, "U", "風速 [m/s]",
             [(0, "#f4f9ff"), (high * 0.25, "#b6d5f8"), (high * 0.5, "#6aabf1"),
              (high * 0.75, "#2370cd"), (high, "#0e3d7e")],
             [round(high * i / 5, 2) for i in range(6)])


def cut(data, origin, normal):
    section = Slice(Input=data)
    section.SliceType.Origin, section.SliceType.Normal = origin, normal
    return section


def arrows(data, view, origin, point1, point2, nx, ny, scale=0.22):
    """風の向きを等間隔の矢印で重ねる（長さは風速に比例、上限あり）。"""
    plane = Plane(Origin=origin, Point1=point1, Point2=point2, XResolution=nx, YResolution=ny)
    points = CellDatatoPointData(Input=data)
    probe = ResampleWithDataset(SourceDataArrays=points, DestinationMesh=plane)
    limited = Calculator(Input=probe)
    limited.ResultArrayName = "arrow"
    limited.Function = "U*min(1,0.6/max(mag(U),0.0001))"
    glyph = Glyph(Input=limited, GlyphType="Arrow")
    glyph.OrientationArray, glyph.ScaleArray = ["POINTS", "arrow"], ["POINTS", "arrow"]
    glyph.ScaleFactor, glyph.GlyphMode = scale, "All Points"
    glyph.GlyphType.TipRadius, glyph.GlyphType.ShaftRadius, glyph.GlyphType.TipLength = 0.13, 0.035, 0.32
    shown = Show(glyph, view)
    ColorBy(shown, None)
    shown.AmbientColor = shown.DiffuseColor = INK2
    shown.Ambient, shown.Diffuse = 1, 0


def look(view, position, focus, up, scale):
    view.CameraPosition, view.CameraFocalPoint, view.CameraViewUp = position, focus, up
    view.CameraParallelScale = scale


def flat(shown):
    shown.Ambient, shown.Diffuse, shown.Specular = 1, 0, 0


def save(view, name):
    path = os.path.join(OUT, name)
    SaveScreenshot(path, view, ImageResolution=view.ViewSize)
    print("画像: " + path)


def side_view(data, time, kind):
    view = setup_view(1300, 860, time)
    section = cut(data, [MID, 0, 0], [1, 0, 0])
    shown = Show(section, view)
    flat(shown)
    if kind == "temperature":
        temperature_colors(shown, view)
        caption(view, "部屋の中央の縦断面：温度と風の向き", 0.03, 0.935, 20, INK, True)
    else:
        speed_colors(shown, view)
        caption(view, "部屋の中央の縦断面：風速と風の向き", 0.03, 0.935, 20, INK, True)
    caption(view, "左が室内機のある壁、右が奥の壁。四角い抜けは室内機や置いたもの", 0.03, 0.89, 13, INK2)
    arrows(data, view, [MID + 0.01, 0.05, 0.05], [MID + 0.01, D - 0.05, 0.05],
           [MID + 0.01, 0.05, H - 0.1], 26, 19)
    look(view, [MID + 10, D / 2 + 0.17, H / 2 + 0.12], [MID, D / 2 + 0.17, H / 2 + 0.12], [0, 0, 1], 1.52)
    save(view, kind + "_side.png")


def plan_view(data, time, z, name, note):
    view = setup_view(860, 1000, time)
    shown = Show(cut(data, [0, 0, z], [0, 0, 1]), view)
    flat(shown)
    temperature_colors(shown, view)
    caption(view, "床から {:.1f} m の水平断面：温度と風の向き".format(z), 0.03, 0.945, 20, INK, True)
    caption(view, note, 0.03, 0.91, 13, INK2)
    arrows(data, view, [0.05, 0.05, z + 0.01], [W - 0.05, 0.05, z + 0.01],
           [0.05, D - 0.05, z + 0.01], 18, 26)
    look(view, [W / 2 + 0.2, D / 2 + 0.12, 10], [W / 2 + 0.2, D / 2 + 0.12, 0], [0, 1, 0], 2.0)
    save(view, name)


def stream_view(data, time):
    jet = COND["jet"]
    view = setup_view(1300, 1000, time)
    points = CellDatatoPointData(Input=data)
    outlet = {key: value / 1000 for key, value in COND["ac_outlet_mm"].items()}
    y, z = (outlet["y0"] + outlet["y1"]) / 2, outlet["z0"] - 0.025   # 吹出口のすぐ下に並べる
    seed = Line(Point1=[outlet["x0"] + 0.02, y, z], Point2=[outlet["x1"] - 0.02, y, z], Resolution=36)
    tracer = StreamTracerWithCustomSource(Input=points, SeedSource=seed)
    tracer.Vectors, tracer.IntegrationDirection = ["POINTS", "U"], "FORWARD"
    tracer.MaximumStreamlineLength = 9.0
    tube = Tube(Input=tracer, Radius=0.006)
    shown = Show(tube, view)
    temperature_colors(shown, view, where="POINTS")
    box = Show(Box(XLength=W, YLength=D, ZLength=H, Center=[W / 2, D / 2, H / 2]), view)
    box.SetRepresentationType("Outline")
    box.AmbientColor = box.DiffuseColor = INK2
    for patch, color, opacity in ([(name, "#8c8c8c", 1) for name in COND["solid_patches"]]
                                  + [(name, "#6aabf1", 0.35) for name in COND["window_patches"]]):
        part = OpenFOAMReader(FileName=os.path.join(ROOT, "case", "pv.foam"))
        part.CaseType, part.MeshRegions = "Decomposed Case", ["patch/" + patch]
        surface = Show(part, view)
        ColorBy(surface, None)
        surface.AmbientColor = surface.DiffuseColor = rgb(color)
        surface.Opacity = opacity
    caption(view, "吹き出した空気の通り道（色は温度）", 0.03, 0.945, 20, INK, True)
    caption(view, "灰色が室内機と置いたもの、水色の面が窓。風速 {:.1f} m/s・水平から {:.0f} 度下向きに吹き出し".format(
        (jet["Uy"] ** 2 + jet["Uz"] ** 2) ** 0.5, COND["louver_angle_deg"]), 0.03, 0.91, 13, INK2)
    focus = [W / 2, D / 2, H / 2 - 0.05]
    look(view, [focus[0] + 5.0, focus[1] + 4.2, focus[2] + 3.0], focus, [0, 0, 1], 2.25)
    save(view, "streamlines.png")


def summarize(data, time):
    """高さごとの平均・最低・最高温度と平均風速。"""
    rows = []
    speed = Calculator(Input=data)
    speed.AttributeType, speed.ResultArrayName, speed.Function = "Cell Data", "speed", "mag(U)"
    for z in (h for h in (0.1, 0.6, 1.1, 1.7, 2.3) if h < H):
        section = cut(speed, [0, 0, z], [0, 0, 1])
        total = IntegrateVariables(Input=section)
        total.UpdatePipeline(time)
        cells = servermanager.Fetch(total).GetCellData()
        area = cells.GetArray("Area").GetValue(0)
        info = section.GetDataInformation().GetCellDataInformation()
        low, high = info.GetArrayInformation("TC").GetComponentRange(0)
        rows.append({"height_m": z, "mean_C": round(cells.GetArray("TC").GetValue(0) / area, 2),
                     "min_C": round(low, 2), "max_C": round(high, 2),
                     "mean_speed_m_s": round(cells.GetArray("speed").GetValue(0) / area, 3)})
        print("床から {height_m} m: 平均 {mean_C} ℃（{min_C}〜{max_C}）, 平均風速 {mean_speed_m_s} m/s".format(**rows[-1]))
    with open(os.path.join(OUT, "summary.json"), "w", encoding="utf-8") as f:
        json.dump({"iteration": time, "by_height": rows}, f, ensure_ascii=False, indent=2)


data, last = read_case()
print("反復回数: {:.0f}".format(last))
summarize(data, last)
side_view(data, last, "temperature")
side_view(data, last, "speed")
plan_view(data, last, 0.1, "temperature_floor.png", "足元。下が室内機のある壁、左が x=0 の壁")
plan_view(data, last, 1.1, "temperature_seated.png", "座ったときの頭の高さ。下が室内機のある壁、左が x=0 の壁")
stream_view(data, last)
