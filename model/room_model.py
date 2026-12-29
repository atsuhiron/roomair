"""部屋・窓・室内機・置くもののクラスと、そこから「空気領域」を作る処理。

部屋の内容を変えるときは rooms.py を編集する（このファイルは変えなくてよい）。

座標系（部屋ごと。原点は床の角）:
    x = 幅方向, y = 奥行方向, z = 高さ方向（上向き）
    FreeCAD の「正面」視点で見える面が y=0 の壁（wall_y0）

寸法と位置の入力はすべてメートル。置くものの x, y, z は、箱の角（それぞれ小さい側）の位置。

境界名（CFD で条件を割り当てる単位）:
    floor, ceiling, wall_x0 (x=0), wall_x1 (x=幅), wall_y0 (y=0), wall_y1 (y=奥行)
    窓             <name>
    置物・熱源     <name>（赤外線を前へ出す熱源は、その面だけ <name>_front）
    室内機・送風機 <name>_inlet（吸込口）, <name>_outlet（吹出口）, <name>_body（それ以外の面）
"""

import json
import math
import os
import re
from dataclasses import asdict, dataclass, field
from itertools import combinations
from typing import NamedTuple

import FreeCAD
import Part

MM = 1000.0   # FreeCAD の内部単位は mm
TOL = 1e-6    # 位置の判定の許容差（mm）

WALLS = ("wall_x0", "wall_x1", "wall_y0", "wall_y1")
SIDES = ("-x", "+x", "-y", "+y", "-z", "+z")


class Bounds(NamedTuple):
    """軸に沿った直方体の範囲（mm）。どれか1方向の厚みが 0 なら長方形の面を表す。"""
    x0: float
    x1: float
    y0: float
    y1: float
    z0: float
    z1: float

    def side(self, direction):
        """直方体の1つの面。direction は "+x" のように外向きの方向で指定する。"""
        axis = "xyz".index(direction[1])
        values = list(self)
        position = values[2 * axis + (direction[0] == "+")]
        values[2 * axis] = values[2 * axis + 1] = position
        return Bounds(*values)

    def lengths(self):
        return self.x1 - self.x0, self.y1 - self.y0, self.z1 - self.z0

    def area(self):
        a, b = sorted(self.lengths())[1:]
        return a * b

    def holds(self, other, tol=TOL):
        """other がこの範囲に収まっているか。"""
        return all(self[i] - tol <= other[i] and other[i + 1] <= self[i + 1] + tol
                   for i in (0, 2, 4))

    def near(self, other, gap=0.0):
        """other と gap 以内に近づいているか（gap=0 なら接触・重なり、負なら重なりだけ）。"""
        return all(max(self[i], other[i]) <= min(self[i + 1], other[i + 1]) + gap
                   for i in (0, 2, 4))

    def contact_area(self, other):
        """この面のうち、other が接してふさいでいる部分の面積（mm^2）。"""
        if not self.near(other, TOL):
            return 0.0
        return Bounds(*(limit(self[i], other[i]) for i, limit in enumerate((max, min) * 3))).area()

    def solid(self):
        return Part.makeBox(*self.lengths(), FreeCAD.Vector(self.x0, self.y0, self.z0))

    def face(self):
        x0, x1, y0, y1, z0, z1 = self
        if z0 == z1:
            corners = [(x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0)]
        else:
            corners = [(x0, y0, z0), (x1, y1, z0), (x1, y1, z1), (x0, y0, z1)]
        return Part.Face(Part.makePolygon([FreeCAD.Vector(*c) for c in corners + corners[:1]]))


def bounds_of(shape):
    bb = shape.BoundBox
    return Bounds(bb.XMin, bb.XMax, bb.YMin, bb.YMax, bb.ZMin, bb.ZMax)


