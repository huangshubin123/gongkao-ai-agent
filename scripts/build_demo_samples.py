"""从 2026 年 30 份真实职位表分层抽样并更新 frontend/demo.html 演示数据。

严格只读访问 data/raw/2026/，按文件头魔数兼容 .xlsx / .xls / WPS .et / .ett，
通过固定随机种子确保抽样可复现，并按重点省份与稀缺条件维度分层配比。
"""

import json
import random
import re
from collections import Counter
from io import BytesIO
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
RAW_DIR = ROOT / "data" / "raw" / "2026"
DEMO_HTML = ROOT / "frontend" / "demo.html"

RANDOM_SEED = 2026
GUOKAO_TOTAL = 70
GUOKAO_GD_MIN = 15
DEFAULT_PROVINCE_QUOTA = 3
PROVINCE_QUOTAS: dict[str, int] = {
    "广东": 80,
    "江苏": 12,
    "四川": 12,
    "浙江": 12,
    "山东": 12,
}

PROVINCES_31 = [
    "北京", "天津", "河北", "山西", "内蒙古", "辽宁", "吉林", "黑龙江",
    "上海", "江苏", "浙江", "安徽", "福建", "江西", "山东", "河南",
    "湖北", "湖南", "广东", "广西", "海南", "重庆", "四川", "贵州",
    "云南", "西藏", "陕西", "甘肃", "青海", "宁夏", "新疆",
]

GD_CITIES = [
    "广州", "深圳", "珠海", "汕头", "佛山", "韶关", "湛江", "肇庆",
    "江门", "茂名", "惠州", "梅州", "汕尾", "河源", "阳江", "清远",
    "东莞", "中山", "潮州", "揭阳", "云浮",
]

HEADER_KEYWORDS = [
    "专业", "学历", "学位", "人数", "职位", "部门", "单位", "机关",
    "代码", "政治", "基层", "工作地点", "地区", "考区", "备注", "资格",
    "年龄", "性别", "电话", "面试", "类别",
]

CERT_RULES: list[tuple[str, re.Pattern[str]]] = [
    (
        "法考 A 证",
        re.compile(
            r"法律职业资格[^。；;，,]{0,12}[AＡ]|A类[^。；;，,]{0,10}法律职业资格|法考[AＡ]",
            re.I,
        ),
    ),
    (
        "法考 C 证",
        re.compile(
            r"法律职业资格[^。；;，,]{0,16}[CＣ]|[CＣ]类[^。；;，,]{0,10}法律职业资格|法考[CＣ]",
            re.I,
        ),
    ),
    ("英语四级（CET-4）", re.compile(r"英语四级|CET-?4|CET4", re.I)),
    ("英语六级（CET-6）", re.compile(r"英语六级|CET-?6|CET6", re.I)),
    (
        "英语专四/专八/雅思托福",
        re.compile(r"(?:英语)?专[四八]|专业[四八]级|TEM-?[48]|雅思|托福|IELTS|TOEFL", re.I),
    ),
    (
        "初级/中级会计职称",
        re.compile(
            r"(?:初级|中级|高级)[^。；;，,]{0,6}会计|会计(?:专业技术|职业|从业)资格|会计职称",
            re.I,
        ),
    ),
    ("注册会计师（CPA）", re.compile(r"注册会计师|CPA", re.I)),
    (
        "审计/税务/经济师",
        re.compile(r"审计师|税务师|经济师|统计师|资产评估师|审计[^。；;，,]{0,4}资格", re.I),
    ),
    (
        "执业医师/护士/药师",
        re.compile(r"执业医师|医师资格|执业助理医师|护士执业|执业药师|卫生专业技术", re.I),
    ),
    ("海事船员适任证", re.compile(r"船员|适任证|引航员", re.I)),
    ("普通话证书", re.compile(r"普通话", re.I)),
    ("驾驶证", re.compile(r"驾驶证|驾照", re.I)),
    (
        "计算机等级/软考",
        re.compile(r"计算机[二三四234]级|计算机等级|计算机技术与软件|软考", re.I),
    ),
    (
        "建造/消防/安全工程师",
        re.compile(r"建造师|注册建筑师|造价工程师|监理工程师|消防工程师|安全工程师", re.I),
    ),
    ("二级及以上运动员证", re.compile(r"运动员[^。；;，,]{0,6}等级?证书", re.I)),
    (
        "无人机/特种设备证",
        re.compile(
            r"无人驾驶航空器[^。；;，,]{0,8}(?:执照|证)"
            r"|无人机[^。；;，,]{0,8}(?:执照|证)"
            r"|特种设备[^。；;，,]{0,8}(?:证|执照|资格)",
            re.I,
        ),
    ),
]


