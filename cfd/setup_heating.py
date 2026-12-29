"""部屋の暖房シミュレーション（定常）の設定を CfdOF で作るスクリプト。

部屋の形・窓・置くものは model\\rooms.py の定義をそのまま使う（build_room.py を先に動かす必要はない）。
ふつうは cfd\\run_all.ps1 で、メッシュ・計算・画像までまとめて実行する。
このスクリプトだけの実行方法（PowerShell, プロジェクトのフォルダで。CfdOF は画面版の FreeCAD でしか動かない）:
    & "$env:LOCALAPPDATA\\Programs\\FreeCAD 26.3\\bin\\freecad.exe" cfd\\setup_heating.py

出力: cfd/<NAME>/（同じ名前のフォルダがあれば上書きする）
    <NAME>.FCStd          設定済みのモデル（FreeCAD で開くと CfdOF の設定が見える）
    meshCase/, case/      OpenFOAM のメッシュ・計算フォルダ（cfd\\run_case.ps1 で計算する）
    conditions.json       使った条件の記録

モデルの考え方:
    - 室温が一定に保たれている状態（定常）を計算する。
    - ふく射（赤外線による熱の移動）は、部屋の面どうしの見え方（形態係数）から計算する。空気は赤外線を
      吸わず、面はどの向きにも同じように出す・はね返すとみなす。窓ガラスも赤外線を通さない面として扱う。
      RADIATION = False にすると、ふく射を含まない計算になる。
    - 室内機から SUPPLY_TEMP の空気を吹き出し、天面の吸込口から全面均一に同じ量を吸い込む。
    - 壁の小さな面（pressure_ref、6 cm 角）を気圧の基準にし、出入りのわずかな差を逃がす。
    - 外に面した壁と窓は、熱の伝わりやすさ（熱貫流率 U）と外気温で熱が逃げる。
    - それ以外の壁・床・天井・室内機・置物の表面は熱を通さない（隣の部屋も同じ温度とみなす）。
      ふく射で受けた熱は、その場所ですべて空気とほかの面へ返す。面に沿って広がる熱は含まないので、
      ヒーターの正面の床などは実際より熱くなりやすい。
    - 送風機は、吸い込んだ空気を同じ量・同じ温度のまま吹き出す。
    - 熱源は、発熱量のうち radiant の割合を、facing の面から赤外線で出す。残りは表面全体に均等に加える。
      ふく射を含まない計算では、すべてを表面から空気へ出す。
"""

import json
import math
import os
import re
import sys
import tomllib
import traceback

import FreeCAD
import FreeCADGui

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "model"))
from room_model import Bounds, Fan, Heater, add_air  # noqa: E402
from rooms import ROOM1  # noqa: E402

ROOM = ROOM1             # 計算する部屋（model\\rooms.py で定義）

# ---- 条件（「仮」はあとで実際の値に直す） ----
OUTDOOR_TEMP = 5.0       # 外気温 [℃]（仮）
TARGET_TEMP = 22.0       # 目標の室温 [℃]。室内機の吸込温度がこの値になるようにする（仮）
SUPPLY_TEMP = 24.1       # 吹出温度 [℃]。何も置かない部屋1で、吸込温度が TARGET_TEMP になるように、ふく射なしの
#                          計算で調整した値。ふく射を入れると逃げる熱が増えるので、もっと高い値に調整し直す
#                          （部屋や置くもの、とくに熱源を変えたときも同じ）
AIRFLOW = 8.0            # 風量 [m3/分]（仮。CS-282DFL の風量は公開されていない）
LOUVER_ANGLE = 60.0      # 風向: 水平から下向きの角度 [度]（仮。暖房は下向きが基本）

INDOOR_FILM = 9.0        # U 値に含まれる室内側の熱伝達率 [W/m2K]（標準値。空気へ約 4 + ふく射 約 5）

# ---- ふく射 ----
RADIATION = True         # False にすると、ふく射を含まない計算になる
EMISSIVITY = 0.9         # 面の放射率（赤外線の出しやすさ・吸いやすさ）。塗装・木・布・ガラスは 0.9 前後
MIRROR_EMISSIVITY = 0.01 # 赤外線をほぼはね返す面の放射率。空気の出入口（温度を決めた面なので、熱を吸うと収支が
#                          崩れる）と、ヒーターの前の面（反射板とみなす）に使う
RADIATION_PATCH = 0.15   # 面をまとめる大きさのめやす [m]。小さくすると細かくなるが、計算の準備が急に重くなる
WALL_RELAXATION = 0.2    # 面の温度を1回に動かす割合。大きいと、ふく射と面の温度が振動して発散する

