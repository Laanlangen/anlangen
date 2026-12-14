"""把《职业赛道与岗位词条库》Excel 转成分类树导入表。

用法（在仓库根目录）：
    python tools/build_catalog_from_xlsx.py                      # 默认读桌面那份
    python tools/build_catalog_from_xlsx.py 我的表.xlsx           # 或指路径
    python tools/build_catalog_from_xlsx.py 表.xlsx --import      # 顺便写进 data/categories.json

为什么不直接读 xlsx 库：这台机器没有 openpyxl / pandas，所以只用标准库解 zip + XML。
转换规则（表变了这里跟着改，不要手改生成的 CSV）：
  · 一级分类 → 板块，二级分类 → 类别，**环节/节点 → 第三层（叶子）**
  · 叶子下的「词条」= 选到它能拿到的检索词，顺便当别名（打一个词就能定位到这一节）
  · 字段模板按这一层里词条的类型定，建议信源按板块给默认值
"""

import csv
import os
import re
import sys
import zipfile
from xml.etree import ElementTree as ET

NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_XLSX = os.path.expanduser("~/Desktop/职业赛道与岗位词条库.xlsx")
OUT_CSV = os.path.join(ROOT, "docs", "categories-职业赛道岗位词条库.csv")

# 口语层：表格是「分类学」的词，用户打的是嘴上的词。这些别名补的就是这一步。
# 键必须是节点名（二级分类或环节名），值是常见说法。
ALIAS = {
    "学业与升学": ["升学", "上学"],
    "学历层次": ["学历", "文凭", "第一学历"],
    "研究生入学考试": ["考研", "考研党", "上岸", "初试复试"],
    "境外升学": ["留学", "出国", "申请季", "gap year"],
    "学业过程指标": ["绩点", "GPA", "学分"],
    "科研与竞赛": ["科研", "竞赛", "保研"],
    "求职与就业": ["找工作", "求职"],
    "招聘渠道": ["秋招", "春招", "校招", "社招", "内推"],
    "求职材料": ["简历", "求职信", "作品集"],
    "岗位类型": ["职位", "工种"],
    "求职方法": ["面试技巧", "网申"],
    "体制内路径": ["考公", "考编", "上岸"],
    "考试入口": ["国考", "省考", "事业编", "选调生"],
    "招录环节": ["笔试", "面试", "政审", "体检"],
    "编制与待遇": ["编制", "待遇", "五险一金"],
    "职业与人生规划": ["职业规划", "生涯规划"],
    "自我认知": ["性格测评", "职业测评"],
    "规划方法": ["规划", "路径设计"],
    "职场发展": ["晋升", "跳槽", "涨薪"],
    "生活方式与财务": ["理财", "副业"],
    "新一代信息技术": ["信息技术", "IT", "软件"],
    "人工智能": ["AI", "大模型", "算法"],
    "智能终端与智能制造": ["智能制造", "硬件", "终端"],
    "新能源与智能网联汽车": ["新能源车", "智能网联", "汽车"],
    "生物医药与大健康": ["生物医药", "大健康", "医疗器械"],
    "数字创意与文旅": ["文创", "文旅", "数字创意"],
    "现代金融与现代服务": ["金融", "现代服务"],
    "物流航运与港口": ["物流", "航运", "港口"],
    "先进材料与绿色低碳": ["新材料", "双碳", "低碳"],
    "未来产业": ["前沿产业"],
    "人力资源": ["HR", "人力", "招聘"],
    "财务": ["会计", "财会", "出纳"],
    "法务与合规": ["法务", "合规"],
    "市场与品牌": ["市场", "品牌", "营销"],
    "内容与新媒体": ["新媒体", "内容运营", "短视频"],
    "产品与项目": ["产品经理", "项目经理", "PM"],
    "设计与创意": ["UI", "设计", "创意"],
    "供应链与生产": ["供应链", "生产", "采购"],
    "数据与IT支持": ["数据分析", "运维", "IT支持"],
    "外贸与跨境电商": ["外贸", "跨境", "出海"],
    "客户开发": ["开发客户", "询盘", "展会"],
    "报价与合同": ["报价", "合同"],
    "支付与结算": ["收汇", "结汇", "回款", "信用证"],
    "单证": ["单据", "单证员"],
    "报关与通关": ["报关", "清关", "通关"],
    "物流与贸易术语": ["货代", "FOB", "CIF", "贸易术语"],
    "跨境电商运营": ["亚马逊", "独立站", "跨境店铺"],
    "风险与合规": ["风控", "制裁", "合规"],
    "制度与政策": ["政策", "制度"],
    "劳动用工": ["劳动合同", "用工"],
    "社保税务": ["社保", "个税"],
    "身份与档案": ["户口", "档案", "落户"],
    "补贴与人才政策": ["补贴", "人才政策", "人才引进"],
}