@dataclass(kw_only=True)
class Window:
    """窓。厚みは付けず、壁の面を窓の形に分割する（CFD で窓だけ別の熱の条件にするため）。"""
    name: str
    wall: str                     # 付いている壁（WALLS のどれか）
    width: float
    height: float
    side: float | None = None     # 窓の端の位置: wall_y0 / wall_y1 なら x、wall_x0 / wall_x1 なら y の
    #                               小さい側。None なら壁の中央
    bottom: float | None = None   # 床から窓の下端までの高さ。None なら壁の中央
    u_value: float = 6.0          # 熱貫流率 [W/m2K]。単層ガラスで約 6、複層ガラスなら 2〜3.5

    def bounds(self, room):
        if self.wall not in WALLS:
            raise ValueError("{}: wall は {} のどれかにしてください".format(self.name, ", ".join(WALLS)))
        wall = room.surfaces()[self.wall]
        along_y = self.wall.startswith("wall_x")
        length = wall.lengths()[1 if along_y else 0]
        w, h = self.width * MM, self.height * MM
        s0 = (length - w) / 2 if self.side is None else self.side * MM
        z0 = (wall.z1 - h) / 2 if self.bottom is None else self.bottom * MM
        if along_y:
            return Bounds(wall.x0, wall.x1, s0, s0 + w, z0, z0 + h)
        return Bounds(s0, s0 + w, wall.y0, wall.y1, z0, z0 + h)


class RoomObject:
    """部屋の中にある箱の共通部分。種類ごとのクラスがこれを受け継ぐ。"""

    def bounds(self, room):
        """箱の範囲（mm）。"""
        raise NotImplementedError

    def openings(self, room):
        """箱の表面のうち、空気や赤外線が出入りする面 {境界名: 範囲}。"""
        return {}

    def body_name(self):
        """それ以外の表面の境界名。"""
        return self.name

    def boundary_names(self, room):
        return [*self.openings(room), self.body_name()]


@dataclass(kw_only=True)
class AirConditioner(RoomObject):
    """壁掛けの室内機。wall_y0 の天井寄りに付き、前面は +y（部屋の奥）を向く。

    天面全体が吸込口、底面の前寄りの横長の開口が吹出口。
    """
    name: str = "ac"
    width: float                  # x
    height: float                 # z
    depth: float                  # y（壁から前面まで）
    x: float | None = None        # 本体の x=0 側の端の位置。None なら壁の中央
    ceiling_gap: float            # 天井と本体上面のすき間
    outlet_width: float           # 吹出口の x 方向の長さ（本体の中央に置く）
    outlet_depth: float           # 吹出口の y 方向の幅
    outlet_front_margin: float    # 本体前面から吹出口までの距離

    def bounds(self, room):
        w = self.width * MM
        x0 = (room.width * MM - w) / 2 if self.x is None else self.x * MM
        z1 = (room.height - self.ceiling_gap) * MM
        return Bounds(x0, x0 + w, 0.0, self.depth * MM, z1 - self.height * MM, z1)

    def openings(self, room):
        box = self.bounds(room)
        center, half = (box.x0 + box.x1) / 2, self.outlet_width * MM / 2
        front = box.y1 - self.outlet_front_margin * MM
        outlet = Bounds(center - half, center + half, front - self.outlet_depth * MM, front,
                        box.z0, box.z0)
        return {self.name + "_inlet": box.side("+z"), self.name + "_outlet": outlet}

    def body_name(self):
        return self.name + "_body"


@dataclass(kw_only=True)
class PlacedObject(RoomObject):
    """位置 (x, y, z) を指定して置く箱。壁に付けるものは、すき間を空けずにぴったり付ける。"""
    name: str
    width: float                  # x 方向の長さ
    depth: float                  # y 方向の長さ
    height: float                 # z 方向の長さ
    x: float
    y: float
    z: float = 0.0                # 床から底面までの高さ（0 なら床に置く）

    def bounds(self, room):
        x0, y0, z0 = self.x * MM, self.y * MM, self.z * MM
        return Bounds(x0, x0 + self.width * MM, y0, y0 + self.depth * MM, z0, z0 + self.height * MM)


@dataclass(kw_only=True)
class Furniture(PlacedObject):
    """ただの置物（ベッド、棚など）。空気の流れをさえぎるだけで、熱は出さない。

    机のように下を空気が通るものは、z を上げて天板だけを浮かせて置く（脚は省略）。
    """