# ---- 計算の細かさ ----
# 定常の計算なので、時間の刻み幅はない。速くしたいときは BASE_CELL を大きくするか、MAX_ITERATIONS を減らす。
# 目安（何も置かない部屋1、2000 反復。ずれは 80 mm と比べた値で、ふく射なしの計算で調べた）:
#   BASE_CELL   全体の時間 平均の温度   逃げる熱   窓ぎわの冷たい所
#       80      約  9 分
#      120      約  3 分   +0.2 ℃      -3 %      1～2.5 ℃ 高く出る
#      160      約  2 分   +0.2 ℃      -6 %      2～6 ℃ 高く出る
BASE_CELL = 80.0         # 基本のメッシュ幅 [mm]。置くものは、いちばん薄い所がこの 1/4 以上必要
MAX_ITERATIONS = 2000    # 反復の回数。計算時間はほぼ回数に比例する。計算は TARGET_TEMP から始まるので、SUPPLY_TEMP が
#                          合っていないほど多く必要になる。落ち着く温度が 0.6 ℃ 離れていた部屋1の例では、残りのずれが
#                          1000 回で約 0.3 ℃、1500 回で約 0.15 ℃、2000 回で約 0.05 ℃ だった。
#                          足りないときは、run_all.ps1 が最後に「落ち着いていません」と知らせる

# run_all.ps1 に -Fast を付けたときは、BASE_CELL と MAX_ITERATIONS の代わりに次の値を使う
FAST_BASE_CELL = 120.0
FAST_MAX_ITERATIONS = 1500
FAST = os.environ.get("ROOMAIR_FAST") == "1"
if FAST:
    BASE_CELL, MAX_ITERATIONS = FAST_BASE_CELL, FAST_MAX_ITERATIONS

# ---- PC ごとに違う設定（git に入れない cfd\\local.toml に書く。書き方は README の「PC の準備」） ----
LOCAL_FILE = os.path.join(HERE, "local.toml")
if not os.path.exists(LOCAL_FILE):
    raise FileNotFoundError("cfd\\local.toml がありません。README の「PC の準備」を見て作ってください")
with open(LOCAL_FILE, encoding="utf-8-sig") as f:   # 先頭に BOM が付いていても読めるようにする
    CORES = tomllib.loads(f.read())["CORES"]        # 計算に使うプロセスの数

# 出力フォルダの名前。run_all.ps1 で実行したときは、-Name で指定した名前になる
NAME = os.environ.get("ROOMAIR_CASE") or ROOM.name + "_heating"
OUT_DIR = os.path.join(HERE, NAME)
WINDOWS = [window.name for window in ROOM.windows]
FANS = [item for item in ROOM.objects if isinstance(item, Fan)]
HEATERS = [item for item in ROOM.objects if isinstance(item, Heater)]


def kelvin(celsius):
    return "{:.3f} K".format(celsius + 273.15)


def outside_coefficient(u_value):
    """室内側の空気の抵抗は CFD が計算するので、U 値からその分を除いた熱伝達率 [W/m2K]。"""
    return 1.0 / (1.0 / u_value - 1.0 / INDOOR_FILM)


def free_place(candidates, gap):
    """候補のうち、室内機・置いたもの・窓から gap（mm）より離れた最初の場所を返す。"""
    things = [item.bounds(ROOM) for item in [*ROOM.solids(), *ROOM.windows]]
    for place in candidates:
        if not any(place.near(thing, gap) for thing in things):
            return place
    raise RuntimeError("部屋の中に空いた場所が見つかりませんでした")


def pressure_reference():
    """右の壁（wall_x1）で、気圧の基準にする小さな正方形の面を置く場所。"""
    size = BASE_CELL * 0.75   # 壁のメッシュ幅（BASE_CELL / 2）より大きくして、必ずメッシュの面が入るようにする
    room = ROOM.bounds()
    return free_place((Bounds(room.x1, room.x1, y * room.y1, y * room.y1 + size, z * room.z1, z * room.z1 + size)
                       for z in (0.5, 0.7, 0.85, 0.3, 0.15) for y in (0.6, 0.4, 0.8, 0.2)), BASE_CELL / 2)