def clean_str(value: Any) -> str:
    """将单元格值转为去空白字符串，消除浮点整数尾巴。"""
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))

    text = str(value).replace("\r", " ").replace("\n", " ").strip()
    return re.sub(r"\s+", " ", text)


def identify_file(filename: str) -> tuple[str, str | None]:
    """根据文件名判断考试类型与省考省份。"""
    if "中央机关" in filename or "国考" in filename:
        return "国考", None
    if "内蒙" in filename:
        return "省考", "内蒙古"

    for prov in PROVINCES_31:
        if prov in filename:
            return "省考", prov

    return "省考", "未知"


def read_workbook_sheets(path: Path) -> list[tuple[str, list[list[str]]]]:
    """按文件头魔数读取工作簿的全部 Sheet 行数据。

    Args:
        path: 原始表格文件路径（严格只读）。

    Returns:
        (sheet_name, rows) 列表，单 Sheet 读取异常时跳过并打印日志。
    """
    raw_bytes = path.read_bytes()
    header = raw_bytes[:16]
    sheets: list[tuple[str, list[list[str]]]] = []

    if header.startswith(b"PK\x03\x04"):
        import openpyxl

        wb = openpyxl.load_workbook(BytesIO(raw_bytes), read_only=True, data_only=True)
        try:
            for name in wb.sheetnames:
                try:
                    ws = wb[name]
                    rows = [[clean_str(c) for c in row] for row in ws.iter_rows(values_only=True)]
                    sheets.append((name, rows))
                except Exception as exc:
                    print(f"  [跳过 Sheet] {path.name} / {name}: {exc}")
        finally:
            wb.close()
        return sheets

    if header.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
        import xlrd

        wb = xlrd.open_workbook(file_contents=raw_bytes)
        for name in wb.sheet_names():
            try:
                ws = wb.sheet_by_name(name)
                rows = [
                    [clean_str(ws.cell_value(r, c)) for c in range(ws.ncols)]
                    for r in range(ws.nrows)
                ]
                sheets.append((name, rows))
            except Exception as exc:
                print(f"  [跳过 Sheet] {path.name} / {name}: {exc}")
        return sheets

    raise ValueError(f"不支持的文件魔数: {header[:8].hex()}")


def find_header_info(rows: list[list[str]]) -> tuple[int, list[str]] | None:
    """定位表头行并自动合并紧邻的复合子表头。"""
    best_idx = -1
    best_score = 0

    for idx, row in enumerate(rows[:15]):
        joined = "".join(c.replace(" ", "") for c in row if c)
        if len(joined) < 6:
            continue

        score = sum(1 for kw in HEADER_KEYWORDS if kw in joined)
        non_empty = sum(1 for c in row if c)
        if non_empty >= 5 and score > best_score:
            best_score = score
            best_idx = idx

    if best_idx < 0 or best_score < 3:
        return None

    base_row = [re.sub(r"\s+", "", c) for c in rows[best_idx]]
    width = len(base_row)
    next_idx = best_idx + 1
    data_start = next_idx

    # 若下一行含明显的复合子表头词（如专科/本科/研究生），则与主表头按列合并
    if next_idx < len(rows):
        next_row = [re.sub(r"\s+", "", c) for c in rows[next_idx]]
        width = max(width, len(next_row))
        base_padded = base_row + [""] * (width - len(base_row))
        next_padded = next_row + [""] * (width - len(next_row))
        sub_joined = " ".join(c for c in next_padded if c)
        is_sub_header = bool(
            re.search(r"^(?:专科|大专|本科|研究生|专业科目|专业能力|定向招录|服务基层)", sub_joined)
            or sum(1 for c in next_padded if c in {"专科", "大专", "本科", "研究生", "专业"}) >= 2
            or (
                sum(1 for c in base_padded if c) < sum(1 for c in next_padded if c)
                and len(sub_joined) < 180
            )
        )
        # 避免把真实数据行误判为子表头（真实数据行通常有纯长数字代码或招录人数）
        has_job_code = any(re.fullmatch(r"\d{8,}", c) for c in next_padded)
        has_pure_small_int = sum(1 for c in next_padded if re.fullmatch(r"[1-9]\d{0,2}", c)) >= 1
        if is_sub_header and not has_job_code and not (has_pure_small_int and len(sub_joined) > 60):
            merged: list[str] = []
            last_parent = ""
            for p, s in zip(base_padded, next_padded):
                if p:
                    last_parent = p
                if s and last_parent and s != last_parent:
                    merged.append(f"{last_parent}-{s}")
                elif s:
                    merged.append(s)
                else:
                    merged.append(p)
            data_start = next_idx + 1
            return data_start, merged

    return data_start, base_row


