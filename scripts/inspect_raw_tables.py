"""轻量数据探查脚本：扫描 2026 年国考表、广东省考表及 .et 省考表的前 10 行结构与样例。"""

from io import BytesIO
from pathlib import Path
import zipfile

TARGET_FILES = [
    ("国考表", Path("data/raw/2026/中央机关及其直属机构2026年度考试录用公务员招考简章(3).xls")),
    ("广东省考表", Path("data/raw/2026/2026年广东省考试录用公务员职位表 (1).xls")),
    ("重庆省考(.et)", Path("data/raw/2026/26重庆.et")),
]


def sniff_file_type(path: Path) -> str:
    """通过文件头魔数判断真实格式，避免被假后缀误导。"""
    with path.open("rb") as f:
        header = f.read(16)
    if header.startswith(b"PK\x03\x04"):
        return "ZIP/OOXML (可能是 xlsx 或新版 et)"
    if header.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
        return "OLE2 (可能是 xls 或旧版 et)"
    if header.lstrip().startswith((b"<html", b"<HTML", b"<?xml", b"<table")):
        return "HTML/XML 伪装表"
    return f"未知魔数: {header[:8].hex()}"


def preview_with_openpyxl(path: Path, max_rows: int = 10) -> bool:
    try:
        import openpyxl

        source = BytesIO(path.read_bytes()) if path.suffix.lower() in {".et", ".ett"} else path
        wb = openpyxl.load_workbook(source, read_only=True, data_only=True)
        print(f"  [openpyxl 成功] Sheet 列表: {wb.sheetnames}")
        for name in wb.sheetnames[:2]:
            ws = wb[name]
            print(f"  --- Sheet: {name} (前 {max_rows} 行) ---")
            for idx, row in enumerate(ws.iter_rows(values_only=True), start=1):
                if idx > max_rows:
                    break
                non_empty = [str(c).strip() if c is not None else "" for c in row]
                while non_empty and non_empty[-1] == "":
                    non_empty.pop()
                print(f"    Row {idx:02d} (cols={len(non_empty)}): {non_empty}")
        wb.close()
        return True
    except Exception as exc:
        print(f"  [openpyxl 失败] {type(exc).__name__}: {exc}")
        return False


def preview_with_xlrd(path: Path, max_rows: int = 10) -> bool:
    try:
        import xlrd

        wb = xlrd.open_workbook(str(path))
        print(f"  [xlrd 成功] Sheet 列表: {wb.sheet_names()}")
        for name in wb.sheet_names()[:2]:
            ws = wb.sheet_by_name(name)
            print(f"  --- Sheet: {name} (总行数={ws.nrows}, 总列数={ws.ncols}, 前 {max_rows} 行) ---")
            for r in range(min(max_rows, ws.nrows)):
                vals = [str(ws.cell_value(r, c)).strip() for c in range(ws.ncols)]
                while vals and vals[-1] == "":
                    vals.pop()
                print(f"    Row {r + 1:02d} (cols={len(vals)}): {vals}")
        return True
    except Exception as exc:
        print(f"  [xlrd 失败] {type(exc).__name__}: {exc}")
        return False


def main() -> None:
    root = Path(__file__).resolve().parent.parent
    for label, rel_path in TARGET_FILES:
        path = root / rel_path
        print("=" * 70)
        print(f"[{label}] {path}")
        if not path.exists():
            print("  文件不存在！")
            continue
        print(f"  文件大小: {path.stat().st_size / 1024:.1f} KB")
        print(f"  真实格式嗅探: {sniff_file_type(path)}")
        if zipfile.is_zipfile(path):
            with zipfile.ZipFile(path) as zf:
                print(f"  ZIP 内部前 5 项: {zf.namelist()[:5]}")

        if preview_with_openpyxl(path):
            continue
        if preview_with_xlrd(path):
            continue
        print("  [提示] 当前 Python 库未能直接读取，可能需要安装 xlrd 或用 WPS/LibreOffice 转码。")


if __name__ == "__main__":
    main()
