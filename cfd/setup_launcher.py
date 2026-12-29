"""run_all.ps1 が FreeCAD の中で動かす入り口（直接は使わない）。

setup_heating.py を実行し、書き間違いなどで始められなかったときも理由を setup_status.txt に残して、
FreeCAD を閉じる。
"""

import os
import sys
import traceback

import FreeCAD
import FreeCADGui
from PySide import QtCore

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

try:
    import setup_heating  # noqa: F401  読み込むと設定の作成まで進む
except BaseException:
    folder = os.path.join(HERE, os.environ["ROOMAIR_CASE"])
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, "setup_status.txt"), "w", encoding="utf-8") as f:
        f.write(traceback.format_exc())


def leave():
    for name in list(FreeCAD.listDocuments()):   # 保存済みなので、確認を出さずに閉じる
        FreeCAD.closeDocument(name)
    FreeCADGui.getMainWindow().close()


QtCore.QTimer.singleShot(500, leave)