def get_col_values(row: list[str], headers: list[str], patterns: list[str]) -> list[str]:
    """按表头正则优先级收集匹配列的非空值。"""
    vals: list[str] = []
    for idx, h in enumerate(headers):
        if idx >= len(row) or not h:
            continue
        # 跳过山东表尾部辅助筛选列（带数字 2 的镜像列）
        if re.search(r"(?:招录对象|专业|性别|户籍|政治面貌|基层年限|专业科目)2$", h):
            continue
        if any(re.search(pat, h) for pat in patterns):
            val = row[idx]
            if val:
                vals.append(val)
    return vals


def first_col_val(
    row: list[str],
    headers: list[str],
    patterns: list[str],
    exclude: list[str] | None = None,
) -> tuple[str, set[int]]:
    """按正则优先级返回首个命中的非空值及其列索引。"""
    matched_indices: set[int] = set()
    for pat in patterns:
        for idx, h in enumerate(headers):
            if idx >= len(row) or not h:
                continue
            if exclude and any(re.search(ex, h) for ex in exclude):
                continue
            if re.search(pat, h):
                matched_indices.add(idx)
                if row[idx]:
                    return row[idx], matched_indices
    return "", matched_indices


def parse_recruit_count(text: str) -> int:
    """从招录人数文本解析正整数。"""
    m = re.search(r"\d+", text)
    if not m:
        return 1
    num = int(m.group(0))
    return max(1, min(num, 99))


def extract_province_and_city_guokao(loc_raw: str, dept_raw: str, org_raw: str) -> tuple[str, str]:
    """从国考工作地点/落户地点/部门名称中提取标准省份与地市。"""
    for candidate in (loc_raw, dept_raw, org_raw):
        for prov in PROVINCES_31:
            if prov in candidate:
                city = extract_city_text(prov, candidate)
                return prov, city

    return "北京", "北京市"


def extract_city_text(province: str, *texts: str) -> str:
    """从地区、单位或 Sheet 文本中归一化提取地市名。"""
    if province in {"北京", "上海", "天津", "重庆"}:
        return f"{province}市"

    for text in texts:
        if not text:
            continue
        cleaned = re.sub(
            r"^(?:内蒙古自治区|新疆维吾尔自治区|广西壮族自治区|宁夏回族自治区|西藏自治区|"
            r"[^省]+省)",
            "",
            text.strip(),
        )
        if province == "广东":
            for city in GD_CITIES:
                if city in text:
                    return f"{city}市"
            if "省直" in text or re.search(r"^广东省(?!.*(?:市|县|区))", text):
                return "省直"

        if "省直" in cleaned or "省级" in cleaned or cleaned == "直属":
            return "省直"

        m = re.search(r"([\u4e00-\u9fa5]{2,5}(?:自治州|地区|盟|市))", cleaned)
        if m:
            found = m.group(1)
            bad_words = (
                "机关", "直属", "部门", "单位", "处室", "政府", "法院", "检察", "公安", "监狱",
            )
            if not any(bad in found for bad in bad_words):
                if province in found and len(found) > len(province) + 1:
                    found = found.replace(province, "")
                if found not in {"市", "省市", "全省市"}:
                    return found

    return "全省/未细化"


def normalize_education(raw_edu: str) -> tuple[str, list[str]]:
    """将原始学历要求映射至前端 9 项标准选项及兼容 eduLevel。"""
    t = raw_edu.replace(" ", "")
    if not t:
        return "本科及以上", ["本科", "硕士"]
    if "博士" in t and "硕士" not in t and "本科" not in t:
        return "博士", ["博士"]
    if "仅限硕士" in t or ("硕士" in t and "仅限" in t and "本科" not in t):
        return "仅限硕士", ["硕士"]
    if "硕士" in t and "本科" not in t and "大专" not in t and "专科" not in t:
        return "硕士及以上", ["硕士"]
    if "本科或硕士" in t or (
        "本科" in t and "硕士" in t and "以上" not in t and "及以上" not in t
    ):
        return "本科或硕士", ["本科", "硕士"]
    no_upper = not any(k in t for k in ("以上", "及以上", "大专", "专科", "硕士", "研究生", "或"))
    if "仅限本科" in t or t in {"本科", "大学本科", "全日制本科", "普通高校本科"} or (
        "本科" in t and no_upper
    ):
        return "仅限本科", ["本科"]
    if "仅限大专" in t or t in {"大专", "专科", "大学专科"}:
        return "仅限大专", ["大专"]
    if any(k in t for k in ("高中", "中专", "中技")):
        return "高中/中专及以上", ["高中/中专", "大专", "本科", "硕士"]
    if any(k in t for k in ("大专", "专科")):
        return "大专及以上", ["大专", "本科", "硕士"]
    return "本科及以上", ["本科", "硕士"]


