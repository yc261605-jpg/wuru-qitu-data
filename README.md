# wuru-qitu-data

「誤入騎圖」固定式科技執法開放資料彙整倉庫（純開放資料檔案，不含任何應用程式原始碼或金鑰）。

## 資料檔案與結構

- `enforcement/v1/manifest.json`：資料版本日期、總筆數、涵蓋縣市數與檔案 SHA-256 雜湊值
- `enforcement/v1/points.tsv`：正規化後之固定式科技執法點位（目前共 **647 筆**，涵蓋 **12 縣市**）
- `enforcement/v1/sources.tsv`：各縣市警察局開放資料來源清單與擷取日期
- `scripts/import-enforcement.py`：官方開放資料下載、編碼與座標正規化、同路口去重及換號巡檢腳本
- `.github/workflows/update-enforcement.yml`：每月 1 日自動檢查並建立 Pull Request（供人工審核，不自動合併）
- `scripts/refresh-local.py`：在台灣網路的電腦上每月更新並建立 Pull Request（供人工審核，不自動合併）

## 每月更新方式

部分縣市網站不回應 GitHub 雲端主機的連線，因此完整更新由台灣境內的電腦排程執行 `scripts/refresh-local.py`。GitHub Actions 仍每月執行作為備援；抓不到的來源沿用上一版資料，報告會列出成功來源數。

本機排程（Windows，每月 1 日 10:00；需安裝 Python 3.12 以上與 Git，且已登入可推送本倉庫的 GitHub 帳號）：

```powershell
schtasks /Create /TN WuruQituDataRefresh /SC MONTHLY /D 1 /ST 10:00 /TR "pythonw.exe C:\path\to\wuru-qitu-data\scripts\refresh-local.py"
```

執行紀錄在 `%LOCALAPPDATA%\wuru-qitu-data\refresh.log`。

## 授權標示（政府資料開放授權條款－第 1 版）

本倉庫彙整之科技執法點位資料取自中華民國政府資料開放平臺（data.gov.tw）及各直轄市、縣（市）政府警察局開放資料，依 **[政府資料開放授權條款－第 1 版（OGDL-Taiwan-1.0）](https://data.gov.tw/license)** 授權利用。

- **授權條款網址**：<https://data.gov.tw/license>
- **改作說明**：原始各縣市 CSV 經統一字元編碼（UTF-8／Big5）、經緯度範圍與反置校正、行向方位角換算、取締項目分類及 30 公尺內同路口點位合併去重後，輸出為製表符分隔純文字檔（TSV）。

## 資料來源清單

| 提供機關 | 資料集名稱 | 原始開放資料連結 | 資料擷取日期 |
|---|---|---|---|
| 臺北市政府警察局 | 臺北市智慧管理科技執法設備資料表 | [https://data.gov.tw/dataset/135957](https://data.gov.tw/dataset/135957) | 2026-12-14 |
| 臺中市政府警察局 | 臺中市科技執法取締地點 | [https://data.gov.tw/dataset/170673](https://data.gov.tw/dataset/170673) | 2026-12-14 |
| 桃園市政府警察局 | 桃園市科技執法設備地點 | [https://data.gov.tw/dataset/178168](https://data.gov.tw/dataset/178168) | 2026-12-14 |
| 高雄市政府警察局 | 高雄市115年路口科技執法監測系統設置地點 | [https://data.gov.tw/dataset/176561](https://data.gov.tw/dataset/176561) | 2026-12-14 |
| 高雄市政府警察局 | 高雄市115年不停讓行人科技執法監測系統設置地點 | [https://data.gov.tw/dataset/176555](https://data.gov.tw/dataset/176555) | 2026-12-14 |
| 新竹市政府警察局 | 新竹市科技執法點位資訊 | [https://data.gov.tw/dataset/178144](https://data.gov.tw/dataset/178144) | 2026-12-14 |
| 新竹縣政府警察局 | 新竹縣政府警察局固定式科學儀器執法設備設置地點 | [https://data.gov.tw/dataset/109336](https://data.gov.tw/dataset/109336) | 2026-12-14 |
| 彰化縣警察局 | 彰化縣警察局固定式科技執法設備設置地點 | [https://data.gov.tw/dataset/172905](https://data.gov.tw/dataset/172905) | 2026-12-14 |
| 雲林縣警察局 | 1150817雲林縣警察局科技執法設備設置地點一覽表 | [https://data.gov.tw/dataset/178357](https://data.gov.tw/dataset/178357) | 2026-12-14 |
| 基隆市警察局 | 基隆市科技執法取締地點 | [https://data.gov.tw/dataset/178159](https://data.gov.tw/dataset/178159) | 2026-12-14 |
| 金門縣警察局 | 金門縣固定式科學儀器執法設備設置地點-科技執法 | [https://data.gov.tw/dataset/178121](https://data.gov.tw/dataset/178121) | 2026-12-14 |
| 臺東縣警察局 | 臺東縣警察局科技執法偵測設置地點一覽表 | [https://data.gov.tw/dataset/179389](https://data.gov.tw/dataset/179389) | 2026-12-14 |
| 新北市政府警察局 | 區間平均速率執法設備設置地點 | [https://data.gov.tw/dataset/126156](https://data.gov.tw/dataset/126156) | 2026-12-14 |