# 每个板块的建议信源：客户圈信源时先摆几个对口的，不替代站内信源库
SRC = {
    "A": "中国研究生招生信息网|教育部|目标院校研究生院|教育部留学服务中心",
    "B": "目标企业招聘官网|高校就业信息网|主流招聘平台",
    "C": "国家公务员局|人力资源社会保障部|各省人事考试网",
    "D": "行业薪酬报告|招聘平台岗位画像|职业发展白皮书",
    "E": "广东省发展改革委|省工业和信息化厅|省统计局|产业园区官网",
    "F": "行业协会官网|企业招聘 JD|专业媒体",
    "G": "海关总署|商务部|贸促会|目的国海关官网",
    "H": "人力资源社会保障部|国家税务总局|地方政务服务网",
}

FIELDS = [
    ({"指标", "回报", "税费"}, ["指标名", "数值/口径", "统计期", "发布机构", "出处"]),
    ({"岗位", "职能", "角色"}, ["岗位名", "职责", "门槛", "薪酬区间", "出处"]),
    ({"政策", "制度", "规范", "激励", "约束", "管制", "机制"}, ["政策名", "适用对象", "门槛", "有效期", "出处"]),
    ({"证书", "证件", "文件", "材料", "单据", "文档", "标识"}, ["名称", "出具方", "有效期", "用途", "出处"]),
    ({"考试", "科目", "学历", "路径"}, ["名称", "条件", "时间", "结果形式", "出处"]),
    ({"产业", "技术", "设施", "项目", "资源", "平台"}, ["名称", "应用场景", "代表主体", "政策口径", "出处"]),
]


def _bare(name):
    """「A2 研究生入学考试」→「研究生入学考试」：ALIAS 用不带编号的名字。"""
    return re.sub(r"^[A-Za-z]?\d*\s*", "", name).strip()


def fields_for(types):
    t = set(types)
    for keys, cols in FIELDS:
        if t & keys:
            return cols
    return ["环节", "先后顺序", "时间节点", "所需材料", "出处"]


def read_xlsx(path):
    """返回 [{一级, 二级, 环节, 词条, 类型}]；合并单元格向下补齐。"""
    z = zipfile.ZipFile(path)
    ss = []
    if "xl/sharedStrings.xml" in z.namelist():
        root = ET.fromstring(z.read("xl/sharedStrings.xml"))
        for si in root.findall(NS + "si"):
            ss.append("".join(t.text or "" for t in si.iter(NS + "t")))
    sheet = sorted(n for n in z.namelist() if n.startswith("xl/worksheets/sheet"))[0]
    root = ET.fromstring(z.read(sheet))

    rows = []
    for r in root.iter(NS + "row"):
        cells = {}
        for c in r.findall(NS + "c"):
            v = c.find(NS + "v")
            t = c.get("t")
            if t == "inlineStr":
                isn = c.find(NS + "is")
                val = "".join(x.text or "" for x in isn.iter(NS + "t")) if isn is not None else ""
            elif v is None:
                val = ""
            elif t == "s":
                val = ss[int(v.text)]
            else:
                val = v.text or ""
            col = 0
            for ch in re.match(r"([A-Z]+)", c.get("r")).group(1):
                col = col * 26 + ord(ch) - 64
            cells[col - 1] = val.strip()
        rows.append([cells.get(i, "") for i in range(8)])

    hdr = rows[0]
    idx = {name: i for i, name in enumerate(hdr)}
    need = ["一级分类", "二级分类", "环节/节点", "词条", "词条类型", "简要说明"]
    missing = [n for n in need if n not in idx]
    if missing:
        raise SystemExit("表头缺列：%s（现有：%s）" % ("、".join(missing), hdr))

    out, last = [], ["", "", ""]
    for r in rows[1:]:
        for i in (1, 2, 3):
            if r[i]:
                last[i - 1] = r[i]
            else:
                r[i] = last[i - 1]
        term = r[idx["词条"]]
        if not term:
            continue
        out.append({"一级": r[idx["一级分类"]], "二级": r[idx["二级分类"]],
                    "环节": r[idx["环节/节点"]], "词条": term,
                    "类型": r[idx["词条类型"]], "说明": r[idx["简要说明"]]})
    return out