def point_in_air():
    """メッシュを残す側（空気）を示す点。格子の面にちょうど乗らないよう、半端な位置にする。"""
    room = ROOM.bounds()
    points = ((round(x * room.x1) + 0.3, round(y * room.y1) + 0.3, round(z * room.z1) + 0.3)
              for z in (0.411, 0.711, 0.211) for y in (0.6197, 0.4197, 0.8197, 0.2197)
              for x in (0.4268, 0.6268, 0.2268, 0.8268))
    return free_place((Bounds(x, x, y, y, z, z) for x, y, z in points), BASE_CELL)


def add_boundaries(analysis, air):
    from CfdOF.Solve import CfdFluidBoundary

    patches = {}
    for face, name in dict(air.BoundaryNames).items():
        patches.setdefault(name, []).append(face)

    def boundary(name, **props):
        bc = CfdFluidBoundary.makeCfdFluidBoundary("BC_" + name)
        analysis.addObject(bc)
        bc.Label = name
        for key, value in props.items():
            setattr(bc, key, value)
        bc.ShapeRefs = [(air, tuple(patches.pop(name)))]
        return bc

    # 吹出口は底面（下向き）。風量から下向きの速度を決め、風向の角度で水平成分を付ける
    ac = ROOM.aircon.name
    outlet_area = sum(air.Shape.getElement(f).Area for f in patches[ac + "_outlet"]) / 1e6
    down = AIRFLOW / 60.0 / outlet_area
    forward = down / math.tan(math.radians(LOUVER_ANGLE))
    boundary(ac + "_outlet", BoundaryType="inlet", BoundarySubType="uniformVelocityInlet",
             VelocityIsCartesian=True, Ux="0 m/s", Uy="{:.5f} m/s".format(forward),
             Uz="{:.5f} m/s".format(-down), ThermalBoundaryType="fixedValue",
             Temperature=kelvin(SUPPLY_TEMP), TurbulenceIntensityPercentage="10",
             TurbulenceLengthScale="6 mm")
    # 吸込口を圧力一定にすると一部の空気が吹き戻されるので、全面均一の風速で吸い込ませる。
    # 吸込側は吹出側より少し冷たく密度が高いので、質量が釣り合うように体積流量を補正する
    intake_area = sum(air.Shape.getElement(f).Area for f in patches[ac + "_inlet"]) / 1e6
    suction = AIRFLOW / 60.0 / intake_area * (TARGET_TEMP + 273.15) / (SUPPLY_TEMP + 273.15)
    boundary(ac + "_inlet", BoundaryType="outlet", BoundarySubType="uniformVelocityOutlet",
             VelocityIsCartesian=True, Ux="0 m/s", Uy="0 m/s", Uz="{:.6f} m/s".format(-suction),
             Temperature=kelvin(TARGET_TEMP))
    reference = boundary("pressure_ref", BoundaryType="outlet",
                         BoundarySubType="staticPressureOutlet", Pressure="100 kPa",
                         Temperature=kelvin(TARGET_TEMP))

    for name, u_value in ([(window.name, window.u_value) for window in ROOM.windows]
                          + [(wall, ROOM.wall_u_value) for wall in ROOM.outer_walls]):
        boundary(name, BoundaryType="wall", BoundarySubType="fixedWall",
                 ThermalBoundaryType="heatTransferCoeff", Temperature=kelvin(OUTDOOR_TEMP),
                 HeatTransferCoeff="{:.4f} W/m^2/K".format(outside_coefficient(u_value)))
    for fan in FANS:
        # 吹出口の温度は、tune_case で「吸込口の平均温度と同じ」に置き換える
        out, into = ({"U" + axis: "{:.6f} m/s".format(v) for axis, v in zip("xyz", velocity)}
                     for velocity in fan.velocity(ROOM))
        opening = sorted(fan.openings(ROOM)[fan.name + "_outlet"].lengths())[1]
        boundary(fan.name + "_outlet", BoundaryType="inlet", BoundarySubType="uniformVelocityInlet",
                 VelocityIsCartesian=True, ThermalBoundaryType="fixedValue",
                 Temperature=kelvin(TARGET_TEMP), TurbulenceIntensityPercentage="10",
                 TurbulenceLengthScale="{:.1f} mm".format(0.07 * opening), **out)
        boundary(fan.name + "_inlet", BoundaryType="outlet", BoundarySubType="uniformVelocityOutlet",
                 VelocityIsCartesian=True, Temperature=kelvin(TARGET_TEMP), **into)
    infrared = {}   # 前の面から赤外線で出す熱 {境界名: W/m2}。add_radiation で設定する
    for heater in HEATERS:
        # 赤外線で前へ出す分を除いた残りを、表面全体に面積で割り振る
        areas = {name: sum(air.Shape.getElement(f).Area for f in patches[name]) / 1e6
                 for name in heater.boundary_names(ROOM)}
        beam = heater.power * heater.radiant if RADIATION else 0.0
        for name, area in areas.items():
            if beam and name in heater.openings(ROOM):
                infrared[name] = beam / area
            boundary(name, BoundaryType="wall", BoundarySubType="fixedWall", ThermalBoundaryType="totalPower",
                     Power="{:.3f} W".format((heater.power - beam) * area / sum(areas.values())))
    for name in list(patches):
        boundary(name, BoundaryType="wall", BoundarySubType="fixedWall",
                 ThermalBoundaryType="zeroGradient")
    return reference, infrared, {"outlet_area_m2": outlet_area, "Uy": forward, "Uz": -down, "suction": suction}


