"""术语库：按客户 / 行业分组，带来源与歧义标注，可读写 JSON（CSV 兼容）。

为什么不是一张 CSV：
- 同一个词在不同客户、不同产业带译法不同（佛山家具 / 东莞电子 / 医疗器械）；
- 术语有出处（官方公报、客户确认、历史译文），质检报告要能追溯；
- 要标「禁用译法」（客户已否掉的版本）与「有歧义」（需人工确认）。

结构（terms.json）：
{
  "version": 1,
  "entries": [
    {"src": "INMETRO", "tgt": "巴西国家计量质量和技术研究院",
     "group": "医疗器械", "client": "ACME", "industry": "医疗器械",
     "source": "巴西官方公报", "note": "", "forbidden": [], "ambiguous": false}
  ]
}
"""
from __future__ import annotations

import csv
import json
import os
from dataclasses import dataclass, asdict, field
from typing import Dict, List, Optional, Sequence, Tuple


@dataclass
class Term:
    src: str
    tgt: str
    group: str = ""
    client: str = ""
    industry: str = ""
    source: str = ""
    note: str = ""
    forbidden: List[str] = field(default_factory=list)
    ambiguous: bool = False

    def as_dict(self) -> dict:
        return asdict(self)


def _split(v) -> List[str]:
    if not v:
        return []
    if isinstance(v, list):
        return [str(x).strip() for x in v if str(x).strip()]
    return [x.strip() for x in str(v).split("|") if x.strip()]


class Termbase:
    def __init__(self, entries: Optional[Sequence[Term]] = None) -> None:
        self.entries: List[Term] = list(entries or [])

    # ---- 读 ------------------------------------------------------------- #
    @classmethod
    def load(cls, path: str) -> "Termbase":
        if not path or not os.path.exists(path):
            return cls()
        if path.lower().endswith(".json"):
            with open(path, "r", encoding="utf-8-sig") as f:
                data = json.load(f)
            rows = data.get("entries", []) if isinstance(data, dict) else data
            out = []
            for r in rows:
                if not isinstance(r, dict) or not r.get("src") or not r.get("tgt"):
                    continue
                out.append(Term(
                    src=str(r["src"]).strip(), tgt=str(r["tgt"]).strip(),
                    group=str(r.get("group") or ""), client=str(r.get("client") or ""),
                    industry=str(r.get("industry") or ""),
                    source=str(r.get("source") or ""), note=str(r.get("note") or ""),
                    forbidden=_split(r.get("forbidden")),
                    ambiguous=bool(r.get("ambiguous"))))
            return cls(out)
        return cls.from_csv(path)

    @classmethod
    def from_csv(cls, path: str, *, group: str = "", client: str = "",
                 industry: str = "", source: str = "") -> "Termbase":
        out: List[Term] = []
        with open(path, "r", encoding="utf-8-sig", newline="") as f:
            for row in csv.reader(f):
                if not row or len(row) < 2:
                    continue
                a, b = row[0].strip(), row[1].strip()
                if not a or not b:
                    continue
                if a.lower() in ("source", "src", "原文", "源语") and \
                        b.lower() in ("target", "tgt", "译文"):
                    continue
                note = row[2].strip() if len(row) > 2 else ""
                forb = _split(row[3]) if len(row) > 3 else []
                amb = len(row) > 4 and str(row[4]).strip().lower() in ("1", "true", "yes", "是")
                out.append(Term(src=a, tgt=b, group=group, client=client,
                                industry=industry, source=source or os.path.basename(path),
                                note=note, forbidden=forb, ambiguous=amb))
        return cls(out)

    # ---- 写 ------------------------------------------------------------- #
    def add(self, src: str, tgt: str, **kw) -> Term:
        t = Term(src=src.strip(), tgt=tgt.strip(),
                 group=str(kw.get("group") or ""), client=str(kw.get("client") or ""),
                 industry=str(kw.get("industry") or ""),
                 source=str(kw.get("source") or ""), note=str(kw.get("note") or ""),
                 forbidden=_split(kw.get("forbidden")),
                 ambiguous=bool(kw.get("ambiguous")))
        # 同 src/tgt/group/client 视为同一条，更新而不是重复
        for i, e in enumerate(self.entries):
            if (e.src, e.tgt, e.group, e.client) == (t.src, t.tgt, t.group, t.client):
                self.entries[i] = t
                return t
        self.entries.append(t)
        return t

    def merge(self, other: "Termbase") -> int:
        n = 0
        for e in other.entries:
            before = len(self.entries)
            self.add(e.src, e.tgt, group=e.group, client=e.client,
                     industry=e.industry, source=e.source, note=e.note,
                     forbidden=e.forbidden, ambiguous=e.ambiguous)
            n += 1 if len(self.entries) >= before else 0
        return n

    def save(self, path: str) -> None:
        d = os.path.dirname(os.path.abspath(path))
        if d:
            os.makedirs(d, exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"version": 1, "entries": [e.as_dict() for e in self.entries]},
                      f, ensure_ascii=False, indent=2)

    # ---- 查询 ----------------------------------------------------------- #
    def filter(self, group: str = "", client: str = "", industry: str = "") -> List[Term]:
        out = []
        for e in self.entries:
            if group and e.group != group:
                continue
            if client and e.client and e.client != client:
                continue          # 通用条目（无 client）对所有客户生效
            if industry and e.industry and e.industry != industry:
                continue
            out.append(e)
        return out

    def groups(self) -> List[str]:
        return sorted({e.group for e in self.entries if e.group})

    def clients(self) -> List[str]:
        return sorted({e.client for e in self.entries if e.client})

    def pairs(self, group: str = "", client: str = "", industry: str = "") -> List[Tuple[str, str]]:
        return [(e.src, e.tgt) for e in self.filter(group, client, industry)]

    def forbidden(self, group: str = "", client: str = "",
                  industry: str = "") -> List[Tuple[str, str]]:
        out = []
        for e in self.filter(group, client, industry):
            for bad in e.forbidden:
                out.append((e.src, bad))
        return out

    def ambiguous(self, group: str = "", client: str = "",
                  industry: str = "") -> List[Tuple[str, str]]:
        return [(e.src, e.note or "需人工确认")
                for e in self.filter(group, client, industry) if e.ambiguous]

    def __len__(self) -> int:
        return len(self.entries)