def normalize_degree(raw_deg: str, edu_tier: str) -> str:
    """将原始学位要求映射至前端 7 项标准选项。"""
    t = raw_deg.replace(" ", "")
    if not t or any(k in t for k in ("无要求", "不限", "无")):
        if edu_tier in {"高中/中专及以上", "大专及以上", "仅限大专"}:
            return "无要求"
        if "无" in t or "不限" in t:
            return "无要求"
        if edu_tier == "博士":
            return "博士"
        if edu_tier in {"硕士及以上", "仅限硕士"}:
            return "硕士及以上"
        if edu_tier == "本科或硕士":
            return "学士或硕士"
        if edu_tier == "仅限本科":
            return "仅限学士"
        return "学士及以上"

    if "博士" in t and "硕士" not in t and "学士" not in t:
        return "博士"
    if "仅限硕士" in t or (t == "硕士" and "以上" not in t):
        return "仅限硕士"
    if "硕士" in t and "学士" not in t:
        return "硕士及以上"
    if "学士或硕士" in t or ("学士" in t and "硕士" in t and "以上" not in t):
        return "学士或硕士"
    if "仅限学士" in t or (t in {"学士", "学士学位"} and "以上" not in t):
        return "仅限学士"
    if "学士" in t or "相应" in t or "对应" in t or "要求" in t:
        if edu_tier == "仅限本科":
            return "仅限学士"
        if edu_tier == "本科或硕士":
            return "学士或硕士"
        if edu_tier in {"硕士及以上", "仅限硕士"}:
            return "硕士及以上"
        return "学士及以上"
    return "无要求" if edu_tier in {"高中/中专及以上", "大专及以上", "仅限大专"} else "学士及以上"


def normalize_political(raw_pol: str, note_text: str) -> str:
    """结合政治面貌独立列与备注文本归一化至前端 5 项标准选项。"""
    for text in (raw_pol, note_text):
        if not text:
            continue
        if re.search(r"非中共党员|民主党派|群众", text):
            return "非中共党员"
        if re.search(r"中共正式党员|正式党员", text):
            return "中共正式党员"
        if re.search(
            r"(?:中共)?党员.{0,8}共青团员|共青团员.{0,8}(?:中共)?党员|仅限?共青团员|限共青团员",
            text,
        ):
            return "党员或共青团员"
        if re.search(r"中共党员|仅限?党员|限党员|政治面貌[：:为]\s*党员", text):
            return "中共党员（含预备）"

    return "不限"


def normalize_identity(raw_target: str, raw_grassroots: str, note_text: str) -> str:
    """结合招考对象、定向列与备注文本归一化至前端 6 项标准选项。"""
    combined = " ".join(x for x in (raw_target, raw_grassroots, note_text) if x)
    if re.search(r"退役军人|退役士兵|退役军士|义务兵|复员", combined):
        return "退役军人 / 士兵"
    if re.search(
        r"村[（(]社区[）)]|优秀村|优秀社区|村党组织书记|社区党组织书记|村干部|社区干部",
        combined,
    ):
        return "优秀村（社区）干部"
    if re.search(r"服务基层项目|三支一扶|西部计划|特岗教师|特岗计划|大学生村官", combined):
        return "服务基层项目人员"
    if re.search(
        r"(?:限|仅限|面向)[^。；;]{0,10}2026(?:届|年[^。；;]{0,6}应届)|2026应届|当年应届",
        combined,
    ):
        return "当年应届生"
    if re.search(r"(?:限|仅限|面向)[^。；;]{0,8}应届|应届(?:高校)?毕业生", combined):
        return "应届生（含择业期）"
    return "不限"