def add_mesh(analysis, doc, air):
    from CfdOF.Mesh import CfdMesh, CfdMeshRefinement

    names = dict(air.BoundaryNames)

    def faces(*wanted):
        return tuple(f for f, n in names.items() if n in wanted)

    mesh = CfdMesh.makeCfdMesh("RoomMesh")
    analysis.addObject(mesh)
    mesh.Part = air
    mesh.MeshUtility = "snappyHexMesh"
    mesh.CharacteristicLengthMax = "{} mm".format(BASE_CELL)
    point = point_in_air()
    mesh.PointInMesh = {axis: "{} mm".format(value) for axis, value in zip("xyz", point[::2])}
    mesh.NumberOfProcesses = CORES

    def refine(label, refs, relative_length, thickness=0, layers=0, internal=False):
        ref = CfdMeshRefinement.makeCfdMeshRefinement(mesh, label)
        ref.Internal = internal
        ref.RelativeLength = relative_length
        ref.ShapeRefs = [refs]
        if not internal:
            ref.RefinementThickness = "{} mm".format(thickness)
            ref.NumberLayers = layers
            ref.ExpansionRatio = 1.3
        return ref

    def box(label, x0, x1, y0, y1, z0, z1):
        solid = doc.addObject("Part::Box", label)
        solid.Length, solid.Width, solid.Height = x1 - x0, y1 - y0, z1 - z0
        solid.Placement.Base = FreeCAD.Vector(x0, y0, z0)
        solid.ViewObject.Visibility = False
        return solid

    # 1/8 = 10 mm, 1/4 = 20 mm, 1/2 = 40 mm（BASE_CELL が 80 mm のとき）
    ac = ROOM.aircon.name
    refine("Refine_outlet", (air, faces(ac + "_outlet", ac + "_inlet")), 0.125, thickness=30)
    refine("Refine_unit", (air, faces(ac + "_body")), 0.25, thickness=30)
    refine("Refine_walls", (air, faces("floor", "ceiling", "wall_x0", "wall_x1", "wall_y1",
                                       *WINDOWS)), 0.5, layers=3)
    # 室内機の付いた壁に層を付けると、すぐそばの吹出口の格子が押されてずれるので付けない
    refine("Refine_unit_wall", (air, faces("wall_y0", "pressure_ref")), 0.5)
    outlet = air.Shape.getElement(faces(ac + "_outlet")[0]).BoundBox
    near = box("JetNear", outlet.XMin - 60, outlet.XMax + 60, outlet.YMin - 60,
               outlet.YMax + 400, outlet.ZMin - 600, outlet.ZMin)
    far = box("JetFar", outlet.XMin - 250, outlet.XMax + 250, 0, outlet.YMax + 1500,
              0, outlet.ZMin)
    doc.recompute()
    refine("Refine_jet_near", (near, ("Solid1",)), 0.25, internal=True)
    refine("Refine_jet_far", (far, ("Solid1",)), 0.5, internal=True)

    for item in ROOM.objects:
        active = isinstance(item, (Fan, Heater))   # 風や熱を出すものは、まわりも細かくする
        refine("Refine_" + item.name, (air, faces(*item.boundary_names(ROOM))),
               object_cell(item, 0.25 if active else 0.5), thickness=30 if active else 0)
    for fan in FANS:   # 吹出口の前 1 m
        edges = list(fan.openings(ROOM)[fan.name + "_outlet"])
        for axis in range(3):
            edges[2 * axis] -= 60
            edges[2 * axis + 1] += 60
        edges[2 * "xyz".index(fan.facing[1]) + (fan.facing[0] == "+")] += 1000 if fan.facing[0] == "+" else -1000
        ahead = box("Jet_" + fan.name, *edges)
        doc.recompute()
        refine("Refine_jet_" + fan.name, (ahead, ("Solid1",)), 0.5, internal=True)
    return mesh