def build(rows):
    order = []
    bucket = {}
    for r in rows:
        key = (r["一级"], r["二级"], r["环节"])
        if key not in bucket:
            bucket[key] = []
            order.append(key)
        bucket[key].append((r["词条"], r["类型"]))

    out = []
    seen_board, seen_cat = set(), set()
    for board, cat, node in order:
        # 板块 / 类别这一层也要能认口语词（「考研」「考公」「外贸」），所以单独给一行：
        # 只带别名、不带词表——它们表示「这一支」，选它等于并下级的词
        if board not in seen_board and ALIAS.get(board):
            seen_board.add(board)
            out.append({"分类路径": board, "分类": board,
                        "别名": "|".join(ALIAS[board]), "字段模板": "",
                        "初始关键词": "", "建议信源": SRC.get(board.split()[0], ""),
                        "说明": "%s（板块，选它并下级词表）" % board})
        if cat not in seen_cat:
            seen_cat.add(cat)
        if ALIAS.get(_bare(cat)):
            out.append({"分类路径": "%s/%s" % (board, cat), "分类": cat,
                        "别名": "|".join(ALIAS[_bare(cat)]), "字段模板": "",
                        "初始关键词": "", "建议信源": SRC.get(board.split()[0], ""),
                        "说明": "%s（类别，选它并下级词表）" % cat})
        terms, types = [], []
        for term, typ in bucket[(board, cat, node)]:
            if term not in terms:
                terms.append(term)
            types.append(typ)
        aliases = list(terms)
        for extra in ALIAS.get(node, []) + ALIAS.get(_bare(cat), []):
            if extra not in aliases:
                aliases.append(extra)
        cnt = {}
        for t in types:
            cnt[t] = cnt.get(t, 0) + 1
        top = sorted(cnt.items(), key=lambda x: -x[1])[:3]
        out.append({
            "分类路径": "%s/%s/%s" % (board, cat, node),
            "分类": node,
            "别名": "|".join(aliases[:24]),
            "字段模板": "|".join(fields_for(types)),
            "初始关键词": "|".join(terms),
            "建议信源": SRC.get(board.split()[0], ""),
            "说明": "%s · %d 个词条（%s）" % (node, len(terms),
                                           "、".join("%s %d" % (k, v) for k, v in top)),
        })
    return out


def main(argv):
    path = next((a for a in argv if not a.startswith("--")), DEFAULT_XLSX)
    if not os.path.exists(path):
        raise SystemExit("找不到表：%s" % path)
    rows = read_xlsx(path)
    out = build(rows)
    with open(OUT_CSV, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(out[0].keys()))
        w.writeheader()
        w.writerows(out)
    leaves = [o for o in out if o["初始关键词"]]
    print("词条 %d 条 · 叶子 %d 个 · 写 %s" % (len(rows), len(leaves), OUT_CSV))

    if "--import" in argv:
        sys.path.insert(0, ROOT)
        from anlangen import catalog
        target = catalog.data_file()
        catalog.save(catalog.read_table(OUT_CSV), target)
        print("已写入 %s（%d 个节点）" % (target, len(catalog.load(target))))


if __name__ == "__main__":
    main(sys.argv[1:])
