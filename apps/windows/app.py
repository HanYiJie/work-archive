"""工作归档 · Windows 本地服务。"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
# 部分环境（PYTHONSAFEPATH / 特殊启动器）不会把脚本目录加入 sys.path
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import socket
from urllib.parse import unquote

from flask import Flask, jsonify, request, send_file, send_from_directory

from archive_core import ArchiveStore

CONFIG_PATH = ROOT / "config.json"
STATIC = ROOT / "web"

app = Flask(__name__, static_folder=str(STATIC), static_url_path="")


@app.after_request
def add_cors(resp):
    """手机 App 局域网访问。"""
    resp.headers["Access-Control-Allow-Origin"] = "*"
    resp.headers["Access-Control-Allow-Headers"] = "Content-Type"
    resp.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    return resp


@app.route("/api/<path:_any>", methods=["OPTIONS"])
def api_options(_any):
    return ("", 204)

_scan_cache: dict = {"key": None, "at": 0.0, "entries": []}
_scan_lock = threading.Lock()
_jobs: dict[str, dict] = {}
_jobs_lock = threading.Lock()


# 一键连接候选：D 盘优先（坚果云常改到 D:\我的坚果云）
DEFAULT_ROOT_CANDIDATES = [
    Path(r"D:\我的坚果云\工作归档"),
    Path(r"D:\Nutstore\工作归档"),
    Path(r"D:\坚果云\工作归档"),
    Path.home() / "Nutstore" / "工作归档",
    Path(r"C:\Users\PC\Nutstore\工作归档"),
]


def discover_archive_roots() -> list[Path]:
    """扫描常见坚果云根下的「工作归档」，D 盘优先。"""
    found: list[Path] = []
    seen: set[str] = set()

    def add(p: Path) -> None:
        try:
            if not p.exists() or not p.is_dir():
                return
            key = str(p.resolve()).lower()
            if key in seen:
                return
            seen.add(key)
            found.append(p.resolve())
        except Exception:
            return

    for cand in DEFAULT_ROOT_CANDIDATES:
        add(cand)

    # 扫 D:/E: 上常见坚果云根目录
    for drive in ("D:\\", "E:\\"):
        if not Path(drive).exists():
            continue
        for name in ("我的坚果云", "Nutstore", "坚果云", "坚果云同步"):
            root = Path(drive) / name
            add(root / "工作归档")
            # 若同步根下还没有「工作归档」，但根目录本身可作归档（含 .archive）
            if (root / ".archive").is_dir():
                add(root)

    # 用户主目录下
    home = Path.home()
    for name in ("Nutstore", "我的坚果云", "坚果云"):
        add(home / name / "工作归档")

    # D 盘路径排前面
    found.sort(key=lambda p: (0 if str(p).upper().startswith("D:") else 1, str(p).lower()))
    return found


def load_config() -> dict:
    cfg = {"archive_root": "", "host": "127.0.0.1", "port": 8766}
    if CONFIG_PATH.exists():
        try:
            raw = CONFIG_PATH.read_text(encoding="utf-8-sig")
            data = json.loads(raw)
            if isinstance(data, dict):
                cfg.update({k: data[k] for k in ("archive_root", "host", "port") if k in data})
        except Exception:
            pass
    return cfg


def save_config(cfg: dict) -> None:
    CONFIG_PATH.write_text(
        json.dumps(cfg, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def ensure_default_root(cfg: dict) -> dict:
    """若未配置或路径失效，自动挂上常见的坚果云「工作归档」（优先 D 盘）。"""
    root = (cfg.get("archive_root") or "").strip()
    if root and Path(root).exists():
        return cfg
    for cand in discover_archive_roots():
        cfg = dict(cfg)
        cfg["archive_root"] = str(cand)
        save_config(cfg)
        try:
            ArchiveStore(cand).ensure_layout()
        except Exception:
            pass
        return cfg
    return cfg


def store_or_error():
    cfg = load_config()
    root = (cfg.get("archive_root") or "").strip()
    if not root:
        return None, (jsonify({"ok": False, "error": "请先设置归档根目录（坚果云内的「工作归档」文件夹）"}), 400)
    path = Path(root)
    if not path.exists():
        return None, (jsonify({"ok": False, "error": f"目录不存在：{root}"}), 400)
    return ArchiveStore(path), None


def scan_entries(store: ArchiveStore, force: bool = False):
    key = str(store.root)
    now = time.time()
    with _scan_lock:
        if (
            not force
            and _scan_cache["key"] == key
            and now - float(_scan_cache["at"]) < 60.0
            and _scan_cache["entries"] is not None
        ):
            return list(_scan_cache["entries"])
        entries = store.scan()
        # 预计算检索串，前端也可二次过滤
        for e in entries:
            setattr(
                e,
                "_blob",
                " ".join([e.name, e.path, e.project, e.note, *e.tags]).lower(),
            )
        _scan_cache["key"] = key
        _scan_cache["at"] = now
        _scan_cache["entries"] = entries
        return list(entries)


def invalidate_scan_cache() -> None:
    with _scan_lock:
        _scan_cache["at"] = 0.0


def pick_folder_powershell(title: str = "选择文件夹") -> list[str]:
    """用 Windows Forms 选目录；结果写 UTF-8 临时文件，避免中文路径乱码。"""
    import tempfile

    out = Path(tempfile.gettempdir()) / f"workarchive_pick_{os.getpid()}.txt"
    try:
        if out.exists():
            out.unlink()
    except Exception:
        pass
    # 用单引号包路径；标题避免破坏脚本
    safe_title = title.replace("'", "''")
    out_ps = str(out).replace("'", "''")
    ps = f"""
