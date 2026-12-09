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

from flask import Flask, jsonify, request, send_from_directory

from archive_core import ArchiveStore

CONFIG_PATH = ROOT / "config.json"
STATIC = ROOT / "web"

app = Flask(__name__, static_folder=str(STATIC), static_url_path="")

_scan_cache: dict = {"key": None, "at": 0.0, "entries": []}
_scan_lock = threading.Lock()
_jobs: dict[str, dict] = {}
_jobs_lock = threading.Lock()


DEFAULT_ROOT_CANDIDATES = [
    Path.home() / "Nutstore" / "工作归档",
    Path(r"C:\Users\PC\Nutstore\工作归档"),
]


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
    """若未配置或路径失效，自动挂上常见的坚果云「工作归档」。"""
    root = (cfg.get("archive_root") or "").strip()
    if root and Path(root).exists():
        return cfg
    for cand in DEFAULT_ROOT_CANDIDATES:
        if cand.exists() and cand.is_dir():
            cfg = dict(cfg)
            cfg["archive_root"] = str(cand.resolve())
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


@app.get("/api/config")
def api_get_config():
    cfg = ensure_default_root(load_config())
    root = (cfg.get("archive_root") or "").strip()
    exists = bool(root) and Path(root).exists()
    return jsonify({"ok": True, "archive_root": root, "exists": exists})


@app.post("/api/connect_default")
def api_connect_default():
    cfg = ensure_default_root(load_config())
    root = (cfg.get("archive_root") or "").strip()
    if not root or not Path(root).exists():
        return jsonify({"ok": False, "error": "未找到 C:\\Users\\PC\\Nutstore\\工作归档，请手动浏览选择"}), 400
    invalidate_scan_cache()
    return jsonify({"ok": True, "archive_root": root, "exists": True})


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
        if project in ("未分类", "全部", "") and len(parts) >= 2:
            use_project = parts[0]
            use_rel = "/".join(parts[1:]) if len(parts) > 1 else parts[0]
        try:
            data = f.read()
            imported.append(store.import_bytes(use_rel, data, use_project, year))
        except Exception as exc:
            errors.append(f"{raw_name}: {exc}")
    if not imported:
        return jsonify({"ok": False, "error": "没有可保存的文件", "failed": errors}), 400
    invalidate_scan_cache()
    return jsonify({"ok": True, "paths": imported, "count": len(imported), "failed": errors})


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
    tags = sorted({t for e in all_entries for t in e.tags})
    return jsonify({
        "ok": True,
        "count": len(entries),
        "total": len(all_entries),
        "fav_count": sum(1 for e in all_entries if e.favorite),
        "entries": [e.to_dict() for e in entries],
        "projects": projects,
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
                            store.import_folder(src, project, year, on_progress=on_progress)
                        )
                    elif src.is_file():
                        imported.append(store.import_file(src, project, year))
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
                    _set_job(
                        job_id,
                        status="done",
                        count=len(imported),
                        done=len(imported),
                        total=max(total_hint, len(imported)),
                        failed=errors,
                        message=f"完成，共导入 {len(imported)} 个文件",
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
                imported.append(store.import_file(src, project, year))
            else:
                errors.append(str(src))
        except Exception as exc:
            errors.append(f"{src}: {exc}")
    if not imported:
        detail = "；".join(errors[:3]) if errors else "未选择路径"
        return jsonify({"ok": False, "error": f"没有可导入的文件。{detail}"}), 400
    invalidate_scan_cache()
    return jsonify({
        "ok": True,
        "async": False,
        "paths": imported,
        "count": len(imported),
        "failed": errors,
        "path": imported[0] if imported else "",
    })


def main():
    cfg = ensure_default_root(load_config())
    host = cfg.get("host") or "127.0.0.1"
    port = int(cfg.get("port") or 8766)
    url = f"http://{host}:{port}/"
    print(f"工作归档已启动：{url}")
    print(f"配置文件：{CONFIG_PATH}")
    print(f"归档目录：{cfg.get('archive_root') or '（未设置）'}")
    if "--no-browser" not in sys.argv:
        try:
            webbrowser.open(url)
        except Exception:
            pass
    from waitress import serve
    # 大文件夹走后台任务后，HTTP 请求本身很快；仍放宽超时以防万一
    serve(app, host=host, port=port, channel_timeout=300, threads=8)


if __name__ == "__main__":
    main()