@dataclass(kw_only=True)
class Fan(PlacedObject):
    """送風機。後ろの面全体から吸い込み、前の面全体から同じ量・同じ温度の空気を吹き出す。

    箱の大きさは羽根の部分（ガードの大きさ）にする。スタンドは省略し、z で高さを決める。
    """
    airflow: float                # 風量 [m3/分]
    facing: str                   # 吹き出す向き: "+x", "-x", "+y", "-y", "+z"（真上）など
    tilt: float = 0.0             # 風の上下の角度 [度]。上向きが正（水平向きのときだけ使える）

    def openings(self, room):
        if self.facing not in SIDES:
            raise ValueError("{}: facing は {} のどれかにしてください".format(self.name, ", ".join(SIDES)))
        box = self.bounds(room)
        back = ("-" if self.facing[0] == "+" else "+") + self.facing[1]
        return {self.name + "_inlet": box.side(back), self.name + "_outlet": box.side(self.facing)}

    def body_name(self):
        return self.name + "_body"

    def velocity(self, room):
        """(吹出口での風速, 吸込口での風速) を (x, y, z) 成分で返す [m/s]。"""
        if self.airflow <= 0:
            raise ValueError("{}: airflow は 0 より大きくしてください".format(self.name))
        if self.tilt and (self.facing[1] == "z" or abs(self.tilt) >= 90):
            raise ValueError("{}: tilt は水平向きの送風機で、-90〜90 度の間だけ使えます".format(self.name))
        area = self.openings(room)[self.name + "_outlet"].area() / MM ** 2
        speed = self.airflow / 60.0 / area   # 面に垂直な成分。風量はこれだけで決まる
        straight = [0.0, 0.0, 0.0]
        straight["xyz".index(self.facing[1])] = speed if self.facing[0] == "+" else -speed
        out = list(straight)
        out[2] += speed * math.tan(math.radians(self.tilt))
        return tuple(out), tuple(straight)


@dataclass(kw_only=True)
class Heater(PlacedObject):
    """熱源。facing と radiant を指定すると、ハロゲンヒーターのように前へ赤外線を出す。

    power のうち radiant の割合は、facing の面から赤外線として出て、当たった面を暖める。
    残りは箱の表面全体に均等に加わり、表面の温度に応じて、空気と（弱い赤外線で）まわりの面へ伝わる。
    facing と radiant を省くと、全部がこの「残り」になる（オイルヒーター、パソコンなど）。
    """
    power: float                  # 発熱量の合計 [W]
    facing: str | None = None     # 赤外線を出す向き: "+x", "-x", "+y", "-y", "+z", "-z"
    radiant: float = 0.0          # power のうち、前へ赤外線で出る割合（0〜1）

    def openings(self, room):
        if not 0 <= self.radiant <= 1:
            raise ValueError("{}: radiant は 0〜1 にしてください".format(self.name))
        if (self.facing is None) != (self.radiant == 0):
            raise ValueError("{}: facing と radiant は両方とも指定するか、両方とも省いてください".format(self.name))
        if self.facing is None:
            return {}
        if self.facing not in SIDES:
            raise ValueError("{}: facing は {} のどれかにしてください".format(self.name, ", ".join(SIDES)))
        return {self.name + "_front": self.bounds(room).side(self.facing)}