def object_cell(item, coarsest):
    """置くもののまわりのメッシュ幅（BASE_CELL に対する比）。いちばん薄い方向に2つ以上並ぶ細かさにする。"""
    thinnest = min(item.bounds(ROOM).lengths())
    for relative in (0.5, 0.25, 0.125):
        if relative <= coarsest and BASE_CELL * relative * 2 <= thinnest:
            return relative
    raise ValueError("{}: 薄すぎてメッシュで表せません（{:.0f} mm 以上に{}してください）".format(
        item.name, BASE_CELL / 4, "するか、-Fast を外" if FAST else ""))


def align_grid(mesh_dir, air):
    """メッシュの元になる格子を、吹出口と窓の縁に格子線が重なる位置へずらす。

    snappyHexMesh は同じ平面の中で区切った面の縁をいちばん近い格子線に寄せるため、
    ずらさないと吹出口や窓の面積が数 % 変わってしまう。
    """
    edges = {"X": [], "Y": [], "Z": []}   # 軸ごとの (縁の位置, その場所のメッシュ幅)
    for face, name in dict(air.BoundaryNames).items():
        size = {ROOM.aircon.name + "_outlet": BASE_CELL / 8}.get(name, BASE_CELL / 2 if name in WINDOWS else None)
        if size is None:
            continue
        bb = air.Shape.getElement(face).BoundBox
        for axis in edges:
            low, high = getattr(bb, axis + "Min"), getattr(bb, axis + "Max")
            if high - low > 1e-6:
                edges[axis] += [(low, size), (high, size)]

    def misfit(offset, lines):
        # 小さいメッシュの場所（吹出口）ほど正確に合わせる
        return sum((abs((p - offset + s / 2) % s - s / 2) / s) ** 2 * (BASE_CELL / s) for p, s in lines)

    path = os.path.join(mesh_dir, "system", "blockMeshDict")
    with open(path, encoding="utf-8") as f:
        text = f.read()
    room = air.Shape.BoundBox
    for axis, lines in edges.items():
        offset = min((step * 0.5 for step in range(int(BASE_CELL * 2))), key=lambda o: misfit(o, lines))
        start = offset - 6 * BASE_CELL
        cells = math.ceil((getattr(room, axis + "Max") - start) / BASE_CELL) + 4
        low = axis.lower()
        for key, value in ((low + "Min", start / 1000), (low + "Max", (start + cells * BASE_CELL) / 1000),
                           ("cells" + axis, cells)):
            text, count = re.subn(r"(?m)^{}\s+[-\d.e]+;".format(key), "{}    {};".format(key, value), text)
            if count != 1:
                raise RuntimeError("blockMeshDict の {} を変更できませんでした".format(key))
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


MONITORS = """functions
{
    returnT    // 吸込口の平均温度（流量で重み付け）
    {
        type surfaceFieldValue; libs ("libfieldFunctionObjects.so");
        writeControl timeStep; writeInterval 10; log no; writeFields no;
        select patch; patch <ac>_inlet; operation average; weightField phi; fields (T);
    }
    inflow     // 吹出口・吸込口を通る空気の量 [kg/s]
    {
        type surfaceFieldValue; libs ("libfieldFunctionObjects.so");
        writeControl timeStep; writeInterval 10; log no; writeFields no;
        select patch; patch <ac>_outlet; operation sum; fields (phi);
    }
    outflow { $inflow; patch <ac>_inlet; }
    roomT      // 部屋全体の平均温度
    {
        type volFieldValue; libs ("libfieldFunctionObjects.so");
        writeControl timeStep; writeInterval 10; log no; writeFields no;
        select all; operation volAverage; fields (T);
    }
    heatLoss   // 壁と窓から逃げる熱（負の値）と、熱源が出す熱（正の値）。ふく射も含むが、
               // ヒーターが前へ出す赤外線（conditions.json の heater_infrared_W）だけは含まない
    {
        type wallHeatFlux; libs ("libfieldFunctionObjects.so"); log no;
        executeControl timeStep; executeInterval 50; writeControl timeStep; writeInterval 50;
        patches (<heat>);
    }
    points     // 部屋の中央の、床から 0.1 / 0.6 / 1.1 / 1.7 / 2.3 m（置いたものの中は除く）
    {
        type probes; libs ("libsampling.so"); writeControl timeStep; writeInterval 10; log no;
        fields (T U);
        probeLocations (<points>);
    }
}
"""


