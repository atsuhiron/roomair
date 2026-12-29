"""部屋の内容の定義。寸法・窓・置くものを変えるときはこのファイルを編集する。

寸法と位置はすべてメートル。座標の向きは room_model.py の先頭を参照。

置くものは objects に並べる。書き方の例（数値は見本）:

    objects=[
        # ただの置物。床に置く箱
        Furniture(name="bed", width=1.0, depth=2.0, height=0.45, x=1.35, y=1.4),
        # 机は天板だけを浮かせて置く（下を空気が通る。脚は省略）
        Furniture(name="desk", width=0.6, depth=1.2, height=0.04, x=0.0, y=0.3, z=0.68),
        # 送風機。部屋の奥（+y）へ、少し上向きに吹く
        Fan(name="fan", width=0.3, depth=0.2, height=0.3, x=0.2, y=2.0, z=0.1,
            airflow=10.0, facing="+y", tilt=15),
        # ハロゲンヒーター。右（+x）へ、発熱量の 7 割を赤外線で出す
        Heater(name="heater", width=0.3, depth=0.2, height=0.5, x=0.3, y=2.8, power=800,
               facing="+x", radiant=0.7),
        # 前へ赤外線を出さない熱源（オイルヒーター、パソコンなど）は facing と radiant を省く
        Heater(name="pc", width=0.2, depth=0.4, height=0.4, x=0.1, y=0.5, power=100),
    ],

2つ目の部屋は、ROOM1 と同じ形で ROOM2 = Room(...) を書き、ROOMS に加える。
"""

from room_model import AirConditioner, Fan, Furniture, Heater, Room, Window  # noqa: F401

# Panasonic CS-282DFL。本体寸法は取扱説明書 P.22 の仕様表、吸込口が天面なのは P.4。
CS_282DFL = AirConditioner(
    width=0.780, height=0.285, depth=0.239,
    x=None,                    # 壁の中央（仮）
    ceiling_gap=0.05,          # 仮の値、要実測
    # 吹出口の寸法は推定（要実測）
    outlet_width=0.62, outlet_depth=0.09, outlet_front_margin=0.02,
)

ROOM1 = Room(
    name="room1", width=2.35, depth=3.40, height=2.46,
    windows=[   # どちらも単層ガラス。位置は壁の中央（仮）
        Window(name="window_front", wall="wall_y0", width=1.515, height=1.15),
        Window(name="window_left", wall="wall_x0", width=1.01, height=1.14),
    ],
    aircon=CS_282DFL,
    objects=[],
    outer_walls=("wall_y0", "wall_x0"),   # 窓のある2面を外壁とみなす（仮）
    wall_u_value=1.0,                     # 仮
)

ROOMS = [ROOM1]   # build_room.py が作る部屋
