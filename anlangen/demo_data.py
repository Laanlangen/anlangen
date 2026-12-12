"""内置演示 HTML 样例：让 clone 下来的人无网络也能跑通全链路。

这些是仿真的公开网页结构（含 JSON-LD 时间、导航噪声、正文），
用于验证"抽取→时间窗→提炼"确实工作，不是写死的结果。
"""

from __future__ import annotations

DEMO_PAGES = {
    "https://example.edu.cn/jobs": {
        "html": """<!DOCTYPE html><html><head>
<title>就业信息网 - 校园招聘</title>
<script type="application/ld+json">{"@type":"JobPosting","datePublished":"2026-12-09"}</script>
<style>.nav{...}</style></head><body>
<nav>首页 关于我们 招聘信息 联系我们 友情链接 网站地图</nav>
<div class="sidebar">广告位 推荐链接 热门标签 相关阅读</div>
<article><h1>2026 冬季校园招聘 - 金融分析师实习生</h1>
<p>岗位：金融分析师实习生。工作地点：北京朝阳。</p>
<p>岗位职责：协助完成行业研究、数据分析与估值建模，参与客户项目。</p>
<p>任职要求：金融、经济相关专业本科及以上，熟悉 Excel 与 Python。</p>
<p>网申截止日期：2026-12-20。是否留用：表现优秀可转正。</p>
<p>投递方式：请将简历发送至 campus@example.com，邮件标题注明岗位。</p>
</article>
<footer>版权所有 备案号 隐私政策 联系我们</footer></body></html>""",
        "headers": {"Content-Type": "text/html; charset=utf-8"},
    },
    "https://example.gov.cn/policy": {
        "html": """<!DOCTYPE html><html><head>
<title>政策通知 - 自然资源</title>
<meta property="article:published_time" content="2026-12-05">
</head><body>
<nav>首页 政务公开 政策法规 办事服务 互动交流</nav>
<div class="ads">广告 专题 图片新闻</div>
<article><h1>关于加强土地节约集约利用的若干意见</h1>
<p>发布机构：自然资源主管部门。生效时间：2027-01-01。</p>
<p>适用对象：各市级自然资源主管部门及相关用地单位。</p>
<p>意见指出，到2027年，单位GDP建设用地使用面积下降10%，新增建设用地规模控制在合理区间。</p>
<p>各地要严格落实耕地保护制度，确保18亿亩耕地红线，推进存量土地盘活，提高土地利用效率。</p>
</article>
<footer>网站地图 联系我们 版权声明</footer></body></html>""",
        "headers": {"Content-Type": "text/html; charset=utf-8"},
    },
    "https://example-bid.cn/tender": {
        "html": """<!DOCTYPE html><html><head><title>招标公告 - 采购平台</title>
<time datetime="2026-12-08"></time></head><body>
<nav>首页 招标公告 中标公示 会员登录</nav>
<div class="side">广告 推荐 热门</div>
<article><h1>信息化设备采购项目招标公告</h1>
<p>招标方：某市数据中心。预算：人民币280万元。资质要求：具备信息系统集成资质。</p>
<p>项目内容：采购服务器、存储设备及配套软件，提供三年质保服务。</p>
<p>报名时间：2026-12-08 至 2026-12-18，截止时间 2026-12-18 17:00。</p>
<p>有意向的供应商请在截止日期前提交投标文件，逾期不予受理。</p>
</article>
<footer>客服 关于 备案</footer></body></html>""",
        "headers": {"Content-Type": "text/html; charset=utf-8"},
    },
}
