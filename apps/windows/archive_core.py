"""工作归档核心：扫描同步目录、读写 .archive/meta。"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

SKIP_DIR_NAMES = {".archive", ".jianguoyun", ".trash", "@eaDir", ".DS_Store"}
DOC_EXTS = {
    ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx",
    ".txt", ".md", ".csv", ".rtf", ".odt", ".ods", ".odp",
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".tif", ".tiff",
    ".zip", ".7z", ".rar",
}

TAG_KEYWORDS = [
    "合同", "协议", "纪要", "会议", "报销", "发票", "图纸", "报告",
    "申请", "通知", "报价", "预算", "结算", "验收", "勘察", "设计",
    "说明书", "坐标", "表格", "清单", "方案", "总结",
]


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def meta_key(rel_path: str) -> str:
    norm = rel_path.replace("\\", "/").lstrip("/")
    return hashlib.sha1(norm.encode("utf-8")).hexdigest()


@dataclass
class Meta:
    path: str
    tags: list[str]
    note: str
    favorite: bool
    updated_at: str

    @staticmethod
    def empty(path: str) -> "Meta":
        return Meta(path=path.replace("\\", "/"), tags=[], note="", favorite=False, updated_at=now_iso())


@dataclass
class Entry:
    path: str
    name: str
    project: str
    year: str
    size: int
    mtime: float
    ext: str
    tags: list[str]
    note: str
    favorite: bool

    def to_dict(self) -> dict:
        return asdict(self)


class ArchiveStore:
    def __init__(self, root: Path):
        self.root = root.resolve()
        self.meta_dir = self.root / ".archive" / "meta"

    def ensure_layout(self) -> None:
        self.meta_dir.mkdir(parents=True, exist_ok=True)
        (self.root / ".archive").mkdir(parents=True, exist_ok=True)
        (self.root / "未分类").mkdir(exist_ok=True)
        marker = self.root / ".archive" / "README.txt"
        if not marker.exists():
            marker.write_text(
                "此目录由「工作归档」软件使用，请勿手动删除 .archive。\n",
                encoding="utf-8",
            )
        if not self._projects_path().exists():
            self._save_registered_projects(["未分类"])

    def _projects_path(self) -> Path:
        return self.root / ".archive" / "projects.json"

    def _load_registered_projects(self) -> list[str]:
        p = self._projects_path()
        if not p.exists():
            return ["未分类"]
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(data, list):
                names = [str(x).strip() for x in data if str(x).strip()]
            elif isinstance(data, dict):
                names = [str(x).strip() for x in (data.get("projects") or []) if str(x).strip()]
            else:
                names = []
        except Exception:
            names = []
        if "未分类" not in names:
            names.append("未分类")
        # 去重保序
        seen = set()
        out = []
        for n in names:
            if n not in seen and n not in ("全部", "."):
                seen.add(n)
                out.append(n)
        return out

    def _save_registered_projects(self, names: list[str]) -> None:
        self.meta_dir.mkdir(parents=True, exist_ok=True)
        clean = []
        seen = set()
        for n in names:
            n = (n or "").strip()
            if not n or n in seen or n in ("全部", "."):
                continue
            if any(sep in n for sep in ("/", "\\", ":", "*", "?", '"', "<", ">", "|")):
                continue
            seen.add(n)
            clean.append(n)
        if "未分类" not in clean:
            clean.append("未分类")
        self._projects_path().write_text(
            json.dumps({"projects": clean}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def list_projects(self) -> list[str]:
        """已登记项目 ∪ 磁盘上已有文件的项目。"""
        registered = self._load_registered_projects()
        from_files = sorted({e.project for e in self.scan() if e.project})
        merged = list(registered)
        seen = set(merged)
        for p in from_files:
            if p not in seen:
                merged.append(p)
                seen.add(p)
        # 未分类沉底，其它按名称
        rest = sorted([p for p in merged if p != "未分类"], key=lambda s: s.lower())
        return rest + (["未分类"] if "未分类" in merged else [])

    def add_project(self, name: str) -> str:
        """新建空项目：登记 + 创建目录。不自动放文件。"""
        name = (name or "").strip()
        if not name:
            raise ValueError("项目名不能为空")
        if name in ("全部", ".", ".."):
            raise ValueError("项目名不可用")
        if any(sep in name for sep in ("/", "\\", ":", "*", "?", '"', "<", ">", "|")):
            raise ValueError("项目名不能包含 \\ / : * ? \" < > |")
        if len(name) > 60:
            raise ValueError("项目名过长（最多 60 字）")
        self.ensure_layout()
        names = self._load_registered_projects()
        if name not in names:
            names.append(name)
            self._save_registered_projects(names)
        (self.root / name).mkdir(exist_ok=True)
        return name

    def _meta_path(self, rel: str) -> Path:
        return self.meta_dir / f"{meta_key(rel)}.json"

    def load_meta(self, rel: str) -> Meta:
        p = self._meta_path(rel)
        if not p.exists():
            return Meta.empty(rel)
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            return Meta(
                path=str(data.get("path") or rel).replace("\\", "/"),
                tags=[str(t).strip() for t in (data.get("tags") or []) if str(t).strip()],
                note=str(data.get("note") or ""),
                favorite=bool(data.get("favorite")),
                updated_at=str(data.get("updated_at") or now_iso()),
            )
        except Exception:
            return Meta.empty(rel)

    def save_meta(self, meta: Meta) -> None:
        self.meta_dir.mkdir(parents=True, exist_ok=True)
        meta.path = meta.path.replace("\\", "/")
        meta.updated_at = now_iso()
        self._meta_path(meta.path).write_text(
            json.dumps(asdict(meta), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def iter_files(self) -> Iterable[Path]:
        if not self.root.exists():
            return
        for dirpath, dirnames, filenames in os.walk(self.root):
            dirnames[:] = [d for d in dirnames if d not in SKIP_DIR_NAMES and not d.startswith(".")]
            base = Path(dirpath)
            for name in filenames:
                if name.startswith("."):
                    continue
                p = base / name
                if p.suffix.lower() in DOC_EXTS or p.suffix:
                    yield p

    def rel_of(self, path: Path) -> str:
        return path.resolve().relative_to(self.root).as_posix()

    def parse_project_year(self, rel: str) -> tuple[str, str]:
        parts = rel.split("/")
        project = parts[0] if parts else ""
        year = ""
        if len(parts) >= 2 and parts[1].isdigit() and len(parts[1]) == 4:
            year = parts[1]
        return project, year

    def scan(self) -> list[Entry]:
        self.ensure_layout()
        out: list[Entry] = []
        for p in self.iter_files():
            try:
                st = p.stat()
            except OSError:
                continue
            rel = self.rel_of(p)
            if rel.startswith(".archive/"):
                continue
            meta = self.load_meta(rel)
            project, year = self.parse_project_year(rel)
            out.append(
                Entry(
                    path=rel,
                    name=p.name,
                    project=project,
                    year=year,
                    size=st.st_size,
                    mtime=st.st_mtime,
                    ext=p.suffix.lower(),
                    tags=meta.tags,
                    note=meta.note,
                    favorite=meta.favorite,
                )
            )
        out.sort(key=lambda e: e.mtime, reverse=True)
        return out

    def absolute(self, rel: str) -> Path:
        rel = rel.replace("\\", "/").lstrip("/")
        path = (self.root / rel).resolve()
        if not str(path).startswith(str(self.root)):
            raise ValueError("非法路径")
        return path

    def _unique_dest(self, dest: Path) -> Path:
        if not dest.exists():
            return dest
        stem, suf = dest.stem, dest.suffix
        i = 1
        while True:
            cand = dest.with_name(f"{stem}_{i}{suf}")
            if not cand.exists():
                return cand
            i += 1

    def import_bytes(self, relative_name: str, data: bytes, project: str, year: str | None = None) -> str:
        """浏览器上传：relative_name 可为 folder/sub/a.pdf。"""
        self.ensure_layout()
        project = (project or "未分类").strip() or "未分类"
        year = (year or str(datetime.now().year)).strip()
        rel_name = relative_name.replace("\\", "/").lstrip("/").lstrip(".")
        if not rel_name or ".." in rel_name.split("/"):
            raise ValueError("非法文件名")
        dest = self.root / project / year / Path(rel_name)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest = self._unique_dest(dest)
        dest.write_bytes(data)
        rel = self.rel_of(dest)
        if not self._meta_path(rel).exists():
            self.save_meta(Meta.empty(rel))
        return rel

    def import_file(self, src: Path, project: str, year: str | None = None, under: str = "") -> str:
        self.ensure_layout()
        project = (project or "未分类").strip() or "未分类"
        year = (year or str(datetime.now().year)).strip()
        dest_dir = self.root / project / year
        under = (under or "").replace("\\", "/").strip("/")
        if under:
            dest_dir = dest_dir / Path(under)
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = self._unique_dest(dest_dir / src.name)
        shutil.copy2(src, dest)
        rel = self.rel_of(dest)
        if not self._meta_path(rel).exists():
            self.save_meta(Meta.empty(rel))
        return rel

    def count_importable_files(self, src_dir: Path) -> int:
        src_dir = src_dir.resolve()
        n = 0
        for dirpath, dirnames, filenames in os.walk(src_dir):
            dirnames[:] = [
                d for d in dirnames
                if d not in SKIP_DIR_NAMES and not d.startswith(".")
            ]
            n += sum(1 for name in filenames if not name.startswith("."))
        return n

    def import_folder(
        self,
        src_dir: Path,
        project: str,
        year: str | None = None,
        on_progress=None,
    ) -> list[str]:
        """整夹导入，保持文件夹形态：

        - 若项目为「未分类」/空：以文件夹名作为项目 → 文件夹名/年份/内部相对路径
        - 否则：项目/年份/文件夹名/内部相对路径
        """
        self.ensure_layout()
        src_dir = src_dir.resolve()
        if not src_dir.is_dir():
            raise ValueError("不是文件夹")
        folder_name = src_dir.name.strip() or "导入文件夹"
        year = (year or str(datetime.now().year)).strip()
        project = (project or "未分类").strip() or "未分类"
        # 未指定项目时，文件夹本身就是项目，避免打散进「未分类」
        if project in ("未分类", "全部"):
            project = folder_name
            nest_prefix = ""
        else:
            nest_prefix = folder_name

        total = self.count_importable_files(src_dir)
        imported: list[str] = []
        done = 0
        for dirpath, dirnames, filenames in os.walk(src_dir):
            dirnames[:] = [
                d for d in dirnames
                if d not in SKIP_DIR_NAMES and not d.startswith(".")
            ]
            base = Path(dirpath)
            for name in filenames:
                if name.startswith("."):
                    continue
                src = base / name
                try:
                    rel_inside = src.relative_to(src_dir)
                except ValueError:
                    continue
                parent = rel_inside.parent.as_posix()
                if nest_prefix:
                    under_dir = nest_prefix if parent in ("", ".") else f"{nest_prefix}/{parent}"
                else:
                    under_dir = "" if parent in ("", ".") else parent
                imported.append(self.import_file(src, project, year, under=under_dir))
                done += 1
                if on_progress:
                    on_progress(done, total, name)
        return imported

    def delete_entry(self, rel: str) -> None:
        rel = rel.replace("\\", "/").lstrip("/")
        path = self.absolute(rel)
        parent = path.parent
        if path.exists() and path.is_file():
            path.unlink()
        meta_p = self._meta_path(rel)
        if meta_p.exists():
            meta_p.unlink()
        self._cleanup_empty_parents(parent)

    def entries_under(self, prefix: str) -> list[Entry]:
        """列出某相对目录前缀下的全部文件（含该前缀本身若是文件）。"""
        prefix = prefix.replace("\\", "/").strip("/")
        if not prefix:
            return []
        out = []
        for e in self.scan():
            if e.path == prefix or e.path.startswith(prefix + "/"):
                out.append(e)
        return out

    def _cleanup_empty_parents(self, start: Path) -> None:
        try:
            cur = start
            while cur != self.root and str(cur).startswith(str(self.root)):
                if cur.exists() and cur.is_dir() and not any(cur.iterdir()):
                    cur.rmdir()
                    cur = cur.parent
                else:
                    break
        except Exception:
            pass

    def _move_meta(self, old_rel: str, new_rel: str) -> None:
        old_meta = self.load_meta(old_rel)
        old_p = self._meta_path(old_rel)
        if old_p.exists():
            old_p.unlink()
        old_meta.path = new_rel.replace("\\", "/")
        self.save_meta(old_meta)

    def move_to_rel(self, old_rel: str, new_rel: str) -> str:
        """把单个文件挪到指定相对路径，保留 meta。"""
        old_rel = old_rel.replace("\\", "/").lstrip("/")
        new_rel = new_rel.replace("\\", "/").lstrip("/")
        if ".." in new_rel.split("/"):
            raise ValueError("非法目标路径")
        src = self.absolute(old_rel)
        if not src.exists() or not src.is_file():
            raise FileNotFoundError(old_rel)
        dest = self.root / Path(new_rel)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest = self._unique_dest(dest)
        if dest.resolve() == src.resolve():
            return old_rel
        shutil.move(str(src), str(dest))
        final = self.rel_of(dest)
        self._move_meta(old_rel, final)
        self._cleanup_empty_parents(src.parent)
        return final

    def move_entry(self, rel: str, project: str, year: str) -> str:
        """把文件挪到 项目/年份/文件名，并迁移 meta。"""
        rel = rel.replace("\\", "/").lstrip("/")
        project = (project or "未分类").strip() or "未分类"
        year = (year or str(datetime.now().year)).strip()
        name = Path(rel).name
        return self.move_to_rel(rel, f"{project}/{year}/{name}")

    def archive_folder(self, prefix: str, project: str, year: str | None = None) -> dict:
        """整夹归档到 项目/年份/夹名/…，保持夹内相对结构。

        prefix 形如：项目/年份/子夹 或 项目/年份
        """
        prefix = prefix.replace("\\", "/").strip("/")
        if not prefix:
            raise ValueError("缺少文件夹路径")
        project = (project or "未分类").strip() or "未分类"
        year = (year or str(datetime.now().year)).strip()
        entries = self.entries_under(prefix)
        if not entries:
            raise FileNotFoundError(f"文件夹为空或不存在：{prefix}")

        parts = [p for p in prefix.split("/") if p]
        if len(parts) >= 3:
            folder_name = parts[2]
            # 升为项目（项目名=夹名）时不再套一层同名夹；否则挂到 项目/年份/夹名/
            nest_name = "" if project == folder_name else folder_name

            def dest_for(rel: str) -> str:
                under = rel[len(prefix) :].lstrip("/")
                bits = [project, year]
                if nest_name:
                    bits.append(nest_name)
                if under:
                    bits.append(under)
                return "/".join(bits)
        else:
            # 项目/年份 层级：保持年份下相对结构，只改项目/年份
            def dest_for(rel: str) -> str:
                under = rel[len(prefix) :].lstrip("/")
                if not under:
                    under = Path(rel).name
                return f"{project}/{year}/{under}"

        moved = []
        errors = []
        for e in entries:
            try:
                target = dest_for(e.path)
                if target == e.path:
                    continue
                new_rel = self.move_to_rel(e.path, target)
                moved.append({"from": e.path, "to": new_rel})
            except Exception as exc:
                errors.append(f"{e.path}: {exc}")

        # 尽量删掉空的源目录
        try:
            src_dir = self.absolute(prefix)
            if src_dir.is_dir():
                self._cleanup_empty_parents(src_dir)
        except Exception:
            pass

        target_prefix = f"{project}/{year}"
        if len(parts) >= 3 and project != parts[2]:
            target_prefix = f"{project}/{year}/{parts[2]}"
        return {
            "moved": moved,
            "count": len(moved),
            "errors": errors,
            "prefix": prefix,
            "target": target_prefix,
        }

    def promote_unclassified_folders(self) -> dict:
        """把「未分类/年份/夹名/…」整夹升成「夹名/年份/…」项目。"""
        entries = self.scan()
        folders: dict[str, str] = {}
        for e in entries:
            parts = [p for p in e.path.split("/") if p]
            if len(parts) >= 4 and parts[0] == "未分类" and parts[1].isdigit() and len(parts[1]) == 4:
                pref = "/".join(parts[:3])
                folders[pref] = parts[2]
        results = []
        errors = []
        total_moved = 0
        for pref, name in folders.items():
            year = pref.split("/")[1]
            try:
                r = self.archive_folder(pref, name, year)
                total_moved += int(r.get("count") or 0)
                errors.extend(r.get("errors") or [])
                results.append({"prefix": pref, "project": name, "count": r.get("count"), "target": r.get("target")})
            except Exception as exc:
                errors.append(f"{pref}: {exc}")
        return {"folders": results, "count": total_moved, "errors": errors}

    def delete_folder(self, prefix: str) -> dict:
        """删除某相对目录下全部归档文件。"""
        prefix = prefix.replace("\\", "/").strip("/")
        if not prefix or prefix.startswith(".archive"):
            raise ValueError("非法文件夹路径")
        entries = self.entries_under(prefix)
        deleted = []
        errors = []
        for e in entries:
            try:
                self.delete_entry(e.path)
                deleted.append(e.path)
            except Exception as exc:
                errors.append(f"{e.path}: {exc}")
        try:
            src_dir = self.absolute(prefix)
            if src_dir.is_dir():
                # 再清一遍空目录树
                for dirpath, dirnames, filenames in os.walk(src_dir, topdown=False):
                    p = Path(dirpath)
                    try:
                        if not any(p.iterdir()):
                            p.rmdir()
                    except Exception:
                        pass
                self._cleanup_empty_parents(src_dir.parent)
        except Exception:
            pass
        return {"deleted": deleted, "count": len(deleted), "errors": errors}

    @staticmethod
    def guess_year(name: str, mtime: float) -> str:
        m = re.search(r"(20\d{2})", name)
        if m:
            return m.group(1)
        try:
            return str(datetime.fromtimestamp(mtime).year)
        except Exception:
            return str(datetime.now().year)

    @staticmethod
    def guess_tags(name: str) -> list[str]:
        tags = []
        for kw in TAG_KEYWORDS:
            if kw in name and kw not in tags:
                tags.append(kw)
        return tags[:5]

    def guess_project(self, rel: str, name: str, known_projects: list[str]) -> str:
        proj, year = self.parse_project_year(rel)
        ranked = [p for p in known_projects if p and p != "未分类"]
        # 文件名命中已有项目名
        for p in sorted(ranked, key=len, reverse=True):
            if p in name:
                return p
        if proj and proj != "未分类":
            return proj
        # 路径中其它段
        for part in rel.split("/")[1:]:
            if part and not (part.isdigit() and len(part) == 4) and part != name:
                if part not in SKIP_DIR_NAMES:
                    return part[:40]
        return "未分类"

    def _folder_prefix_of(self, rel: str) -> str | None:
        """返回可用于整夹操作的前缀：项目/年份/子夹 或 None（散落单文件）。"""
        parts = [p for p in rel.replace("\\", "/").split("/") if p]
        if len(parts) >= 4:
            return "/".join(parts[:3])
        if len(parts) == 3 and parts[1].isdigit() and len(parts[1]) == 4:
            # 项目/年份/文件 —— 没有更深子夹
            return None
        return None

    def suggest_organize(self, only_messy: bool = True) -> list[dict]:
        """预览智能整理：优先整夹建议，其余按单文件。"""
        entries = self.scan()
        known = sorted({e.project for e in entries if e.project})
        suggestions: list[dict] = []

        # 1) 整夹：同一子夹下的文件合并成一条「文件夹归档」
        by_folder: dict[str, list[Entry]] = {}
        for e in entries:
            pref = self._folder_prefix_of(e.path)
            if pref:
                by_folder.setdefault(pref, []).append(e)

        covered: set[str] = set()
        for pref, group in by_folder.items():
            if len(group) < 2:
                continue
            parts = pref.split("/")
            folder_name = parts[2] if len(parts) >= 3 else parts[0]
            from_proj = parts[0]
            from_year = parts[1] if len(parts) > 1 else ""
            # 夹名像项目名，或目前在未分类 → 建议整夹归档到夹名项目
            to_proj = folder_name if from_proj in ("", "未分类") else from_proj
            # 若夹名命中已有项目，优先用已有项目
            for p in sorted(known, key=len, reverse=True):
                if p != "未分类" and (p in folder_name or folder_name in p):
                    to_proj = p
                    break
            years = [self.guess_year(e.name, e.mtime) for e in group]
            to_year = max(set(years), key=years.count) if years else str(datetime.now().year)
            if from_year and from_year.isdigit():
                to_year = from_year
            messy = from_proj in ("", "未分类") or to_proj != from_proj
            if only_messy and not messy:
                continue
            if to_proj == from_proj and to_year == from_year:
                continue
            suggestions.append({
                "kind": "folder",
                "path": pref,
                "name": f"📁 {folder_name}（{len(group)} 个文件）",
                "from_project": from_proj,
                "from_year": from_year,
                "to_project": to_proj,
                "to_year": to_year,
                "add_tags": [],
                "target": f"{to_proj}/{to_year}/{folder_name}",
                "need_move": True,
                "file_count": len(group),
            })
            for e in group:
                covered.add(e.path)

        # 2) 散落单文件：已有标签的一律不整理；不做「仅补标签」
        for e in entries:
            if e.path in covered:
                continue
            if e.tags:
                continue
            proj = self.guess_project(e.path, e.name, known)
            year = self.guess_year(e.name, e.mtime)
            # 已在正确项目/年份下（含嵌套子夹）→ 不打散、不建议挪动
            already_placed = (
                e.project == proj
                and e.year == year
                and e.project not in ("", "未分类")
                and bool(e.year)
            )
            if already_placed:
                continue
            target = f"{proj}/{year}/{e.name}".replace("\\", "/")
            need_move = e.path != target
            messy = (
                e.project in ("", "未分类")
                or not e.year
                or e.path.count("/") < 2
                or "/未分类/" in f"/{e.path}/"
            )
            if only_messy and not messy:
                continue
            if not need_move:
                continue
            suggestions.append({
                "kind": "file",
                "path": e.path,
                "name": e.name,
                "from_project": e.project,
                "from_year": e.year,
                "to_project": proj,
                "to_year": year,
                "add_tags": [],
                "target": target,
                "need_move": True,
            })
        return suggestions

    def apply_organize(self, items: list[dict]) -> dict:
        moved = []
        tagged = []
        errors = []
        for it in items:
            rel = str(it.get("path") or "").replace("\\", "/")
            if not rel:
                continue
            try:
                kind = str(it.get("kind") or "file")
                if kind == "folder":
                    if it.get("need_move", True):
                        result = self.archive_folder(
                            rel,
                            str(it.get("to_project") or "未分类"),
                            str(it.get("to_year") or datetime.now().year),
                        )
                        moved.extend(result.get("moved") or [])
                        errors.extend(result.get("errors") or [])
                    continue
                new_rel = rel
                if it.get("need_move", True):
                    new_rel = self.move_entry(
                        rel,
                        str(it.get("to_project") or "未分类"),
                        str(it.get("to_year") or datetime.now().year),
                    )
                    moved.append({"from": rel, "to": new_rel})
                add_tags = [str(t) for t in (it.get("add_tags") or []) if str(t).strip()]
                if add_tags:
                    meta = self.load_meta(new_rel)
                    for t in add_tags:
                        if t not in meta.tags:
                            meta.tags.append(t)
                    self.save_meta(meta)
                    tagged.append(new_rel)
            except Exception as exc:
                errors.append(f"{rel}: {exc}")
        return {"moved": moved, "tagged": tagged, "errors": errors, "count": len(moved) + len(tagged)}