def monitors():
    x, y = ROOM.width / 2, ROOM.depth / 2
    points = [(x, y, z) for z in (0.1, 0.6, 1.1, 1.7, 2.3) if z < ROOM.height
              and not any(item.bounds(ROOM).holds([v * 1000 for v in (x, x, y, y, z, z)]) for item in ROOM.solids())]
    heat = [*WINDOWS, *ROOM.outer_walls, *(name for heater in HEATERS for name in heater.boundary_names(ROOM))]
    return (MONITORS.replace("<ac>", ROOM.aircon.name).replace("<heat>", " ".join(heat))
            .replace("<points>", " ".join("({:g} {:g} {:g})".format(*point) for point in points)))


def tune_case(case_dir):
    """CfdOF が書いたケースに、温度と熱収支の監視を加え、圧力の繰り返しを減らして速くする。

    送風機の吹出口の温度は、CfdOF の画面にない条件（吸込口の平均温度と同じ）に置き換える。
    """
    path = os.path.join(case_dir, "system", "controlDict")
    with open(path, encoding="utf-8") as f:
        text = f.read()
    text, count = re.subn(r"functions\s*\{\s*\}", lambda _: monitors(), text)
    if count != 1:
        raise RuntimeError("controlDict の functions を置き換えられませんでした")
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)

    path = os.path.join(case_dir, "system", "fvSolution")
    with open(path, encoding="utf-8") as f:
        text = f.read()
    text, count = re.subn(r"nNonOrthogonalCorrectors 5;", "nNonOrthogonalCorrectors 1;", text)
    if count != 1:
        raise RuntimeError("fvSolution の設定を変更できませんでした")
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)

    path = os.path.join(case_dir, "0", "T")
    with open(path, encoding="utf-8") as f:
        text = f.read()
    for fan in FANS:
        same = ("{0}_outlet\n    {{\n        type        outletMappedUniformInlet;\n"
                "        outletPatch {0}_inlet;\n        value       uniform {1};\n    }}").format(
                    fan.name, TARGET_TEMP + 273.15)
        text, count = re.subn(r"\b{}_outlet\s*\{{[^}}]*\}}".format(fan.name), lambda _: same, text)
        if count != 1:
            raise RuntimeError("{} の吹出温度を設定できませんでした".format(fan.name))
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def let_windows_choose_cores(script):
    """プロセスを決まったコアに固定する設定を外す。

    CfdOF の標準では速いコアと省電力コアに混ぜて固定され、全体がいちばん遅いコアに合わせて待つので、
    1.5 倍ほど時間がかかる。
    """
    with open(script, encoding="utf-8") as f:
        text, count = re.subn(r"& mpiexec .*?-np ", "& mpiexec -np ", f.read())
    if count != 1:
        raise RuntimeError("{} のコアの割り当てを変更できませんでした".format(os.path.basename(script)))
    with open(script, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


FOAM_HEADER = """FoamFile
{{
    format      ascii;
    class       {};
    object      {};
}}

"""


def add_radiation(case_dir, air, infrared):
    """CfdOF が書いたケースに、CfdOF の画面にないふく射の設定を加える。"""
    def write(folder, name, body, kind="dictionary"):
        with open(os.path.join(case_dir, folder, name), "w", encoding="utf-8", newline="\n") as f:
            f.write(FOAM_HEADER.format(kind, name) + body)

    def edit(path, change):
        with open(path, encoding="utf-8") as f:
            text = change(f.read())
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)

    if os.path.exists(os.path.join(case_dir, "constant", "fvModels")):
        raise RuntimeError("fvModels がすでにあるので、ふく射の設定を加えられません")
    write("constant", "fvModels", 'radiation\n{\n    type radiation;\n    libs ("libradiationModels.so");\n}\n')
    # 面の温度は毎回少しずつしか動かさないので、ふく射も毎回計算する（solverFreq 1）
    write("constant", "radiationProperties",
          "radiationModel  viewFactor;\n\nviewFactorCoeffs\n{\n    smoothing           true;\n"
          "    constantEmissivity  true;\n}\n\nsolverFreq  1;\n\n"
          "absorptionEmissionModel none;\nscatterModel none;\nsootModel none;\n")

    # 面の温度: ふく射で出入りする熱も合わせて決まるようにする
    # （qrPrevious を省くと、OpenFOAM 12 の不具合で計算が始まってすぐ止まる）
    balance = ("        qr              qr;\n        qrPrevious      uniform 0;\n"
               "        relaxation      {};\n").format(WALL_RELAXATION)
    names = []

    def couple(match):
        name, body = match.groups()
        names.append(name)
        if re.search(r"type\s+zeroGradient;", body):   # 熱を通さない面
            body = ("        type            externalWallHeatFluxTemperature;\n        mode            flux;\n"
                    "        q               uniform 0;\n        kappaMethod     fluidThermo;\n" + balance
                    + "        value           $internalField;\n")
        elif re.search(r"type\s+externalWallHeatFluxTemperature;", body):   # 熱が逃げる面と熱源
            body = re.sub(r"(?m)^(\s*value\s)", lambda m: balance + m.group(1), body, count=1)
        return "    {}\n    {{\n{}    }}".format(name, body)

    def couple_all(text):
        head, tail = text.split("boundaryField", 1)
        return head + "boundaryField" + re.sub(r"(?m)^    (\w+)\s*\{\n([^}]*)^    \}", couple, tail)

    edit(os.path.join(case_dir, "0", "T"), couple_all)
    areas = {}
    for face, name in dict(air.BoundaryNames).items():
        areas[name] = areas.get(name, 0.0) + air.Shape.getElement(face).Area / 1e6
    if set(names) - {"defaultFaces"} != set(areas):
        raise RuntimeError("温度の境界を読み取れませんでした: {}".format(names))

    # ふく射の熱流 qr。面をすべて入れて、部屋を閉じた箱にする。
    # qro は「外からその面に当たる赤外線」（符号は逆）なので、ほぼはね返す面に当てて、前へ出る赤外線にする
    mirrors = {"pressure_ref"}
    for item in ROOM.solids():
        mirrors.update(item.openings(ROOM))
    write("0", "qr", "dimensions      [1 0 -3 0 0 0 0];\n\ninternalField   uniform 0;\n\nboundaryField\n{\n" + "".join(
        "    {}\n    {{\n        type            greyDiffusiveRadiationViewFactor;\n"
        "        emissivityMode  lookup;\n        emissivity      uniform {};\n"
        "        qro             uniform {:.4f};\n        value           uniform 0;\n    }}\n".format(
            name, MIRROR_EMISSIVITY if name in mirrors else EMISSIVITY, 0.0 - infrared.get(name, 0.0))
        for name in names) + "}\n", "volScalarField")

    # メッシュの面を RADIATION_PATCH くらいの大きさにまとめる（境界ごとに、まとめたあとの面の数で指定する）
    write("system", "viewFactorsDict",
          "writeFacesAgglomeration false;\nmaxDynListLength 100000000;\n\n" + "".join(
              "{}\n{{\n    nFacesInCoarsestLevel {};\n    featureAngle 10;\n}}\n".format(
                  name, max(8, round(area / RADIATION_PATCH ** 2))) for name, area in areas.items()))

    # 領域を分けたあと、計算の前に、面のまとめと形態係数の計算を加える
    def prepare(text):
        line = "runParallel $NPROC renumberMesh -overwrite\n"
        if text.count(line) != 1:
            raise RuntimeError("Allrun.ps1 に、ふく射の準備を加えられませんでした")
        return text.replace(line, line + "\n# Group boundary faces and calculate view factors for radiation\n"
                            "runParallel $NPROC faceAgglomerate\nrunParallel $NPROC viewFactorsGen\n")

    edit(os.path.join(case_dir, "Allrun.ps1"), prepare)


