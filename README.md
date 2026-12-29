# roomair

部屋の形を Python で定義し、エアコン暖房の空気の流れと温度を計算する（FreeCAD + CfdOF + OpenFOAM、Windows 用）。

## PC の準備

次のものを、書いてある場所に入れる。場所を変えたときは `cfd\run_all.ps1` の `$FreeCAD` と `$ParaView` を直す。

| ソフト | 確認した版 | 場所 |
|---|---|---|
| [FreeCAD](https://www.freecad.org/) | 26.3 | `%LOCALAPPDATA%\Programs\FreeCAD 26.3`（現在のユーザー用に入れたときの場所） |
| [blueCFD-Core](https://bluecfd.github.io/Core/)（OpenFOAM 12 と ParaView を含む） | 2024-1 | `C:\blueCFD-Core-2024` |
| Microsoft MPI | 10.1 | `C:\Program Files\Microsoft MPI` |
| [CfdOF](https://github.com/jaheyns/CfdOF)（FreeCAD のアドオン） | 1.37.4 | `%APPDATA%\FreeCAD\v26-3\Mod\CfdOF` |

CfdOF は、FreeCAD のアドオンマネージャーから入れるか、PowerShell で次を実行する。

```powershell
git clone https://github.com/jaheyns/CfdOF "$env:APPDATA\FreeCAD\v26-3\Mod\CfdOF"
```

「スクリプトの実行が無効」と出て `run_all.ps1` が動かないときは、一度だけ次を実行する。

```powershell
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
```

PC ごとに違う設定は `cfd\local.toml` に書く。git に入れていないので、PC ごとに次の内容で作る。

```toml
CORES = 8   # 計算に使うプロセスの数
```

`CORES` は PC のコア数を目安にし、計算中にほかの作業をするときは減らす。速いコア 8 + 省電力コア 8 の PC では 16 がいちばん速く、12 で約 1 割、8 で約 4 割遅くなり、24 ではかえって遅かった。

## 使い方

1. `model\rooms.py` に、部屋の寸法・窓・家具・送風機・ヒーターを書く。
2. `cfd\setup_heating.py` に、外気温・吹出温度・風量などの条件を書く。
3. プロジェクトのフォルダで実行する。

```powershell
.\cfd\run_all.ps1 -Name room1_test -Fast
```

`-Fast` を外すと、時間をかけて細かく計算する。結果の画像は `cfd\<名前>\results` に入る。

## ファイル

| ファイル | 内容 |
|---|---|
| `model\rooms.py` | 部屋の内容（ふだん編集する） |
| `model\room_model.py` | 部屋・窓・置くもののクラス |
| `model\build_room.py` | 部屋の形だけを FreeCAD で作って確かめる |
| `cfd\setup_heating.py` | 計算の条件（ふだん編集する）と、CfdOF の設定の作成 |
| `cfd\local.toml` | PC ごとに違う設定（git に入れていない） |
| `cfd\run_all.ps1` | 設定からメッシュ・計算・画像までをまとめて実行 |
| `cfd\run_case.ps1`, `cfd\setup_launcher.py`, `cfd\view_results.py` | `run_all.ps1` が使う部品 |

計算の結果（`cfd\<名前>\`）と `model\out\` は、作り直せるうえに大きいので git に入れていない。