def normalize_work_years(raw_wy: str, note_text: str) -> str:
    """结合基层年限列与备注文本归一化至前端 5 项标准选项。"""
    combined = f"{raw_wy} {note_text}"
    if raw_wy and re.search(r"^(?:无|无限制|不限|0|0年)$", raw_wy.strip()):
        return "无限制"

    year_map = (
        ("5", "5年及以上"),
        ("五", "5年及以上"),
        ("3", "3年及以上"),
        ("三", "3年及以上"),
        ("2", "2年及以上"),
        ("二", "2年及以上"),
        ("两", "2年及以上"),
        ("1", "1年及以上"),
        ("一", "1年及以上"),
    )
    for num, label in year_map:
        if raw_wy and num in raw_wy:
            return label

    m = re.search(r"([1235一二两三五])年(?:以上|及以上)?基层(?:工作)?(?:经历|年限)", combined)
    if m:
        ch = m.group(1)
        if ch in {"5", "五"}:
            return "5年及以上"
        if ch in {"3", "三"}:
            return "3年及以上"
        if ch in {"2", "二", "两"}:
            return "2年及以上"
        if ch in {"1", "一"}:
            return "1年及以上"

    return "无限制"


def normalize_gender(raw_gender: str, note_text: str) -> str:
    """结合性别独立列与备注文本归一化至前端 3 项标准选项。"""
    if raw_gender:
        if "不限" in raw_gender:
            return "不限"
        if "男" in raw_gender and "女" not in raw_gender:
            return "限男性"
        if "女" in raw_gender and "男" not in raw_gender:
            return "限女性"

    if note_text and not re.search(r"男女不限|性别不限", note_text):
        if re.search(
            r"(?:限|适合|仅招)[^。；;，,]{0,3}男(?:性)?|男(?:性)?优先|男性报考",
            note_text,
        ):
            return "限男性"
        if re.search(
            r"(?:限|适合|仅招)[^。；;，,]{0,3}女(?:性)?|女(?:性)?优先|女性报考",
            note_text,
        ):
            return "限女性"

    return "不限"


def extract_certs(note_and_cert_text: str) -> list[str]:
    """仅从备注/其他要求/证书列提取证书标签，避免扫描职位简介与毕业/学位证。"""
    if not note_and_cert_text:
        return []

    found: list[str] = []
    for name, pattern in CERT_RULES:
        if pattern.search(note_and_cert_text) and name not in found:
            found.append(name)

    if not any(c.startswith("法考") for c in found):
        if re.search(r"法律职业资格|司法考试|法考", note_and_cert_text):
            found.append("法考证书")

    return found


def build_risks(
    gender: str,
    political: str,
    identity: str,
    work_years: str,
    certs: list[str],
    note_text: str,
) -> list[dict[str, str]]:
    """根据核心门槛与备注特征生成风险/提醒标签。"""
    risks: list[dict[str, str]] = []
    if gender != "不限":
        risks.append({"text": gender, "level": "danger"})
    if re.search(r"体能测评|体测", note_text):
        risks.append({"text": "需体能测评", "level": "danger"})
    if identity != "不限":
        risks.append({"text": f"限{identity}", "level": "warn"})
    if political != "不限":
        risks.append({"text": f"限{political}", "level": "warn"})
    if work_years != "无限制":
        risks.append({"text": f"须{work_years}基层经历", "level": "warn"})
    if certs:
        risks.append({"text": f"须{certs[0]}", "level": "warn"})
    if re.search(r"最低服务(?:年限|期)", note_text):
        risks.append({"text": "有最低服务期", "level": "warn"})
    return risks[:5]


