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
FOLDER_KEEP = ".keep"  # 空文件夹占位，不出现在文件列表
TEMPLATE_FOLDER_NAME = "导入模版文件"  # 其下导入的文件会扫描磁偏角并推荐标签
DECLINATION_TAG = "磁偏角"
# 文件里「偏角」「磁偏角」都视为磁偏角（打标签仍用 DECLINATION_TAG）
DECLINATION_LABEL_RE = re.compile(r"(?:磁)?偏角")
DECLINATION_SCAN_ROWS = 5  # 只看文件前 N 行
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
        """已登记项目 ∪ 磁盘上已有文件的项目。

        「未分类」仅在确有文件或子夹时出现在书脊；空的不显示。
        """
        registered = self._load_registered_projects()
        entries = self.scan()
        from_files = sorted({e.project for e in entries if e.project})
        folders = self.list_folders()
        merged = list(registered)
        seen = set(merged)
        for p in from_files:
            if p not in seen:
                merged.append(p)
                seen.add(p)
        has_unsorted = any(e.project == "未分类" for e in entries) or any(
            f == "未分类" or f.startswith("未分类/") for f in folders
        )
        rest = sorted([p for p in merged if p != "未分类"], key=lambda s: s.lower())
        return rest + (["未分类"] if has_unsorted else [])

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

    def rename_project(self, old_name: str, new_name: str) -> dict:
        """改左侧书脊项目名：磁盘顶层目录 + 登记表一起改。"""
        old_name = (old_name or "").strip()
        new_name = (new_name or "").strip()
        if not old_name:
            raise ValueError("缺少原项目名")
        if old_name in ("全部", "未分类"):
            raise ValueError(f"「{old_name}」不能改名")
        if not new_name:
            raise ValueError("新名称不能为空")
        if new_name in ("全部", ".", ".."):
            raise ValueError("项目名不可用")
        if any(sep in new_name for sep in ("/", "\\", ":", "*", "?", '"', "<", ">", "|")):
            raise ValueError("项目名不能包含 \\ / : * ? \" < > |")
        if len(new_name) > 60:
            raise ValueError("项目名过长（最多 60 字）")
        if old_name == new_name:
            return {"prefix": old_name, "target": new_name, "count": 0, "errors": []}

        result = self.rename_folder(old_name, new_name)
        names = self._load_registered_projects()
        updated = []
        seen = set()
        for n in names:
            if n == old_name:
                n = new_name
            if n in seen:
                continue
            seen.add(n)
            updated.append(n)
        if new_name not in seen:
            updated.append(new_name)
        self._save_registered_projects(updated)
        result["projects"] = self.list_projects()
        return result

    @staticmethod
    def _valid_folder_segment(name: str) -> str:
        name = (name or "").strip()
        if not name:
            raise ValueError("文件夹名不能为空")
        if name in (".", ".."):
            raise ValueError("文件夹名不可用")
        if any(sep in name for sep in ("/", "\\", ":", "*", "?", '"', "<", ">", "|")):
            raise ValueError("文件夹名不能包含 \\ / : * ? \" < > |")
        if len(name) > 80:
            raise ValueError("文件夹名过长（最多 80 字）")
        return name

    def create_folder(
        self,
        project: str,
        name: str,
        year: str | None = None,
        under: str = "",
    ) -> str:
        """新建空文件夹。

        - 无上级：建在 项目/夹名（与年份夹平级，不塞进 2026）
        - 上级是 项目/2026/…：跟在该路径下
        - 上级是 项目/业务夹/…：跟在该路径下
        year 参数仅在「无上级且显式要求进某年」时使用；默认不进年份。
        """
        self.ensure_layout()
        project = (project or "").strip()
        if not project or project in ("全部",):
            raise ValueError("请先选择左侧项目书脊（不能在「全部」下建夹）")
        name = self._valid_folder_segment(name)
        under = (under or "").replace("\\", "/").strip("/")
        under_parts: list[str] = []
        if under:
            under_parts = [p for p in under.split("/") if p]
            if any(p.startswith(".") or p in SKIP_DIR_NAMES for p in under_parts):
                raise ValueError("非法上级路径")
            if under_parts[0] == project:
                under_parts = under_parts[1:]
        if under_parts:
            dest = self.root / project
            for p in under_parts:
                dest = dest / p
            dest = dest / name
        else:
            # 与 2026 等年份夹平级；仅当调用方显式传 year 才进年份
            year = (year or "").strip()
            if year:
                if not (year.isdigit() and len(year) == 4):
                    raise ValueError("年份须为四位数字")
                dest = self.root / project / year / name
            else:
                dest = self.root / project / name
        dest = dest.resolve()
        if not str(dest).startswith(str(self.root)):
            raise ValueError("非法路径")
        dest.mkdir(parents=True, exist_ok=True)
        keep = dest / FOLDER_KEEP
        if not keep.exists():
            keep.write_text("", encoding="utf-8")
        rel = self.rel_of(dest)
        # 新建子夹时带上母夹标签（写入本夹 meta，界面立刻能看到）
        parent_tags = self.inherited_tags(rel)
        if parent_tags:
            m = self.load_meta(rel)
            m.path = rel
            m.tags = self.merge_tag_lists(parent_tags, list(m.tags))
            self.save_meta(m)
        return rel

    def list_folders(self) -> list[str]:
        """列出项目下全部文件夹（含空夹、年份夹）。

        含：项目/2026、项目/业务夹/…、项目/年份/业务夹/…
        """
        self.ensure_layout()
        out: list[str] = []
        if not self.root.exists():
            return out
        for dirpath, dirnames, _filenames in os.walk(self.root):
            dirnames[:] = [
                d for d in dirnames
                if d not in SKIP_DIR_NAMES and not d.startswith(".")
            ]
            base = Path(dirpath)
            if base == self.root:
                continue
            try:
                rel = self.rel_of(base)
            except ValueError:
                continue
            if rel.startswith(".archive"):
                continue
            parts = [p for p in rel.split("/") if p]
            if len(parts) < 2:
                continue
            out.append(rel)
        out.sort()
        return out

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

    def _tag_caches(self) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
        """一次扫描/回填内复用：own_cache / inherited_cache。"""
        return {}, {}

    def _own_folder_tags_cached(self, prefix: str, own_cache: dict[str, list[str]]) -> list[str]:
        pref = str(prefix).replace("\\", "/").strip("/")
        if not pref:
            return []
        hit = own_cache.get(pref)
        if hit is not None:
            return hit
        tags = [str(t).strip() for t in self.load_meta(pref).tags if str(t).strip()]
        own_cache[pref] = tags
        return tags

    def _inherited_tags_cached(
        self,
        rel: str,
        own_cache: dict[str, list[str]],
        inh_cache: dict[str, list[str]],
    ) -> list[str]:
        """母夹标签；按路径前缀递推缓存，避免每个文件重复读上级 meta。"""
        rel = str(rel).replace("\\", "/").strip("/")
        parts = [p for p in rel.split("/") if p]
        # 文件：继承 = 所有上级夹 own；夹自身不计入 inherited
        # 对前缀 pref=a/b，inherited(a/b) = own(a)∪… 不含 own(a/b)
        key = "/".join(parts[:-1]) if parts else ""
        # 若 rel 是文件夹路径用于 effective，caller 传 rel 为夹路径时 ancestors 不含自身
        # 统一：inherited(rel) 看 ancestor_prefixes(rel)
        cache_key = rel
        hit = inh_cache.get(cache_key)
        if hit is not None:
            return hit
        ancestors = self.ancestor_prefixes(rel)
        if not ancestors:
            inh_cache[cache_key] = []
            return []
        parent = ancestors[-1]
        parent_inh = self._inherited_tags_cached(parent, own_cache, inh_cache)
        tags = self.merge_tag_lists(parent_inh, self._own_folder_tags_cached(parent, own_cache))
        inh_cache[cache_key] = tags
        return tags

    def _effective_tags_cached(
        self,
        rel: str,
        own: list[str] | None,
        own_cache: dict[str, list[str]],
        inh_cache: dict[str, list[str]],
    ) -> list[str]:
        own_tags = list(own) if own is not None else self._own_folder_tags_cached(rel, own_cache)
        return self.merge_tag_lists(
            self._inherited_tags_cached(rel, own_cache, inh_cache),
            own_tags,
        )

    def scan(self) -> list[Entry]:
        self.ensure_layout()
        own_cache, inh_cache = self._tag_caches()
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
            # 文件标签 = 自身 ∪ 各级母夹（如 西井/西三盘区 下文件带上「西井」）
            tags = self._effective_tags_cached(rel, list(meta.tags), own_cache, inh_cache)
            out.append(
                Entry(
                    path=rel,
                    name=p.name,
                    project=project,
                    year=year,
                    size=st.st_size,
                    mtime=st.st_mtime,
                    ext=p.suffix.lower(),
                    tags=tags,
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

    def resolve_import_dir(self, project: str, year: str | None, under: str = "") -> Path:
        """导入落点目录。

        - 无 under：项目/年份
        - under 含年份段：项目/2026/…
        - under 为业务夹：项目/业务夹（与年份平级，不塞进 2026）
        """
        project = (project or "未分类").strip() or "未分类"
        year = (year or str(datetime.now().year)).strip()
        under = (under or "").replace("\\", "/").strip("/")
        if not under:
            return self.root / project / year
        parts = [p for p in under.split("/") if p]
        if parts and parts[0] == project:
            parts = parts[1:]
        if not parts:
            return self.root / project / year
        return (self.root / project).joinpath(*parts)

    def import_bytes(
        self,
        relative_name: str,
        data: bytes,
        project: str,
        year: str | None = None,
        under: str = "",
    ) -> str:
        """浏览器上传：relative_name 可为 folder/sub/a.pdf。"""
        self.ensure_layout()
        project = (project or "未分类").strip() or "未分类"
        year = (year or str(datetime.now().year)).strip()
        rel_name = relative_name.replace("\\", "/").lstrip("/").lstrip(".")
        if not rel_name or ".." in rel_name.split("/"):
            raise ValueError("非法文件名")
        dest = self.resolve_import_dir(project, year, under) / Path(rel_name)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest = self._unique_dest(dest)
        dest.write_bytes(data)
        rel = self.rel_of(dest)
        self._ensure_meta_with_inherited_tags(rel)
        # 浏览器上传可能顺带建出中间夹，一并带上母夹标签
        for pref in self.ancestor_prefixes(rel):
            try:
                own = self.own_folder_tags(pref)
                need = self.effective_tags(pref, own=own)
                if need and need != own:
                    self._merge_tags_into_meta(pref, need)
            except Exception:
                pass
        return rel

    def import_file(self, src: Path, project: str, year: str | None = None, under: str = "") -> str:
        self.ensure_layout()
        project = (project or "未分类").strip() or "未分类"
        year = (year or str(datetime.now().year)).strip()
        dest_dir = self.resolve_import_dir(project, year, under)
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = self._unique_dest(dest_dir / src.name)
        shutil.copy2(src, dest)
        rel = self.rel_of(dest)
        self._ensure_meta_with_inherited_tags(rel)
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

    def _normalize_under(self, project: str, year: str, under: str) -> str:
        """只剥重复项目名，保留业务夹路径（可与年份平级）。"""
        under = (under or "").replace("\\", "/").strip("/")
        if not under:
            return ""
        parts = [p for p in under.split("/") if p]
        if parts and parts[0] == project:
            parts = parts[1:]
        return "/".join(parts)

    def import_folder(
        self,
        src_dir: Path,
        project: str,
        year: str | None = None,
        on_progress=None,
        under: str = "",
    ) -> list[str]:
        """整夹导入。有 under 时落到该业务夹下，不再强行进年份。"""
        self.ensure_layout()
        src_dir = src_dir.resolve()
        if not src_dir.is_dir():
            raise ValueError("不是文件夹")
        folder_name = src_dir.name.strip() or "导入文件夹"
        year = (year or str(datetime.now().year)).strip()
        project = (project or "未分类").strip() or "未分类"
        under = (under or "").replace("\\", "/").strip("/")

        if under:
            nest_base = self.resolve_import_dir(project, year, under) / folder_name
        elif project in ("未分类", "全部"):
            project = folder_name
            nest_base = self.root / project / year
        else:
            nest_base = self.root / project / year / folder_name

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
                dest = nest_base / rel_inside
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest = self._unique_dest(dest)
                shutil.copy2(src, dest)
                rel = self.rel_of(dest)
                if not self._meta_path(rel).exists():
                    self.save_meta(Meta.empty(rel))
                imported.append(rel)
                done += 1
                if on_progress:
                    on_progress(done, total, name)
        # 导入新建的夹/文件立刻带上母夹标签（与「新建子夹」一致）
        try:
            self.backfill_inherited_file_tags(self.rel_of(nest_base))
        except Exception:
            pass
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
        """列出某相对目录前缀下的全部文件（含该前缀本身若是文件）。

        只扫该前缀子树，避免为局部操作全库 scan。
        """
        prefix = prefix.replace("\\", "/").strip("/")
        if not prefix:
            return []
        try:
            base = self.absolute(prefix)
        except ValueError:
            return []
        if base.is_file():
            try:
                st = base.stat()
            except OSError:
                return []
            meta = self.load_meta(prefix)
            project, year = self.parse_project_year(prefix)
            own_cache, inh_cache = self._tag_caches()
            return [
                Entry(
                    path=prefix,
                    name=base.name,
                    project=project,
                    year=year,
                    size=st.st_size,
                    mtime=st.st_mtime,
                    ext=base.suffix.lower(),
                    tags=self._effective_tags_cached(prefix, list(meta.tags), own_cache, inh_cache),
                    note=meta.note,
                    favorite=meta.favorite,
                )
            ]
        if not base.is_dir():
            return []
        own_cache, inh_cache = self._tag_caches()
        out: list[Entry] = []
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = [
                d for d in dirnames if d not in SKIP_DIR_NAMES and not d.startswith(".")
            ]
            root = Path(dirpath)
            for name in filenames:
                if name.startswith(".") or name == FOLDER_KEEP:
                    continue
                p = root / name
                if not (p.suffix.lower() in DOC_EXTS or p.suffix):
                    continue
                try:
                    st = p.stat()
                    rel = self.rel_of(p)
                except (OSError, ValueError):
                    continue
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
                        tags=self._effective_tags_cached(
                            rel, list(meta.tags), own_cache, inh_cache
                        ),
                        note=meta.note,
                        favorite=meta.favorite,
                    )
                )
        out.sort(key=lambda e: e.mtime, reverse=True)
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

    def _migrate_prefix_metas(self, src_prefix: str, target_root: str) -> int:
        """整夹移动/改名后：把仍挂在旧前缀上的 meta（多为文件夹）迁到新路径并合并标签。

        文件 meta 一般已由 _move_meta 处理；这里补迁夹级标签，避免「自己的标签」落成孤儿。
        """
        src_prefix = src_prefix.replace("\\", "/").strip("/")
        target_root = target_root.replace("\\", "/").strip("/")
        if not src_prefix or not target_root or src_prefix == target_root:
            return 0
        if not self.meta_dir.exists():
            return 0
        migrated = 0
        for p in list(self.meta_dir.glob("*.json")):
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                continue
            old_path = str(data.get("path") or "").replace("\\", "/").strip("/")
            if not old_path:
                continue
            if old_path != src_prefix and not old_path.startswith(src_prefix + "/"):
                continue
            under = old_path[len(src_prefix) :].lstrip("/")
            new_path = f"{target_root}/{under}" if under else target_root
            if new_path == old_path:
                continue
            old_tags = [str(t).strip() for t in (data.get("tags") or []) if str(t).strip()]
            old_note = str(data.get("note") or "")
            old_fav = bool(data.get("favorite"))
            try:
                p.unlink(missing_ok=True)
            except Exception:
                pass
            # 新路径若已有 meta（文件已迁过），合并标签，不覆盖备注/收藏除非旧的有值
            cur = self.load_meta(new_path)
            cur.path = new_path
            cur.tags = self.merge_tag_lists(list(cur.tags), old_tags)
            if old_note and not cur.note:
                cur.note = old_note
            if old_fav:
                cur.favorite = True
            self.save_meta(cur)
            migrated += 1
        return migrated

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

    def move_folder_into(self, src_prefix: str, dest_prefix: str) -> dict:
        """把源文件夹整夹挪到目标文件夹里面，保留夹名与内部结构。

        例：src=地质/2026/w23082…  dest=地质/2026/完成的钻孔导入
        → 地质/2026/完成的钻孔导入/w23082…/…
        """
        src_prefix = src_prefix.replace("\\", "/").strip("/")
        dest_prefix = dest_prefix.replace("\\", "/").strip("/")
        if not src_prefix or not dest_prefix:
            raise ValueError("缺少源或目标文件夹")
        if src_prefix == dest_prefix or dest_prefix.startswith(src_prefix + "/"):
            raise ValueError("不能移入自身或其子夹")

        src_parts = [p for p in src_prefix.split("/") if p]
        folder_name = src_parts[-1]
        target_root = f"{dest_prefix}/{folder_name}"
        # 已经正好在目标下（dest/夹名）才算到位；深层子路径仍可上移到平级
        if src_prefix == target_root:
            return {
                "moved": [],
                "count": 0,
                "errors": [],
                "prefix": src_prefix,
                "target": target_root,
            }

        entries = self.entries_under(src_prefix)
        # 空夹：只挪目录占位
        if not entries:
            src_dir = self.absolute(src_prefix)
            dest_dir = self.absolute(target_root)
            if src_dir.is_dir():
                dest_dir.parent.mkdir(parents=True, exist_ok=True)
                if dest_dir.exists():
                    raise ValueError(f"目标已存在：{target_root}")
                shutil.move(str(src_dir), str(dest_dir))
                keep = dest_dir / FOLDER_KEEP
                if not keep.exists():
                    keep.write_text("", encoding="utf-8")
                self._migrate_prefix_metas(src_prefix, target_root)
                try:
                    self.backfill_inherited_file_tags(target_root)
                except Exception:
                    pass
                return {
                    "moved": [{"from": src_prefix, "to": target_root}],
                    "count": 1,
                    "errors": [],
                    "prefix": src_prefix,
                    "target": target_root,
                }
            raise FileNotFoundError(f"文件夹不存在：{src_prefix}")

        moved = []
        errors = []
        for e in entries:
            try:
                under = e.path[len(src_prefix) :].lstrip("/")
                target = f"{target_root}/{under}" if under else target_root
                if target == e.path:
                    continue
                new_rel = self.move_to_rel(e.path, target)
                moved.append({"from": e.path, "to": new_rel})
            except Exception as exc:
                errors.append(f"{e.path}: {exc}")

        try:
            src_dir = self.absolute(src_prefix)
            if src_dir.is_dir():
                for dirpath, _dn, filenames in os.walk(src_dir, topdown=False):
                    p = Path(dirpath)
                    for name in filenames:
                        if name.startswith(".") or name == FOLDER_KEEP:
                            try:
                                (p / name).unlink(missing_ok=True)
                            except Exception:
                                pass
                    try:
                        if p.exists() and not any(p.iterdir()):
                            p.rmdir()
                    except Exception:
                        pass
                self._cleanup_empty_parents(src_dir.parent if not src_dir.exists() else src_dir)
        except Exception:
            pass

        # 夹级 meta 不会随文件 _move_meta 走，必须单独迁，否则「夹自己的标签」会丢
        self._migrate_prefix_metas(src_prefix, target_root)
        try:
            self.backfill_inherited_file_tags(target_root)
        except Exception:
            pass

        return {
            "moved": moved,
            "count": len(moved),
            "errors": errors,
            "prefix": src_prefix,
            "target": target_root,
        }

    def rename_folder(self, prefix: str, new_name: str) -> dict:
        """只改夹名，位置与内部结构不变。"""
        prefix = prefix.replace("\\", "/").strip("/")
        new_name = (new_name or "").strip()
        if not prefix:
            raise ValueError("缺少文件夹路径")
        if not new_name:
            raise ValueError("新名称不能为空")
        if any(ch in new_name for ch in '\\/:*?"<>|'):
            raise ValueError("名称不能包含 \\ / : * ? \" < > |")
        if new_name in (".", "..") or new_name.startswith("."):
            raise ValueError("非法文件夹名")

        parts = [p for p in prefix.split("/") if p]
        old_name = parts[-1]
        if old_name == new_name:
            return {"renamed": [], "count": 0, "errors": [], "prefix": prefix, "target": prefix}

        parent = "/".join(parts[:-1])
        target_root = f"{parent}/{new_name}" if parent else new_name
        src_dir = self.absolute(prefix)
        dest_dir = self.absolute(target_root)
        if not src_dir.is_dir():
            raise FileNotFoundError(f"文件夹不存在：{prefix}")
        if dest_dir.exists():
            raise ValueError(f"已存在同名文件夹：{new_name}")

        entries = self.entries_under(prefix)
        if not entries:
            dest_dir.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src_dir), str(dest_dir))
            keep = dest_dir / FOLDER_KEEP
            if not keep.exists():
                keep.write_text("", encoding="utf-8")
            self._migrate_prefix_metas(prefix, target_root)
            try:
                self.backfill_inherited_file_tags(target_root)
            except Exception:
                pass
            return {
                "renamed": [{"from": prefix, "to": target_root}],
                "count": 1,
                "errors": [],
                "prefix": prefix,
                "target": target_root,
            }

        moved = []
        errors = []
        for e in entries:
            try:
                under = e.path[len(prefix) :].lstrip("/")
                target = f"{target_root}/{under}" if under else target_root
                new_rel = self.move_to_rel(e.path, target)
                moved.append({"from": e.path, "to": new_rel})
            except Exception as exc:
                errors.append(f"{e.path}: {exc}")

        try:
            if src_dir.is_dir():
                for dirpath, _dn, filenames in os.walk(src_dir, topdown=False):
                    p = Path(dirpath)
                    for name in filenames:
                        if name.startswith(".") or name == FOLDER_KEEP:
                            try:
                                (p / name).unlink(missing_ok=True)
                            except Exception:
                                pass
                    try:
                        if p.exists() and not any(p.iterdir()):
                            p.rmdir()
                    except Exception:
                        pass
                self._cleanup_empty_parents(src_dir.parent if not src_dir.exists() else src_dir)
        except Exception:
            pass

        self._migrate_prefix_metas(prefix, target_root)
        try:
            self.backfill_inherited_file_tags(target_root)
        except Exception:
            pass

        return {
            "renamed": moved,
            "count": len(moved),
            "errors": errors,
            "prefix": prefix,
            "target": target_root,
        }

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
        self._migrate_prefix_metas(prefix, target_prefix)
        try:
            self.backfill_inherited_file_tags(target_prefix)
        except Exception:
            pass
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

    @staticmethod
    def merge_tag_lists(*lists: list[str]) -> list[str]:
        """按出现顺序合并标签，去重。"""
        out: list[str] = []
        seen: set[str] = set()
        for lst in lists:
            for t in lst or []:
                t = str(t).strip()
                if not t or t in seen:
                    continue
                seen.add(t)
                out.append(t)
        return out

    @staticmethod
    def ancestor_prefixes(rel: str) -> list[str]:
        """上级路径列表，自顶向下，不含自身。如 a/b/c → [a, a/b]。"""
        parts = [p for p in str(rel).replace("\\", "/").strip("/").split("/") if p]
        if len(parts) <= 1:
            return []
        return ["/".join(parts[:i]) for i in range(1, len(parts))]

    def _ensure_meta_with_inherited_tags(self, rel: str) -> None:
        """新建文件/夹 meta 时立刻合并母夹标签，避免导入后空白。"""
        rel = str(rel).replace("\\", "/").strip("/")
        if not rel:
            return
        fm = self.load_meta(rel)
        need = self.effective_tags(rel, own=list(fm.tags))
        fm.path = rel
        fm.tags = need
        self.save_meta(fm)

    def own_folder_tags(self, prefix: str) -> list[str]:
        pref = str(prefix).replace("\\", "/").strip("/")
        if not pref:
            return []
        return [str(t).strip() for t in self.load_meta(pref).tags if str(t).strip()]

    def inherited_tags(self, rel: str) -> list[str]:
        """母夹（各级上级文件夹）上的标签，不含自身。"""
        tags: list[str] = []
        for pref in self.ancestor_prefixes(rel):
            tags = self.merge_tag_lists(tags, self.own_folder_tags(pref))
        return tags

    def effective_tags(self, rel: str, own: list[str] | None = None) -> list[str]:
        """自身标签 ∪ 母夹标签。"""
        own_tags = list(own) if own is not None else self.own_folder_tags(rel)
        return self.merge_tag_lists(self.inherited_tags(rel), own_tags)

    def folder_tags_map(
        self,
        prefixes: list[str] | None = None,
        *,
        inherited: bool = False,
        own_cache: dict[str, list[str]] | None = None,
        inh_cache: dict[str, list[str]] | None = None,
    ) -> dict[str, list[str]]:
        """读取若干文件夹上的标签（有标签的才返回）。
        inherited=True 时合并母夹标签，用于界面展示。
        """
        if own_cache is None or inh_cache is None:
            own_cache, inh_cache = self._tag_caches()
        out: dict[str, list[str]] = {}
        paths = prefixes if prefixes is not None else self.list_folders()
        for pref in paths:
            pref = str(pref).replace("\\", "/").strip("/")
            if not pref:
                continue
            own = self._own_folder_tags_cached(pref, own_cache)
            tags = (
                self._effective_tags_cached(pref, own, own_cache, inh_cache)
                if inherited
                else own
            )
            if tags:
                out[pref] = list(tags)
        return out

    def _merge_tags_into_meta(self, rel: str, tags: list[str]) -> bool:
        """把 tags 合并进路径对应 meta；有变化则保存并返回 True。"""
        fm = self.load_meta(rel)
        before = list(fm.tags)
        merged = self.merge_tag_lists(before, tags)
        if merged == before:
            return False
        fm.path = rel.replace("\\", "/").strip("/")
        fm.tags = merged
        self.save_meta(fm)
        return True

    def set_folder_tags(self, prefix: str, tags: list[str], sync: bool = True) -> dict:
        """给文件夹打标签；sync=True 时把「母夹∪本夹」合并到下级文件夹和全部文件。"""
        prefix = prefix.replace("\\", "/").strip("/")
        if not prefix or prefix.startswith(".archive"):
            raise ValueError("非法文件夹路径")
        try:
            folder = self.absolute(prefix)
        except ValueError as exc:
            raise ValueError("非法路径") from exc
        if not folder.exists() or not folder.is_dir():
            raise FileNotFoundError(f"文件夹不存在：{prefix}")

        clean = self.merge_tag_lists(tags or [])
        meta = self.load_meta(prefix)
        meta.path = prefix
        meta.tags = clean
        self.save_meta(meta)

        # 同步：带上各级母夹标签（如给西三盘区打「西三」时，文件/子夹也带上「西井」）
        to_sync = self.merge_tag_lists(self.inherited_tags(prefix), clean)

        synced_files = 0
        synced_folders = 0
        errors: list[str] = []
        if sync and to_sync:
            # 下级文件夹：写入「该夹生效标签」（含本夹刚保存的 + 更上级）
            for pref in self.list_folders():
                if pref == prefix or not pref.startswith(prefix + "/"):
                    continue
                try:
                    # 对每个子夹用其完整生效标签，避免只推送本夹标签、漏掉中间母夹后来补的标签
                    need = self.effective_tags(pref)
                    if self._merge_tags_into_meta(pref, need):
                        synced_folders += 1
                except Exception as exc:
                    errors.append(f"{pref}: {exc}")
            # 下级文件：同样按文件路径合并全部母夹标签
            for e in self.entries_under(prefix):
                try:
                    fm = self.load_meta(e.path)
                    need = self.effective_tags(e.path, own=list(fm.tags))
                    if self._merge_tags_into_meta(e.path, need):
                        synced_files += 1
                except Exception as exc:
                    errors.append(f"{e.path}: {exc}")
        elif sync and not to_sync:
            # 清空夹标签时不同步删，避免误伤
            pass

        return {
            "prefix": prefix,
            "tags": clean,
            "effective_tags": to_sync,
            "synced": synced_files + synced_folders,
            "synced_files": synced_files,
            "synced_folders": synced_folders,
            "file_count": len(self.entries_under(prefix)),
            "errors": errors,
        }

    def backfill_inherited_file_tags(self, prefix: str = "") -> dict:
        """把母夹标签补写进下级文件夹 + 文件 meta（界面与手机云端都能看到）。"""
        prefix = prefix.replace("\\", "/").strip("/")
        synced_files = 0
        synced_folders = 0
        errors: list[str] = []
        own_cache, inh_cache = self._tag_caches()

        for pref in self.list_folders():
            if prefix and pref != prefix and not pref.startswith(prefix + "/"):
                continue
            try:
                own = self._own_folder_tags_cached(pref, own_cache)
                merged = self._effective_tags_cached(pref, own, own_cache, inh_cache)
                if merged != own:
                    m = self.load_meta(pref)
                    m.path = pref
                    m.tags = merged
                    self.save_meta(m)
                    own_cache[pref] = list(merged)
                    synced_folders += 1
            except Exception as exc:
                errors.append(f"{pref}: {exc}")

        entries = self.entries_under(prefix) if prefix else self.scan()
        for e in entries:
            try:
                fm = self.load_meta(e.path)
                before = list(fm.tags)
                merged = self._effective_tags_cached(
                    e.path, list(fm.tags), own_cache, inh_cache
                )
                if merged != before:
                    fm.tags = merged
                    self.save_meta(fm)
                    synced_files += 1
            except Exception as exc:
                errors.append(f"{e.path}: {exc}")
        return {
            "synced": synced_files + synced_folders,
            "synced_files": synced_files,
            "synced_folders": synced_folders,
            "errors": errors,
            "prefix": prefix,
        }

    @staticmethod
    def is_under_template_folder(rel: str) -> bool:
        parts = [p for p in str(rel).replace("\\", "/").strip("/").split("/") if p]
        return TEMPLATE_FOLDER_NAME in parts

    @staticmethod
    def _decode_bytes(data: bytes) -> str:
        for enc in ("utf-8-sig", "utf-8", "gbk", "gb2312"):
            try:
                return data.decode(enc)
            except Exception:
                pass
        return data.decode("latin-1", errors="ignore")

    @staticmethod
    def _col_shift(col: str, delta: int) -> str:
        n = 0
        for ch in col:
            n = n * 26 + (ord(ch) - 64)
        n += delta
        s = ""
        while n:
            n, r = divmod(n - 1, 26)
            s = chr(65 + r) + s
        return s

    @staticmethod
    def _has_declination_label(text: object) -> bool:
        """「偏角」或「磁偏角」都算。"""
        s = str(text or "")
        return bool(DECLINATION_LABEL_RE.search(s))

    @staticmethod
    def _declination_label_in(text: object) -> str:
        s = str(text or "")
        if "磁偏角" in s:
            return "磁偏角"
        if "偏角" in s:
            return "偏角"
        return DECLINATION_TAG

    def detect_declination(self, path: Path) -> dict | None:
        """若文件前 DECLINATION_SCAN_ROWS 行出现「偏角/磁偏角」，返回 {decl, note}；否则 None。"""
        if not path.is_file():
            return None
        suf = path.suffix.lower()
        max_row = DECLINATION_SCAN_ROWS
        try:
            if suf == ".csv":
                text = self._decode_bytes(path.read_bytes()[:800_000])
                import csv
                import io

                rows = list(csv.reader(io.StringIO(text)))[:max_row]
                if not rows:
                    return None
                found = None
                for ri, row in enumerate(rows):
                    for ci, cell in enumerate(row):
                        if self._has_declination_label(cell):
                            found = (ri, ci, cell)
                            break
                    if found:
                        break
                if not found:
                    return None
                ri, ci, cell = found
                label = self._declination_label_in(cell)
                if ri == 0:
                    vals = []
                    for r in rows[1:]:
                        if ci < len(r) and str(r[ci]).strip():
                            vals.append(str(r[ci]).strip())
                    uniq = list(dict.fromkeys(vals))
                    return {
                        "decl": uniq[0] if len(uniq) == 1 else (";".join(uniq[:6]) if uniq else None),
                        "note": f"前{max_row}行含列「{label}」",
                    }
                row = rows[ri]
                for k in range(ci + 1, min(ci + 6, len(row))):
                    if re.match(r"^[-+]?\d+(\.\d+)?$", str(row[k]).strip()):
                        return {"decl": str(row[k]).strip(), "note": f"行{ri + 1}「{label}」"}
                return {"decl": None, "note": f"行{ri + 1}含「{label}」"}

            if suf in {".xlsx", ".xlsm"}:
                import zipfile

                with zipfile.ZipFile(path) as z:
                    shared: list[str] = []
                    if "xl/sharedStrings.xml" in z.namelist():
                        xml = z.read("xl/sharedStrings.xml").decode("utf-8", "ignore")
                        shared = re.findall(r"<t[^>]*>(.*?)</t>", xml, flags=re.S)
                    for name in sorted(
                        n
                        for n in z.namelist()
                        if n.startswith("xl/worksheets/") and n.endswith(".xml")
                    ):
                        xml = z.read(name).decode("utf-8", "ignore")
                        grid: dict[tuple[int, str], str] = {}
                        for m in re.finditer(
                            r'<c r="([A-Z]+)(\d+)"([^/]*?)(?:/>|>(.*?)</c>)',
                            xml,
                            flags=re.S,
                        ):
                            col, row, attrs, body = (
                                m.group(1),
                                int(m.group(2)),
                                m.group(3),
                                m.group(4) or "",
                            )
                            if row > max_row:
                                continue
                            if 't="s"' in attrs:
                                vm = re.search(r"<v>(\d+)</v>", body)
                                val = shared[int(vm.group(1))] if vm else ""
                            else:
                                vm = re.search(r"<v>(.*?)</v>", body)
                                val = vm.group(1) if vm else ""
                            grid[(row, col)] = val
                        for (row, col), val in grid.items():
                            if not self._has_declination_label(val):
                                continue
                            label = self._declination_label_in(val)
                            for d in range(1, 8):
                                v = grid.get((row, self._col_shift(col, d)), "")
                                if re.match(r"^[-+]?\d+(\.\d+)?$", str(v).strip()):
                                    return {
                                        "decl": str(v).strip(),
                                        "note": f"前{max_row}行 {col}{row}「{label}」",
                                    }
                            vals = []
                            for r in range(row + 1, max_row + 1):
                                v = grid.get((r, col), "")
                                if re.match(r"^[-+]?\d+(\.\d+)?$", str(v).strip()):
                                    vals.append(str(v).strip())
                            if vals:
                                uniq = list(dict.fromkeys(vals))
                                return {
                                    "decl": ";".join(uniq[:6]),
                                    "note": f"前{max_row}行 列{col}「{label}」",
                                }
                            return {
                                "decl": None,
                                "note": f"前{max_row}行见{col}{row}「{label}」",
                            }
                return None

            if suf in {".txt", ".tsv", ".dat", ".log", ".md"}:
                text = self._decode_bytes(path.read_bytes()[:200_000])
                for i, line in enumerate(text.splitlines()[:max_row]):
                    if not self._has_declination_label(line):
                        continue
                    label = self._declination_label_in(line)
                    m = re.search(
                        r"(?:磁)?偏角\s*[：:=]?\s*([-+]?\d+(?:\.\d+)?)",
                        line,
                    )
                    if m:
                        return {"decl": m.group(1), "note": f"行{i + 1}「{label}」"}
                    return {"decl": None, "note": f"行{i + 1}「{label}」"}
        except Exception:
            return None
        return None

    def suggest_declination_tags(self, rels: list[str]) -> list[dict]:
        """「导入模版文件」下、前5行含偏角/磁偏角、且尚未打该标签的文件 → 推荐列表（不写入）。"""
        out: list[dict] = []
        seen: set[str] = set()
        for raw in rels or []:
            rel = str(raw).replace("\\", "/").strip("/")
            if not rel or rel in seen:
                continue
            seen.add(rel)
            if not self.is_under_template_folder(rel):
                continue
            try:
                path = self.absolute(rel)
            except ValueError:
                continue
            if not path.is_file():
                continue
            hit = self.detect_declination(path)
            if not hit:
                continue
            own = [str(t).strip() for t in self.load_meta(rel).tags if str(t).strip()]
            if DECLINATION_TAG in own:
                continue
            out.append(
                {
                    "path": rel,
                    "name": Path(rel).name,
                    "tag": DECLINATION_TAG,
                    "decl": hit.get("decl"),
                    "note": hit.get("note") or "",
                }
            )
        return out

    def add_tag_to_paths(self, rels: list[str], tag: str) -> dict:
        """给若干文件合并追加标签（不删原有标签）。"""
        tag = str(tag or "").strip()
        if not tag:
            raise ValueError("标签为空")
        updated: list[str] = []
        skipped: list[str] = []
        errors: list[str] = []
        for raw in rels or []:
            rel = str(raw).replace("\\", "/").strip("/")
            if not rel:
                continue
            try:
                path = self.absolute(rel)
                if not path.exists() or not path.is_file():
                    errors.append(f"{rel}: 不存在")
                    continue
                m = self.load_meta(rel)
                before = list(m.tags)
                if tag in before:
                    skipped.append(rel)
                    continue
                m.path = rel
                m.tags = self.merge_tag_lists(before, [tag])
                self.save_meta(m)
                updated.append(rel)
            except Exception as exc:
                errors.append(f"{rel}: {exc}")
        return {
            "tag": tag,
            "updated": updated,
            "skipped": skipped,
            "errors": errors,
            "count": len(updated),
        }

    def delete_folder(self, prefix: str) -> dict:
        """删除某相对目录下全部归档文件（含空夹占位 .keep）。"""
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
                for dirpath, dirnames, filenames in os.walk(src_dir, topdown=False):
                    p = Path(dirpath)
                    for name in filenames:
                        # 清掉占位与隐藏文件，否则空夹删不掉
                        if name.startswith(".") or name == FOLDER_KEEP:
                            try:
                                (p / name).unlink(missing_ok=True)
                            except Exception as exc:
                                errors.append(f"{p / name}: {exc}")
                    try:
                        if p.exists() and p.is_dir() and not any(p.iterdir()):
                            p.rmdir()
                            if self.rel_of(p) not in deleted:
                                deleted.append(self.rel_of(p))
                    except Exception:
                        pass
                self._cleanup_empty_parents(src_dir.parent if not src_dir.exists() else src_dir)
        except Exception as exc:
            errors.append(str(exc))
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

    def _preferred_projects(self, entries: list[Entry]) -> list[str]:
        """可用的正式项目：登记项目 ∪ 库内项目，按文件数优先。"""
        counts: dict[str, int] = {}
        for e in entries:
            if e.project and e.project != "未分类":
                counts[e.project] = counts.get(e.project, 0) + 1
        for p in self._load_registered_projects():
            if p and p != "未分类":
                counts.setdefault(p, 0)
        return sorted(counts.keys(), key=lambda n: (-counts.get(n, 0), n.lower()))

    def suggest_organize(self, only_messy: bool = True) -> list[dict]:
        """预览智能整理：未分类必须提出去；已有标签/已在正式项目下的不碰。"""
        entries = self.scan()
        known = sorted({e.project for e in entries if e.project} | set(self._load_registered_projects()))
        preferred = self._preferred_projects(entries)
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
            # 夹内若全部已有标签，整夹也不整理
            if all(e.tags for e in group):
                continue
            parts = pref.split("/")
            folder_name = parts[2] if len(parts) >= 3 else parts[0]
            from_proj = parts[0]
            from_year = parts[1] if len(parts) > 1 else ""
            to_proj = folder_name if from_proj in ("", "未分类") else from_proj
            for p in sorted(known, key=len, reverse=True):
                if p != "未分类" and (p in folder_name or folder_name in p):
                    to_proj = p
                    break
            if to_proj in ("", "未分类") and preferred:
                to_proj = preferred[0]
            years = [self.guess_year(e.name, e.mtime) for e in group]
            to_year = max(set(years), key=years.count) if years else str(datetime.now().year)
            if from_year and from_year.isdigit():
                to_year = from_year
            messy = from_proj in ("", "未分类") or to_proj != from_proj
            if only_messy and not messy:
                continue
            if to_proj in ("", "未分类"):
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

        # 2) 散落单文件：已有标签跳过；未分类必须建议挪到正式项目
        for e in entries:
            if e.path in covered:
                continue
            if e.tags:
                continue
            proj = self.guess_project(e.path, e.name, known)
            year = self.guess_year(e.name, e.mtime)
            if proj in ("", "未分类") and preferred:
                proj = preferred[0]
            # 已在正式项目下 → 不整理
            if e.project not in ("", "未分类") and e.year and e.project == proj:
                continue
            if proj in ("", "未分类"):
                continue
            messy = (
                e.project in ("", "未分类")
                or not e.year
                or e.path.count("/") < 2
                or "/未分类/" in f"/{e.path}/"
            )
            if only_messy and not messy:
                continue
            target = f"{proj}/{year}/{e.name}".replace("\\", "/")
            if e.path == target:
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