Add-Type -AssemblyName System.Windows.Forms
$d = New-Object System.Windows.Forms.FolderBrowserDialog
$d.Description = '{safe_title}'
$d.ShowNewFolderButton = $true
$r = $d.ShowDialog()
if ($r -eq [System.Windows.Forms.DialogResult]::OK) {{
  $utf8 = New-Object System.Text.UTF8Encoding $false
  [System.IO.File]::WriteAllText('{out_ps}', $d.SelectedPath, $utf8)
}}
"""
    try:
        subprocess.run(
            ["powershell", "-NoProfile", "-STA", "-Command", ps],
            capture_output=True,
            timeout=300,
        )
    except Exception:
        return []
    if not out.exists():
        return []
    path = ""
    try:
        path = out.read_text(encoding="utf-8").strip().strip('"')
    except Exception:
        path = ""
    try:
        out.unlink()
    except Exception:
        pass
    if path and Path(path).exists():
        return [path]
    return []

@app.get("/")
def index():
    return send_from_directory(STATIC, "index.html")


def lan_ipv4_list() -> list[str]:
    ips: list[str] = []
    try:
        hostname = socket.gethostname()
        for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
            ip = info[4][0]
            if ip and not ip.startswith("127.") and ip not in ips:
                ips.append(ip)
    except Exception:
        pass
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        if ip and not ip.startswith("127.") and ip not in ips:
            ips.insert(0, ip)
    except Exception:
        pass
    return ips


@app.get("/api/config")
def api_get_config():
    cfg = ensure_default_root(load_config())
    root = (cfg.get("archive_root") or "").strip()
    exists = bool(root) and Path(root).exists()
    port = int(cfg.get("port") or 8766)
    host = cfg.get("host") or "0.0.0.0"
    ips = lan_ipv4_list()
    return jsonify({
        "ok": True,
        "archive_root": root,
        "exists": exists,
        "host": host,
        "port": port,
        "lan_ips": ips,
        "phone_urls": [f"http://{ip}:{port}" for ip in ips],
    })


@app.get("/api/download")
def api_download():
    """手机只读下载：按相对路径取文件，不写回归档。"""
    store, err = store_or_error()
    if err:
        return err
    rel = unquote(str(request.args.get("path") or "")).replace("\\", "/").lstrip("/")
    if not rel or ".." in rel.split("/"):
        return jsonify({"ok": False, "error": "非法路径"}), 400
    try:
        path = store.absolute(rel)
    except ValueError:
        return jsonify({"ok": False, "error": "非法路径"}), 400
    if not path.exists() or not path.is_file():
        return jsonify({"ok": False, "error": "文件不存在"}), 404
    return send_file(path, as_attachment=True, download_name=path.name)


@app.post("/api/connect_default")
def api_connect_default():
    """一键连接：优先 D:\\我的坚果云\\工作归档，找不到再试其它常见位置。"""
    data = request.get_json(force=True, silent=True) or {}
    prefer_d = bool(data.get("prefer_d", True))
    force = bool(data.get("force", True))  # 默认重新探测，便于从 C 切到 D

    roots = discover_archive_roots()
    if prefer_d:
        d_roots = [p for p in roots if str(p).upper().startswith("D:")]
        pick = (d_roots or roots)
    else:
        pick = roots

    if not pick:
        return jsonify({
            "ok": False,
            "error": "未找到「工作归档」。请在 D:\\我的坚果云 下建好该文件夹，或点「浏览…」手动选择。",
            "candidates": [],
        }), 400

    chosen = pick[0]
    # 若当前已指向有效路径且未要求强制切换，可保留；force 时改用探测结果（优先 D）
    cfg = load_config()
    current = (cfg.get("archive_root") or "").strip()
    if force or not current or not Path(current).exists():
        cfg["archive_root"] = str(chosen)
        save_config(cfg)
        try:
            ArchiveStore(chosen).ensure_layout()
        except Exception:
            pass
        root = str(chosen)
    else:
        root = current

    invalidate_scan_cache()
    return jsonify({
        "ok": True,
        "archive_root": root,
        "exists": True,
        "candidates": [str(p) for p in roots],
    })


@app.post("/api/config")
def api_set_config():
    data = request.get_json(force=True, silent=True) or {}
    root = str(data.get("archive_root") or "").strip().strip('"')
    if not root:
        return jsonify({"ok": False, "error": "路径不能为空"}), 400
    path = Path(root)
    if not path.exists():
        return jsonify({"ok": False, "error": "目录不存在"}), 400
    cfg = load_config()
    cfg["archive_root"] = str(path.resolve())
    save_config(cfg)
    ArchiveStore(path).ensure_layout()
    return jsonify({"ok": True, "archive_root": cfg["archive_root"]})


@app.post("/api/pick_folder")
def api_pick_folder():
    paths = pick_folder_powershell("选择坚果云「工作归档」文件夹")
    if not paths:
        return jsonify({"ok": False, "error": "已取消选择或未弹出对话框"}), 400
    path = Path(paths[0])
    if not path.exists():
        return jsonify({"ok": False, "error": "目录不存在"}), 400
    cfg = load_config()
    cfg["archive_root"] = str(path.resolve())
    save_config(cfg)
    ArchiveStore(path).ensure_layout()
    invalidate_scan_cache()
    return jsonify({"ok": True, "archive_root": cfg["archive_root"]})


@app.post("/api/pick_import_folder")
def api_pick_import_folder():
    paths = pick_folder_powershell("选择要导入的本机文件夹（将按路径直接拷贝，适合大量文件）")
    return jsonify({"ok": True, "paths": paths, "cancelled": len(paths) == 0})


@app.post("/api/upload")
def api_upload():
    """浏览器原生选文件后分批上传（单次建议 ≤80）。"""
    store, err = store_or_error()
    if err:
        return err
    project = (request.form.get("project") or "未分类").strip() or "未分类"
    year = (request.form.get("year") or "").strip() or None
    under = str(request.form.get("under") or "").strip()
    files = request.files.getlist("files")
    if not files:
        return jsonify({"ok": False, "error": "没有收到文件"}), 400
    if len(files) > 120:
        return jsonify({
            "ok": False,
            "error": f"一次上传 {len(files)} 个太多，容易失败。请改用「大文件夹」：浏览/粘贴本机路径后导入。",
        }), 400
    imported = []
    errors = []
    for f in files:
        raw_name = (f.filename or "").replace("\\", "/").lstrip("/")
        if not raw_name or raw_name.endswith("/"):
            continue
        parts = [p for p in raw_name.split("/") if p]
        if any(p.startswith(".") or p in {".archive", "__MACOSX"} for p in parts):
            continue
        # 浏览器选文件夹时：相对路径以文件夹名开头；未指定项目则用文件夹名当项目，避免打散进未分类
        use_project = project
        use_rel = raw_name
        use_under = under
        if not under and project in ("未分类", "全部", "") and len(parts) >= 2:
            use_project = parts[0]
            use_rel = "/".join(parts[1:]) if len(parts) > 1 else parts[0]
        try:
            data = f.read()
            imported.append(store.import_bytes(use_rel, data, use_project, year, under=use_under))
        except Exception as exc:
            errors.append(f"{raw_name}: {exc}")
    if not imported:
        return jsonify({"ok": False, "error": "没有可保存的文件", "failed": errors}), 400
    invalidate_scan_cache()
    suggestions = []
    try:
        suggestions = store.suggest_declination_tags(imported)
    except Exception:
        suggestions = []
    return jsonify({
        "ok": True,
        "paths": imported,
        "count": len(imported),
        "failed": errors,
        "declination_suggestions": suggestions,
    })


@app.post("/api/open_root")
def api_open_root():
    store, err = store_or_error()
    if err:
        return err
    subprocess.run(["explorer", str(store.root)], check=False)
    return jsonify({"ok": True})


@app.get("/api/entries")
def api_entries():
    store, err = store_or_error()
    if err:
        return err
    q = (request.args.get("q") or "").strip().lower()
    tag = (request.args.get("tag") or "").strip().lower()
    project = (request.args.get("project") or "").strip()
    fav = request.args.get("favorite") == "1"
    sort = (request.args.get("sort") or "mtime").strip()
    force = request.args.get("force") == "1"
    if force:
        # 只失效缓存并重扫；标签补写留在导入/移夹/打标签等写路径
        invalidate_scan_cache()
    all_entries = scan_entries(store, force=force)
    entries = all_entries
    if project:
        entries = [e for e in entries if e.project == project]
    if fav:
        entries = [e for e in entries if e.favorite]
    if tag:
        entries = [e for e in entries if any(tag == t.lower() or tag in t.lower() for t in e.tags)]
    if q:
        def match(e):
            blob = " ".join([e.name, e.path, e.project, e.note, " ".join(e.tags)]).lower()
            return all(part in blob for part in q.split())
        entries = [e for e in entries if match(e)]
    if sort == "name":
        entries.sort(key=lambda e: e.name.lower())
    elif sort == "project":
        entries.sort(key=lambda e: (e.project.lower(), -e.mtime))
    else:
        entries.sort(key=lambda e: e.mtime, reverse=True)
    projects = store.list_projects()
    folders = store.list_folders()
    if project:
        folders = [f for f in folders if f == project or f.startswith(project + "/")]
    own_cache, inh_cache = store._tag_caches()
    folder_tags = store.folder_tags_map(
        folders, inherited=True, own_cache=own_cache, inh_cache=inh_cache
    )
    folder_tags_own = store.folder_tags_map(
        folders, inherited=False, own_cache=own_cache, inh_cache=inh_cache
    )
    tags = sorted({t for e in all_entries for t in e.tags} | {t for ts in folder_tags.values() for t in ts})
    return jsonify({
        "ok": True,
        "count": len(entries),
        "total": len(all_entries),
        "fav_count": sum(1 for e in all_entries if e.favorite),
        "entries": [e.to_dict() for e in entries],
        "projects": projects,
        "folders": folders,
        "folder_tags": folder_tags,
        "folder_tags_own": folder_tags_own,
        "tags": tags,
    })


@app.post("/api/projects")
def api_projects_create():
    """新建空项目（左侧书脊），不自动归档文件。"""
    store, err = store_or_error()
    if err:
        return err
    data = request.get_json(force=True, silent=True) or {}
    name = str(data.get("name") or "").strip()
    if not name:
        return jsonify({"ok": False, "error": "请填写项目名"}), 400
    try:
        created = store.add_project(name)
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    return jsonify({"ok": True, "name": created, "projects": store.list_projects()})


@app.post("/api/projects/rename")
def api_projects_rename():
    """修改左侧书脊项目名。"""
    store, err = store_or_error()
    if err:
        return err
    data = request.get_json(force=True, silent=True) or {}
    old = str(data.get("old") or data.get("prefix") or "").strip()
    name = str(data.get("name") or data.get("new_name") or "").strip()
    if not old or not name:
        return jsonify({"ok": False, "error": "需要原名称与新名称"}), 400
    try:
        result = store.rename_project(old, name)
    except FileNotFoundError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 404
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    invalidate_scan_cache()
    return jsonify({"ok": True, **result})


@app.post("/api/folders")
def api_folders_create():
    """在当前项目下新建空文件夹（树状结构）。"""
    store, err = store_or_error()
    if err:
        return err
    data = request.get_json(force=True, silent=True) or {}
    project = str(data.get("project") or "").strip()
    name = str(data.get("name") or "").strip()
    year = str(data.get("year") or "").strip() or None
    under = str(data.get("under") or data.get("parent") or "").strip()
    if not project:
        return jsonify({"ok": False, "error": "请先点左侧项目书脊，再新建文件夹"}), 400
    if not name:
        return jsonify({"ok": False, "error": "请填写文件夹名"}), 400
    try:
        path = store.create_folder(project, name, year=year, under=under)
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    invalidate_scan_cache()
    return jsonify({"ok": True, "path": path, "folders": store.list_folders()})


@app.post("/api/meta")
def api_meta():
    store, err = store_or_error()
    if err:
        return err
    data = request.get_json(force=True, silent=True) or {}
    rel = str(data.get("path") or "").replace("\\", "/").lstrip("/")
    if not rel:
        return jsonify({"ok": False, "error": "缺少 path"}), 400
    try:
        path = store.absolute(rel)
    except ValueError:
        return jsonify({"ok": False, "error": "非法路径"}), 400
    if not path.exists():
        return jsonify({"ok": False, "error": "文件不存在"}), 404
    meta = store.load_meta(rel)
    if "tags" in data:
        meta.tags = [str(t).strip() for t in (data.get("tags") or []) if str(t).strip()]
    if "note" in data:
        meta.note = str(data.get("note") or "")
    if "favorite" in data:
        meta.favorite = bool(data.get("favorite"))
    store.save_meta(meta)
    invalidate_scan_cache()
    return jsonify({"ok": True, "meta": {
        "path": meta.path, "tags": meta.tags, "note": meta.note, "favorite": meta.favorite
    }})


@app.post("/api/scan/declination")
def api_scan_declination():
    """扫描「导入模版文件」下文件前5行是否含偏角/磁偏角，仅推荐、不写入。"""
    store, err = store_or_error()
    if err:
        return err
    data = request.get_json(force=True, silent=True) or {}
    paths = data.get("paths") or []
    if isinstance(paths, str):
        paths = [paths]
    try:
        suggestions = store.suggest_declination_tags([str(p) for p in paths])
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    return jsonify({"ok": True, "suggestions": suggestions, "count": len(suggestions)})


@app.post("/api/meta/batch_add_tag")
def api_meta_batch_add_tag():
    """用户确认后，给多文件追加同一标签。"""
    store, err = store_or_error()
    if err:
        return err
    data = request.get_json(force=True, silent=True) or {}
    paths = data.get("paths") or []
    tag = str(data.get("tag") or "").strip()
    if not tag:
        return jsonify({"ok": False, "error": "缺少标签"}), 400
    if isinstance(paths, str):
        paths = [paths]
    try:
        result = store.add_tag_to_paths([str(p) for p in paths], tag)
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    invalidate_scan_cache()
    return jsonify({"ok": True, **result})


@app.post("/api/open")
def api_open():
    store, err = store_or_error()
    if err:
        return err
    data = request.get_json(force=True, silent=True) or {}
    rel = str(data.get("path") or "").replace("\\", "/").lstrip("/")
    try:
        path = store.absolute(rel)
    except ValueError:
        return jsonify({"ok": False, "error": "非法路径"}), 400
    if not path.exists():
        return jsonify({"ok": False, "error": "文件不存在"}), 404
    os.startfile(str(path))  # type: ignore[attr-defined]
    return jsonify({"ok": True})


@app.post("/api/reveal")
def api_reveal():
    store, err = store_or_error()
    if err:
        return err
    data = request.get_json(force=True, silent=True) or {}
    rel = str(data.get("path") or "").replace("\\", "/").lstrip("/")
    try:
        path = store.absolute(rel)
    except ValueError:
        return jsonify({"ok": False, "error": "非法路径"}), 400
    if not path.exists():
        return jsonify({"ok": False, "error": "文件不存在"}), 404
    subprocess.run(["explorer", "/select,", str(path)], check=False)
    return jsonify({"ok": True})


@app.post("/api/delete")
def api_delete():
    store, err = store_or_error()
    if err:
        return err
    data = request.get_json(force=True, silent=True) or {}
    rel = str(data.get("path") or "").replace("\\", "/").lstrip("/")
    if not rel:
        return jsonify({"ok": False, "error": "缺少 path"}), 400
    try:
        store.delete_entry(rel)
    except ValueError:
        return jsonify({"ok": False, "error": "非法路径"}), 400
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    invalidate_scan_cache()
    return jsonify({"ok": True})


@app.post("/api/folder/archive")
def api_folder_archive():
    """整夹归档到指定项目/年份，保持夹内结构。"""
    store, err = store_or_error()
    if err:
        return err
    data = request.get_json(force=True, silent=True) or {}
    prefix = str(data.get("prefix") or data.get("path") or "").replace("\\", "/").lstrip("/")
    project = str(data.get("project") or "").strip()
    year = str(data.get("year") or "").strip() or None
    if not prefix:
        return jsonify({"ok": False, "error": "缺少文件夹路径"}), 400
    if not project:
        return jsonify({"ok": False, "error": "请填写目标项目名"}), 400
    try:
        result = store.archive_folder(prefix, project, year)
    except FileNotFoundError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 404
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    invalidate_scan_cache()
    return jsonify({"ok": True, **result})


@app.post("/api/folder/delete")
def api_folder_delete():
    """删除整夹（夹下全部文件）。"""
    store, err = store_or_error()
    if err:
        return err
    data = request.get_json(force=True, silent=True) or {}
    prefix = str(data.get("prefix") or data.get("path") or "").replace("\\", "/").lstrip("/")
    if not prefix:
        return jsonify({"ok": False, "error": "缺少文件夹路径"}), 400
    try:
        result = store.delete_folder(prefix)
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    invalidate_scan_cache()
    return jsonify({"ok": True, **result})


@app.post("/api/folder/move")
def api_folder_move():
    """把源文件夹整夹移入目标文件夹内。"""
    store, err = store_or_error()
    if err:
        return err
    data = request.get_json(force=True, silent=True) or {}
    src = str(data.get("src") or data.get("prefix") or "").replace("\\", "/").lstrip("/")
    dest = str(data.get("dest") or data.get("into") or "").replace("\\", "/").lstrip("/")
    if not src or not dest:
        return jsonify({"ok": False, "error": "需要 src 与 dest 文件夹路径"}), 400
    try:
        result = store.move_folder_into(src, dest)
    except FileNotFoundError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 404
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    invalidate_scan_cache()
    return jsonify({"ok": True, **result})


@app.post("/api/folder/rename")
def api_folder_rename():
    """修改文件夹名称（位置不变）。"""
    store, err = store_or_error()
    if err:
        return err
    data = request.get_json(force=True, silent=True) or {}
    prefix = str(data.get("prefix") or data.get("src") or "").replace("\\", "/").lstrip("/")
    new_name = str(data.get("name") or data.get("new_name") or "").strip()
    if not prefix or not new_name:
        return jsonify({"ok": False, "error": "需要文件夹路径与新名称"}), 400
    try:
        result = store.rename_folder(prefix, new_name)
    except FileNotFoundError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 404
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    invalidate_scan_cache()
    return jsonify({"ok": True, **result})


@app.post("/api/folder/tags")
def api_folder_tags():
    """给文件夹打标签，并同步加到夹内全部文件。"""
    store, err = store_or_error()
    if err:
        return err
    data = request.get_json(force=True, silent=True) or {}
    prefix = str(data.get("prefix") or data.get("path") or "").replace("\\", "/").lstrip("/")
    if not prefix:
        return jsonify({"ok": False, "error": "缺少文件夹路径"}), 400
    if "tags" in data and isinstance(data.get("tags"), list):
        tags = data.get("tags") or []
    else:
        raw = str(data.get("tags_text") or data.get("tag") or "")
        tags = [t.strip() for t in raw.replace("，", ",").split(",") if t.strip()]
    sync = data.get("sync", True)
    if isinstance(sync, str):
        sync = sync.lower() not in ("0", "false", "no")
    try:
        result = store.set_folder_tags(prefix, tags, sync=bool(sync))
    except FileNotFoundError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 404
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    invalidate_scan_cache()
    return jsonify({"ok": True, **result})


@app.post("/api/folder/promote")
def api_folder_promote():
    """一键：未分类下的整夹升为独立项目。"""
    store, err = store_or_error()
    if err:
        return err
    data = request.get_json(force=True, silent=True) or {}
    prefix = str(data.get("prefix") or "").replace("\\", "/").lstrip("/")
    try:
        if prefix:
            parts = [p for p in prefix.split("/") if p]
            if len(parts) < 3:
                return jsonify({"ok": False, "error": "不是可升为项目的文件夹"}), 400
            name = parts[2]
            year = parts[1] if parts[1].isdigit() else None
            result = store.archive_folder(prefix, name, year)
            invalidate_scan_cache()
            return jsonify({"ok": True, **result})
        result = store.promote_unclassified_folders()
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    invalidate_scan_cache()
    return jsonify({"ok": True, **result})


@app.get("/api/organize/preview")
def api_organize_preview():
    store, err = store_or_error()
    if err:
        return err
    items = store.suggest_organize(only_messy=True)
    return jsonify({"ok": True, "items": items, "count": len(items)})


@app.post("/api/organize/apply")
def api_organize_apply():
    store, err = store_or_error()
    if err:
        return err
    data = request.get_json(force=True, silent=True) or {}
    items = data.get("items")
    if items is None:
        items = store.suggest_organize(only_messy=True)
    result = store.apply_organize(items or [])
    invalidate_scan_cache()
    return jsonify({"ok": True, **result})


def _new_job() -> str:
    import uuid

    job_id = uuid.uuid4().hex[:12]
    with _jobs_lock:
        _jobs[job_id] = {
            "id": job_id,
            "status": "running",  # running | done | error
            "done": 0,
            "total": 0,
            "count": 0,
            "failed": [],
            "message": "准备中…",
            "current": "",
        }
    return job_id


def _set_job(job_id: str, **kwargs) -> None:
    with _jobs_lock:
        job = _jobs.get(job_id)
        if not job:
            return
        job.update(kwargs)


@app.get("/api/import/status")
def api_import_status():
    job_id = (request.args.get("job") or "").strip()
    with _jobs_lock:
        job = dict(_jobs.get(job_id) or {})
    if not job:
        return jsonify({"ok": False, "error": "任务不存在"}), 404
    return jsonify({"ok": True, "job": job})


@app.post("/api/import")
def api_import():
    """小文件同步导入；含文件夹时改走后台任务，避免浏览器超时。"""
    store, err = store_or_error()
    if err:
        return err
    data = request.get_json(force=True, silent=True) or {}
    project = str(data.get("project") or "未分类")
    year = str(data.get("year") or "") or None
    under = str(data.get("under") or "").strip()
    srcs = data.get("srcs") or []
    if not srcs and data.get("src"):
        srcs = [data.get("src")]
    if not srcs:
        return jsonify({"ok": False, "error": "未选择路径"}), 400

    resolved = []
    for raw in srcs:
        src = Path(str(raw or "").strip().strip('"'))
        if not src.exists():
            return jsonify({
                "ok": False,
                "error": f"路径不存在：{src}。请重新点「浏览文件夹」选择。",
            }), 400
        resolved.append(src)

    has_dir = any(p.is_dir() for p in resolved)
    # 文件夹或很多文件 → 后台任务
    async_mode = bool(data.get("async")) or has_dir or len(resolved) > 5
    if async_mode:
        job_id = _new_job()

        def worker():
            imported = []
            errors = []
            try:
                total_hint = 0
                for p in resolved:
                    if p.is_dir():
                        total_hint += store.count_importable_files(p)
                    else:
                        total_hint += 1
                _set_job(job_id, total=total_hint, message="开始拷贝…")

                def on_progress(done, total, name):
                    _set_job(
                        job_id,
                        done=done,
                        total=total or total_hint,
                        current=name,
                        message=f"正在导入 {done}/{total or total_hint}",
                    )

                for src in resolved:
                    if src.is_dir():
                        imported.extend(
                            store.import_folder(
                                src, project, year, on_progress=on_progress, under=under
                            )
                        )
                    elif src.is_file():
                        imported.append(
                            store.import_file(src, project, year, under=under)
                        )
                        _set_job(
                            job_id,
                            done=len(imported),
                            total=max(total_hint, len(imported)),
                            current=src.name,
                            message=f"正在导入 {len(imported)}",
                        )
                    else:
                        errors.append(str(src))
                invalidate_scan_cache()
                if not imported:
                    _set_job(
                        job_id,
                        status="error",
                        failed=errors,
                        message="没有可导入的文件（可能是空文件夹）",
                    )
                else:
                    suggestions = []
                    try:
                        suggestions = store.suggest_declination_tags(imported)
                    except Exception:
                        suggestions = []
                    msg = f"完成，共导入 {len(imported)} 个文件"
                    if suggestions:
                        msg += f"；发现 {len(suggestions)} 个含偏角/磁偏角，待你确认是否打标签"
                    _set_job(
                        job_id,
                        status="done",
                        count=len(imported),
                        done=len(imported),
                        total=max(total_hint, len(imported)),
                        failed=errors,
                        paths=imported,
                        declination_suggestions=suggestions,
                        message=msg,
                    )
            except Exception as exc:
                _set_job(job_id, status="error", message=str(exc), failed=errors + [str(exc)])

        threading.Thread(target=worker, daemon=True).start()
        return jsonify({"ok": True, "async": True, "job": job_id})

    # 同步：仅少量单文件
    imported = []
    errors = []
    for src in resolved:
        try:
            if src.is_file():
                imported.append(store.import_file(src, project, year, under=under))
            else:
                errors.append(str(src))
        except Exception as exc:
            errors.append(f"{src}: {exc}")
    if not imported:
        detail = "；".join(errors[:3]) if errors else "未选择路径"
        return jsonify({"ok": False, "error": f"没有可导入的文件。{detail}"}), 400
    invalidate_scan_cache()
    suggestions = []
    try:
        suggestions = store.suggest_declination_tags(imported)
    except Exception:
        suggestions = []
    return jsonify({
        "ok": True,
        "async": False,
        "paths": imported,
        "count": len(imported),
        "failed": errors,
        "path": imported[0] if imported else "",
        "declination_suggestions": suggestions,
    })


def main():
    cfg = ensure_default_root(load_config())
    # 默认监听全网卡，手机同局域网可只读访问；本机仍用 127.0.0.1
    host = cfg.get("host") or "0.0.0.0"
    port = int(cfg.get("port") or 8766)
    if host == "127.0.0.1":
        # 旧配置仅本机：自动放开局域网，方便手机
        host = "0.0.0.0"
        cfg["host"] = host
        try:
            save_config(cfg)
        except Exception:
            pass
    print(f"工作归档已启动：http://127.0.0.1:{port}/")
    for ip in lan_ipv4_list():
        print(f"手机访问：http://{ip}:{port}/  （App 填此地址，只读下载）")
    print(f"配置文件：{CONFIG_PATH}")
    print(f"归档目录：{cfg.get('archive_root') or '（未设置）'}")
    if "--no-browser" not in sys.argv:
        try:
            webbrowser.open(f"http://127.0.0.1:{port}/")
        except Exception:
            pass
    from waitress import serve
    serve(app, host=host, port=port, channel_timeout=300, threads=8)


if __name__ == "__main__":
    main()