def parse_sheet_jobs(
    exam_type: str,
    fixed_province: str | None,
    sheet_name: str,
    rows: list[list[str]],
    source_name: str,
) -> list[dict[str, Any]]:
    """从单个 Sheet 的全部行中提取标准化职位字典列表。"""
    header_info = find_header_info(rows)
    if header_info is None:
        return []

    data_start, headers = header_info
    jobs: list[dict[str, Any]] = []

    for row in rows[data_start:]:
        if not any(row):
            continue

        row_joined = " ".join(c for c in row if c)
        if len(row_joined) < 8 or re.search(
            r"^(?:合计|总计|注[：:]|说明[：:])", row_joined.strip()
        ):
            continue

        code, idx_code = first_col_val(row, headers, [r"职位代码", r"岗位代码", r"代码"])
        org, idx_org = first_col_val(
            row,
            headers,
            [r"招录机关", r"招考单位", r"招录单位", r"部门名称", r"单位名称", r"单位$"],
            exclude=[r"代码", r"性质", r"层级", r"地址", r"网址", r"电话"],
        )
        dept, idx_dept = first_col_val(
            row, headers, [r"用人司局", r"用人部门", r"内设机构", r"内设处室", r"工作部门"]
        )
        position, idx_pos = first_col_val(
            row,
            headers,
            [r"职位名称", r"招录职位", r"岗位名称", r"职位$"],
            exclude=[r"代码", r"简介", r"类别", r"说明", r"分布", r"层级"],
        )
        count_raw, idx_cnt = first_col_val(
            row, headers, [r"招考人数", r"录用人数", r"招录人数", r"计划人数", r"名额", r"人数"]
        )
        edu_raw, idx_edu = first_col_val(
            row, headers, [r"学历要求", r"最低学历", r"学历低限", r"学历学位", r"^学历$"]
        )
        deg_raw, idx_deg = first_col_val(
            row, headers, [r"学位要求", r"学位低限", r"学历学位", r"^学位$"]
        )
        pol_raw, idx_pol = first_col_val(row, headers, [r"政治面貌"])
        wy_raw, idx_wy = first_col_val(
            row, headers, [r"基层工作", r"工作经历年限", r"经历要求", r"工作经历"]
        )
        gender_raw, idx_gender = first_col_val(row, headers, [r"性别"])
        loc_raw, idx_loc = first_col_val(
            row,
            headers,
            [r"工作地点", r"所属地区", r"单位所属地区", r"地区名称", r"地区", r"考区"],
        )
        intro, idx_intro = first_col_val(
            row, headers, [r"职位简介", r"职位描述", r"工作职责", r"主要工作"]
        )
        phone, idx_phone = first_col_val(row, headers, [r"咨询电话", r"联系电话", r"电话"])
        exam_cat, idx_cat = first_col_val(
            row, headers, [r"考试类别", r"职位类别", r"试卷类别", r"科目类别"]
        )
        ratio, idx_ratio = first_col_val(row, headers, [r"面试.*比例", r"开考比例", r"比例"])

        major_vals = get_col_values(row, headers, [r"专业(?!科目|能力|测试|加试)"])
        note_vals = get_col_values(
            row,
            headers,
            [r"备注", r"其他.*条件", r"其他.*要求", r"其它", r"资格条件", r"有关说明", r"说明"],
        )
        cert_vals = get_col_values(row, headers, [r"证书", r"职称", r"外语", r"职业资格"])
        target_vals = get_col_values(
            row,
            headers,
            [r"招考对象", r"招录对象", r"定向", r"服务基层", r"专门职位", r"报考人员身份"],
        )

        # 跳过重复出现的表头行或无效汇总行
        if not org and not dept and not position:
            continue
        if position in {"职位名称", "招录职位"} or org in {"招录机关", "部门名称", "招考单位"}:
            continue

        # 排除明显无招录人数的说明行
        if not count_raw and not code and not major_vals:
            continue

        full_org = f"{org} · {dept}" if org and dept and dept not in org else (org or dept)
        if not position:
            # 新疆等缺独立职位名称列时用内设处室或简介兜底
            position = dept or (intro[:20] if intro else "综合职位")

        major_text = "；".join(dict.fromkeys(v for v in major_vals if v)) or "不限"
        note_text = "；".join(dict.fromkeys(v for v in note_vals if v))
        cert_scan_text = "；".join(dict.fromkeys(v for v in (*cert_vals, *note_vals) if v))
        target_text = "；".join(dict.fromkeys(v for v in target_vals if v))

        if exam_type == "国考":
            province, city = extract_province_and_city_guokao(loc_raw, dept, full_org)
        else:
            province = fixed_province or "未知"
            city = extract_city_text(province, loc_raw, full_org, sheet_name)

        edu_tier, edu_level = normalize_education(edu_raw)
        degree = normalize_degree(deg_raw, edu_tier)
        political = normalize_political(pol_raw, f"{note_text} {target_text}")
        identity = normalize_identity(target_text, wy_raw, note_text)
        work_years = normalize_work_years(wy_raw, note_text)
        gender = normalize_gender(gender_raw, note_text)
        certs = extract_certs(cert_scan_text)
        risks = build_risks(gender, political, identity, work_years, certs, note_text)

        used_indices = (
            idx_code | idx_org | idx_dept | idx_pos | idx_cnt | idx_edu | idx_deg
            | idx_pol | idx_wy | idx_gender | idx_loc | idx_intro | idx_phone
            | idx_cat | idx_ratio
        )
        raw_fields: dict[str, str] = {}
        for idx, h in enumerate(headers):
            if idx in used_indices or idx >= len(row) or not h or not row[idx]:
                continue
            if re.search(r"专业|备注|其他|其它|说明|定向|招考对象|招录对象", h):
                continue
            if len(raw_fields) >= 8:
                break
            raw_fields[h[:20]] = row[idx][:120]

        job: dict[str, Any] = {
            "code": code[:32],
            "examType": exam_type,
            "province": province,
            "city": city,
            "org": full_org[:80],
            "position": position[:60],
            "recruitCount": parse_recruit_count(count_raw),
            "education": (edu_raw or edu_tier)[:30],
            "eduTier": edu_tier,
            "eduLevel": edu_level,
            "degree": degree,
            "major": major_text[:360],
            "political": political,
            "identity": identity,
            "freshOnly": identity in {"当年应届生", "应届生（含择业期）"},
            "workYears": work_years,
            "gender": gender,
            "certs": certs,
            "risks": risks,
            "extra": {
                "examCategory": exam_cat[:40],
                "interviewRatio": ratio[:20],
                "intro": intro[:160],
                "phone": phone[:40] if phone else f"见{province}官方公告",
            },
            "note": (note_text[:300] if note_text else "无特殊备注"),
            "source": source_name,
        }
        if raw_fields:
            job["rawFields"] = raw_fields

        jobs.append(job)

    return jobs