@dataclass(kw_only=True)
class Room:
    """1つの部屋。窓・室内機・置くものを持つ。"""
    name: str
    width: float                  # x
    depth: float                  # y
    height: float                 # z
    windows: list[Window] = field(default_factory=list)
    aircon: AirConditioner | None = None
    objects: list[PlacedObject] = field(default_factory=list)
    outer_walls: tuple[str, ...] = ()   # 外に面していて熱が逃げる面（壁のほか floor, ceiling も可）
    wall_u_value: float = 1.0           # その面の熱貫流率 [W/m2K]

    # ---- 部品 ----

    def bounds(self):
        return Bounds(0.0, self.width * MM, 0.0, self.depth * MM, 0.0, self.height * MM)

    def surfaces(self):
        """部屋の6つの面 {境界名: 範囲}。"""
        box = self.bounds()
        return {"wall_x0": box.side("-x"), "wall_x1": box.side("+x"),
                "wall_y0": box.side("-y"), "wall_y1": box.side("+y"),
                "floor": box.side("-z"), "ceiling": box.side("+z")}

    def solids(self):
        """空気からくり抜くもの（室内機と、置くもの）。"""
        return ([self.aircon] if self.aircon else []) + list(self.objects)

    def openings(self):
        """面を刻む場所（窓と、空気や赤外線の出入口） {境界名: 範囲}。"""
        found = {window.name: window.bounds(self) for window in self.windows}
        for item in self.solids():
            found.update(item.openings(self))
        return found

    # ---- 入力の確認 ----

    def check(self):
        names = [*self.surfaces(), *(window.name for window in self.windows)]
        for item in self.solids():
            names += item.boundary_names(self)
        for name in names:
            if not re.fullmatch(r"[A-Za-z]\w*", name, re.ASCII):
                raise ValueError("名前は半角の英字で始め、英数字と _ だけにしてください: {}".format(name))
            if names.count(name) > 1:
                raise ValueError("同じ名前が2つあります: {}".format(name))
        for name in self.outer_walls:
            if name not in self.surfaces():
                raise ValueError("outer_walls に部屋の面ではない名前があります: {}".format(name))

        if self.aircon and self.aircon.ceiling_gap <= 0:
            raise ValueError("ceiling_gap は 0 より大きくしてください（天面の吸込口がふさがります）")
        room = self.bounds()
        boxes = [(item.name, item.bounds(self)) for item in self.solids()]
        for item, (name, box) in zip(self.solids(), boxes):
            if min(box.lengths()) <= 0:
                raise ValueError("{}: 幅・奥行・高さは 0 より大きくしてください".format(name))
            if not room.holds(box):
                raise ValueError("{}: 部屋からはみ出しています {}".format(name, box))
            for opening, area in item.openings(self).items():
                if not box.holds(area):
                    raise ValueError("{}: 箱の面からはみ出しています {}".format(opening, area))
            if isinstance(item, Fan):
                item.velocity(self)
            if isinstance(item, Heater) and item.power <= 0:
                raise ValueError("{}: power は 0 より大きくしてください".format(name))
        for (name_a, a), (name_b, b) in combinations(boxes, 2):
            if a.near(b, gap=-TOL):
                raise ValueError("{} と {} が重なっています".format(name_a, name_b))

    # ---- 形状 ----

    def air(self, extra=None):
        """空気領域の (立体, 面の順に並べた境界名) を返す。

        部屋の箱から室内機や置くものをくり抜き、窓と空気の出入口の面を刻む。
        extra に {境界名: 範囲} を渡すと、その面も刻む（CFD の設定用）。
        """
        self.check()
        openings = {**self.openings(), **(extra or {})}
        shape = self.bounds().solid()
        if self.solids():
            shape = shape.cut([item.bounds(self).solid() for item in self.solids()])
        if openings:
            shape = shape.generalFuse([area.face() for area in openings.values()])[0]
        if len(shape.Solids) != 1:
            raise ValueError("空気が {} つに分かれています。置いたもので囲まれた空間がないか確かめてください"
                             .format(len(shape.Solids)))
        shape = shape.Solids[0]

        # 面はすべて軸に沿った平面なので、位置だけで名前が決まる。窓と出入口を先に調べる
        regions = [*openings.items(), *self.surfaces().items()]
        for item in self.solids():
            regions += [(item.body_name(), item.bounds(self).side(side)) for side in SIDES]
        names = []
        for face in shape.Faces:
            place = bounds_of(face)
            name = next((name for name, area in regions if area.holds(place)), None)
            if name is None:
                raise RuntimeError("どの境界にも当たらない面があります: {}".format(place))
            names.append(name)

        # はみ出しや重なりがあると、刻んだ面の面積が設定と合わなくなる。
        # ただし、窓の前に置いたものが窓の一部をふさぐのは認める
        covered = self.covered_windows()
        for name, area in openings.items():
            actual = sum(f.Area for f, n in zip(shape.Faces, names) if n == name)
            if abs(actual - (area.area() - covered.get(name, 0.0))) > 1.0:  # mm^2
                raise ValueError("{}: 壁からはみ出しているか、ほかのもので一部がふさがれています".format(name))
            if actual < 1.0:
                raise ValueError("{}: 置いたもので全体がふさがれています".format(name))
        return shape, names

    def covered_windows(self):
        """置いたものが接してふさいでいる窓 {窓の名前: ふさがれた面積 (mm^2)}。"""
        covered = {}
        for window in self.windows:
            area = sum(window.bounds(self).contact_area(item.bounds(self)) for item in self.objects)
            if area > 0:
                covered[window.name] = area
        return covered

    def describe(self):
        """設定を JSON に書ける形で返す。"""
        data = asdict(self)
        for entry, item in zip(data["objects"], self.objects):
            entry["type"] = type(item).__name__
        return data


