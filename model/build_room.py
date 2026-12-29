"""rooms.py に書いた部屋の「空気領域」を FreeCAD で作り、保存するスクリプト。

実行方法（PowerShell, プロジェクトのフォルダで）:
    画面で確認しながら（面を色分けして表示）:
        & "$env:LOCALAPPDATA\\Programs\\FreeCAD 26.3\\bin\\freecad.exe" model\\build_room.py
    画面なしで:
        & "$env:LOCALAPPDATA\\Programs\\FreeCAD 26.3\\bin\\freecadcmd.exe" model\\build_room.py

出力（model/out/）:
    <name>.FCStd        FreeCAD で開くモデル
    <name>.step         他の CFD ツールにも渡せる形状
    <name>_faces.json   部屋の設定と、面番号 → 境界名

部屋の寸法・窓・置くものは rooms.py、クラスの中身は room_model.py にある。
"""

import os
import sys

try:
    import FreeCAD  # noqa: F401
except ImportError:
    sys.exit("FreeCAD の Python で実行してください（freecadcmd.exe model\\build_room.py）")


def script_dir():
    # freecadcmd では __file__ が無いことがあるので、引数のパスも見る
    if "__file__" in globals():
        return os.path.dirname(os.path.abspath(__file__))
    for arg in sys.argv:
        if arg.endswith("build_room.py"):
            return os.path.dirname(os.path.abspath(arg))
    return os.getcwd()


sys.path.insert(0, script_dir())
from room_model import build  # noqa: E402
from rooms import ROOMS  # noqa: E402

for room in ROOMS:
    build(room, os.path.join(script_dir(), "out"))