def main():
    FreeCADGui.activateWorkbench("CfdOFWorkbench")
    from CfdOF import CfdAnalysis, CfdTools
    from CfdOF.Mesh import CfdMeshTools
    from CfdOF.Solve import (CfdCaseWriterFoam, CfdFluidMaterial, CfdInitialiseFlowField,
                             CfdPhysicsSelection, CfdSolverFoam)

    if not ROOM.aircon:
        raise ValueError("{}: 室内機のない部屋の暖房は計算できません".format(ROOM.name))
    doc = FreeCAD.newDocument(ROOM.name)
    air = add_air(doc, ROOM, {"pressure_ref": pressure_reference()})
    doc.saveAs(os.path.join(OUT_DIR, NAME + ".FCStd"))

    analysis = CfdAnalysis.makeCfdAnalysis("CfdAnalysis")
    CfdTools.setActiveAnalysis(analysis)
    analysis.OutputPath = OUT_DIR

    physics = CfdPhysicsSelection.makeCfdPhysicsSelection()
    analysis.addObject(physics)
    physics.Time = "Steady"
    physics.Flow = "NonIsothermal"
    physics.Turbulence = "RANS"
    physics.TurbulenceModel = "kOmegaSST"
    physics.gx, physics.gy, physics.gz = "0 m/s^2", "0 m/s^2", "-9.81 m/s^2"

    fluid = CfdFluidMaterial.makeCfdFluidMaterial("Air")
    analysis.addObject(fluid)
    fluid.Material = {
        "CardName": "AirCompressible", "Name": "Air", "Type": "Compressible",
        "Cp": "1004.703 J/kg/K", "MolarMass": "0.0289643897748887 kg/mol",
        "SutherlandRefTemperature": "273.15 K", "SutherlandRefViscosity": "1.716e-5 kg/m/s",
        "SutherlandTemperature": "110.4 K",
    }

    reference, infrared, jet = add_boundaries(analysis, air)

    init = CfdInitialiseFlowField.makeCfdInitialFlowField()
    analysis.addObject(init)
    init.PotentialFlow = False
    init.UseOutletPValue = True
    init.BoundaryP = reference
    init.Temperature = kelvin(TARGET_TEMP)
    init.k = "0.005 m^2/s^2"
    init.omega = "5 1/s"

    mesh = add_mesh(analysis, doc, air)

    solver = CfdSolverFoam.makeCfdSolverFoam()
    analysis.addObject(solver)
    solver.Parallel = True
    solver.ParallelCores = CORES
    solver.MaxIterations = MAX_ITERATIONS
    solver.SteadyWriteInterval = 500 if MAX_ITERATIONS % 500 == 0 else MAX_ITERATIONS   # 最後の結果を必ず残す
    solver.PurgeWrite = 2
    solver.ConvergenceTol = 1e-5   # 残差だけで早く止まらないよう厳しくし、温度の落ち着きで判断する
    doc.recompute()

    CfdMeshTools.CfdMeshTools(mesh).writeMesh()
    align_grid(os.path.join(OUT_DIR, mesh.CaseName), air)
    CfdCaseWriterFoam.CfdCaseWriterFoam(analysis).writeCase()
    tune_case(os.path.join(OUT_DIR, solver.InputCaseName))
    let_windows_choose_cores(os.path.join(OUT_DIR, mesh.CaseName, "Allmesh.ps1"))
    let_windows_choose_cores(os.path.join(OUT_DIR, solver.InputCaseName, "Allrun.ps1"))
    if RADIATION:
        add_radiation(os.path.join(OUT_DIR, solver.InputCaseName), air, infrared)
    doc.save()

    with open(os.path.join(OUT_DIR, "conditions.json"), "w", encoding="utf-8") as f:
        json.dump({
            "outdoor_temp_C": OUTDOOR_TEMP, "target_temp_C": TARGET_TEMP,
            "supply_temp_C": SUPPLY_TEMP, "airflow_m3_min": AIRFLOW,
            "louver_angle_deg": LOUVER_ANGLE, "base_cell_mm": BASE_CELL,
            "max_iterations": MAX_ITERATIONS, "jet": jet,
            "radiation": RADIATION, "emissivity": EMISSIVITY if RADIATION else None,
            "heater_infrared_W": {heater.name: heater.power * heater.radiant if RADIATION else 0.0
                                  for heater in HEATERS},
            "room": ROOM.describe(),
            # 以下は view_results.py が図を描くのに使う
            "ac_outlet_mm": ROOM.aircon.openings(ROOM)[ROOM.aircon.name + "_outlet"]._asdict(),
            "window_patches": WINDOWS,
            "solid_patches": [name for item in ROOM.solids() for name in item.boundary_names(ROOM)],
        }, f, ensure_ascii=False, indent=2)


os.makedirs(OUT_DIR, exist_ok=True)
STATUS = os.path.join(OUT_DIR, "setup_status.txt")
try:
    main()
    result = "ok"
except Exception:
    result = traceback.format_exc()
with open(STATUS, "w", encoding="utf-8") as f:
    f.write(result)
print("設定の作成: " + result)