# ---- FreeCAD のモデル ----

WALL_COLOR = (0.85, 0.85, 0.85)


def boundary_colors(room):
    """画面表示用の色 {境界名: 色}（GUI で実行したときだけ使う）。"""
    colors = {"floor": (0.80, 0.70, 0.55), "ceiling": (0.95, 0.95, 0.95)}
    colors.update({window.name: (0.30, 0.80, 0.70) for window in room.windows})
    for item in room.solids():
        body = {Furniture: (0.65, 0.50, 0.35), Heater: (1.00, 0.55, 0.10)}
        colors[item.body_name()] = body.get(type(item), (0.55, 0.55, 0.55))
        for name in item.openings(room):
            # 吸込口と、赤外線を出す面は赤、吹出口は青
            colors[name] = (0.20, 0.45, 0.95) if name.endswith("_outlet") else (0.90, 0.25, 0.20)
    return colors


def add_air(doc, room, extra=None):
    """ドキュメントに空気領域を加える。面の名前は BoundaryNames（面番号 → 境界名）に入れる。"""
    shape, names = room.air(extra)
    air = doc.addObject("Part::Feature", "AirVolume")
    air.Label = room.name + "_air"
    air.Shape = shape
    air.addProperty("App::PropertyMap", "BoundaryNames", "CFD", "面番号 → CFD 境界名")
    air.BoundaryNames = {"Face{}".format(i + 1): name for i, name in enumerate(names)}
    doc.recompute()
    if FreeCAD.GuiUp:
        import FreeCADGui
        try:
            colors = boundary_colors(room)
            air.ViewObject.DiffuseColor = [colors.get(name, WALL_COLOR) for name in names]
            air.ViewObject.Transparency = 40
        except Exception as exc:  # 色付けは表示だけの話なので、失敗しても止めない
            print("色分けに失敗しました: {}".format(exc))
        view = FreeCADGui.getDocument(doc.Name).ActiveView
        view.viewIsometric()
        view.fitAll()
    return air


def build(room, out_dir):
    """部屋のモデルを作り、<name>.FCStd / .step / _faces.json として保存する。"""
    doc = FreeCAD.newDocument(room.name)
    air = add_air(doc, room)
    shape, faces = air.Shape, dict(air.BoundaryNames)
    faces = {key: faces[key] for key in sorted(faces, key=lambda key: int(key[4:]))}
    patches = {}
    for key, name in faces.items():
        patches.setdefault(name, []).append(key)

    os.makedirs(out_dir, exist_ok=True)
    base = os.path.join(out_dir, room.name)
    doc.saveAs(base + ".FCStd")
    shape.exportStep(base + ".step")
    with open(base + "_faces.json", "w", encoding="utf-8") as f:
        json.dump({"room": room.describe(), "faces": faces, "patches": patches},
                  f, ensure_ascii=False, indent=2)

    print("部屋: {}  幅 {} m × 奥行 {} m × 高さ {} m".format(
        room.name, room.width, room.depth, room.height))
    for item in [*room.windows, *room.solids()]:
        print("  {:<14} {:<14} x {:.1f}〜{:.1f}, y {:.1f}〜{:.1f}, z {:.1f}〜{:.1f} mm".format(
            type(item).__name__, item.name, *item.bounds(room)))
    print("空気の体積: {:.4f} m^3  (立体として正常: {})".format(shape.Volume / MM ** 3, shape.isValid()))
    for name, keys in patches.items():
        area = sum(shape.getElement(key).Area for key in keys) / MM ** 2
        print("  {:<14} {:>7.4f} m^2  {}".format(name, area, ", ".join(keys)))
    for name, area in room.covered_windows().items():
        print("注意: {} の {:.4f} m^2 が、置いたものでふさがれています".format(name, area / MM ** 2))
    print("保存先: {}".format(out_dir))
    return doc