def stratified_pick(
    candidates: list[dict[str, Any]], quota: int, rng: random.Random
) -> list[dict[str, Any]]:
    """在候选岗位池中优先覆盖稀缺维度与多样地市进行无放回分层抽样。"""
    if len(candidates) <= quota:
        return list(candidates)

    pool = list(candidates)
    rng.shuffle(pool)
    picked: list[dict[str, Any]] = []
    picked_keys: set[tuple[str, str, str, str]] = set()

    def try_add(pred: Any, limit: int) -> None:
        added = 0
        for item in pool:
            if len(picked) >= quota or added >= limit:
                break
            key = (item["province"], item["org"], item["position"], item["code"])
            if key in picked_keys:
                continue
            if pred(item):
                picked.append(item)
                picked_keys.add(key)
                added += 1

    # 第一轮：优先保住稀缺维度（政治面貌、报考身份、证书、性别、基层年限、特殊学历、不限专业）
    for pol_val in ("党员或共青团员", "中共党员（含预备）", "中共正式党员", "非中共党员"):
        try_add(lambda x, v=pol_val: x["political"] == v, max(2, quota // 12))

    id_values = (
        "当年应届生",
        "应届生（含择业期）",
        "服务基层项目人员",
        "退役军人 / 士兵",
        "优秀村（社区）干部",
    )
    for id_val in id_values:
        try_add(lambda x, v=id_val: x["identity"] == v, max(1, quota // 18))

    try_add(lambda x: bool(x["certs"]), max(2, quota // 8))
    try_add(lambda x: x["gender"] == "限男性", max(1, quota // 15))
    try_add(lambda x: x["gender"] == "限女性", max(1, quota // 15))
    try_add(lambda x: x["workYears"] != "无限制", max(1, quota // 12))
    special_edus = {"大专及以上", "仅限大专", "仅限硕士", "硕士及以上", "仅限本科"}
    try_add(lambda x: x["eduTier"] in special_edus, max(2, quota // 10))
    try_add(lambda x: re.search(r"不限", x["major"]) is not None, max(1, quota // 12))

    # 第二轮：热门专业多样性
    for kw in ("计算机", "法学", "汉语言", "会计", "金融"):
        try_add(lambda x, k=kw: k in x["major"], max(1, quota // 16))

    # 第三轮：尽量覆盖不同地市（每个地市先保 1 条）
    seen_cities = {item["city"] for item in picked}
    for item in pool:
        if len(picked) >= quota:
            break
        key = (item["province"], item["org"], item["position"], item["code"])
        if key in picked_keys:
            continue
        if item["city"] not in seen_cities:
            picked.append(item)
            picked_keys.add(key)
            seen_cities.add(item["city"])

    # 第四轮：随机补满配额
    for item in pool:
        if len(picked) >= quota:
            break
        key = (item["province"], item["org"], item["position"], item["code"])
        if key in picked_keys:
            continue
        picked.append(item)
        picked_keys.add(key)

    return picked


def update_demo_html(jobs: list[dict[str, Any]]) -> int:
    """将新生成的样本数组安全写回 frontend/demo.html 并同步更新条数提示。"""
    html = DEMO_HTML.read_text(encoding="utf-8")
    payload = json.dumps(jobs, ensure_ascii=False).replace("</", r"<\/")

    new_html, count_jobs = re.subn(
        r"const MOCK_JOBS = \[.*?\];",
        lambda _: f"const MOCK_JOBS = {payload};",
        html,
        count=1,
        flags=re.DOTALL,
    )
    if count_jobs != 1:
        raise RuntimeError(f"未在 demo.html 中找到唯一的 MOCK_JOBS 定义（命中 {count_jobs} 次）")

    total = len(jobs)
    new_html = re.sub(
        r"当前内置 \d+ 条 2026 年真实职位样例",
        f"当前内置 {total} 条 2026 年真实职位样例",
        new_html,
        count=1,
    )
    new_html = re.sub(
        r'<strong id="result-count">\d+</strong>',
        f'<strong id="result-count">{total}</strong>',
        new_html,
        count=1,
    )

    DEMO_HTML.write_text(new_html, encoding="utf-8")
    return len(new_html.encode("utf-8"))


def main() -> None:
    """执行全量 30 表解析、分层抽样与 demo.html 更新，并打印统计报告。"""
    rng = random.Random(RANDOM_SEED)
    files = sorted(
        p for p in RAW_DIR.iterdir()
        if p.is_file() and not p.name.startswith("~$")
    )
    print(f"发现原始职位表: {len(files)} 份")

    sampled_all: list[dict[str, Any]] = []
    ok_tables = 0
    failed_tables: list[str] = []

    for path in files:
        exam_type, prov = identify_file(path.name)
        try:
            sheets = read_workbook_sheets(path)
            candidates: list[dict[str, Any]] = []
            for sname, rows in sheets:
                candidates.extend(parse_sheet_jobs(exam_type, prov, sname, rows, path.name))

            if not candidates:
                failed_tables.append(f"{path.name} (0 行有效数据)")
                continue

            ok_tables += 1
            if exam_type == "国考":
                gd_pool = [j for j in candidates if j["province"] == "广东"]
                other_pool = [j for j in candidates if j["province"] != "广东"]
                gd_pick = stratified_pick(gd_pool, GUOKAO_GD_MIN, rng)
                rest_quota = GUOKAO_TOTAL - len(gd_pick)
                rest_pick = stratified_pick(other_pool, rest_quota, rng)
                chosen = gd_pick + rest_pick
            else:
                quota = PROVINCE_QUOTAS.get(prov or "", DEFAULT_PROVINCE_QUOTA)
                chosen = stratified_pick(candidates, quota, rng)

            sampled_all.extend(chosen)
            print(
                f"  [OK] {exam_type} {prov or '全国':<4} | 候选 {len(candidates):>6} 条 "
                f"-> 抽取 {len(chosen):>2} 条 | {path.name}"
            )
        except Exception as exc:
            failed_tables.append(f"{path.name} ({type(exc).__name__}: {exc})")
            print(f"  [ERR] {path.name}: {exc}")

    # 移除仅用于调试的 source 字段，避免前端冗余体积
    for idx, item in enumerate(sampled_all, start=1):
        item.pop("source", None)
        item["id"] = f"GW-{idx:03d}"

    # 排序：广东与国考靠前，便于演示打开首页即看到高频代表数据
    sampled_all.sort(
        key=lambda j: (
            0 if j["province"] == "广东" else 1 if j["examType"] == "国考" else 2,
            j["province"],
            j["examType"],
        )
    )
    for idx, item in enumerate(sampled_all, start=1):
        item["id"] = f"GW-{idx:03d}"

    size_bytes = update_demo_html(sampled_all)

    print("\n" + "=" * 68)
    print(f"抽样完成！总条数: {len(sampled_all)} | 成功解析表数: {ok_tables}/{len(files)}")
    print(f"更新后 frontend/demo.html 体积: {size_bytes / 1024:.1f} KB")
    if failed_tables:
        print(f"异常/空表 ({len(failed_tables)}): {failed_tables}")

    print("\n【考试类型】", dict(Counter(j["examType"] for j in sampled_all)))
    print("【省份覆盖数】", len({j["province"] for j in sampled_all}), "个省份")
    gd_cities = dict(
        Counter(j["city"] for j in sampled_all if j["province"] == "广东").most_common()
    )
    print("【广东地市分布】", gd_cities)
    print("【政治面貌】", dict(Counter(j["political"] for j in sampled_all)))
    print("【学历】", dict(Counter(j["eduTier"] for j in sampled_all)))
    print("【学位】", dict(Counter(j["degree"] for j in sampled_all)))
    print("【报考身份】", dict(Counter(j["identity"] for j in sampled_all)))
    print("【性别】", dict(Counter(j["gender"] for j in sampled_all)))
    print("【基层年限】", dict(Counter(j["workYears"] for j in sampled_all)))
    cert_counter: Counter[str] = Counter()
    for j in sampled_all:
        if not j["certs"]:
            cert_counter["无证书要求"] += 1
        else:
            for c in j["certs"]:
                cert_counter[c] += 1
    print("【证书分布】", dict(cert_counter.most_common(12)))


if __name__ == "__main__":
    main()
