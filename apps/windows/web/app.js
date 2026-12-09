const $ = (id) => document.getElementById(id);

let allEntries = [];
let projects = [];
let activeProject = ""; // "" = 全部
let activeFilter = "all"; // all | fav | pdf | week
let editingPath = "";
let pendingPaths = [];
let pendingBrowserFiles = []; // File objects from <input type=file>
let filterTimer = null;
let expandedFolders = new Set(); // 展开的文件夹分组
let folderArchiveKey = ""; // 正在归档的文件夹前缀

function setStatus(msg) {
  $("status").textContent = msg;
}

function fmtSize(n) {
  if (n < 1024) return n + " B";
  if (n < 1024 * 1024) return (n / 1024).toFixed(1) + " KB";
  return (n / 1024 / 1024).toFixed(1) + " MB";
}

function fmtRel(ts) {
  const d = new Date(ts * 1000);
  const now = Date.now();
  const diff = now - d.getTime();
  if (diff < 36e5) return "刚刚";
  if (diff < 864e5) return "今天";
  if (diff < 2 * 864e5) return "昨天";
  if (diff < 7 * 864e5) return "本周";
  return d.toLocaleDateString();
}

function extKind(ext) {
  const e = (ext || "").toLowerCase();
  if (e === ".pdf") return "pdf";
  if ([".doc", ".docx", ".rtf", ".odt", ".txt", ".md"].includes(e)) return "doc";
  if ([".xls", ".xlsx", ".csv", ".ods"].includes(e)) return "xls";
  return "other";
}

async function api(url, opts) {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json" },
    ...opts,
  });
  const data = await res.json();
  if (!data.ok) throw new Error(data.error || "请求失败");
  return data;
}

function escapeHtml(s) {
  return String(s)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}
function escapeAttr(s) {
  return escapeHtml(s).replaceAll("'", "&#39;");
}

function showPending() {
  const browserNames = pendingBrowserFiles.map((f) => f.webkitRelativePath || f.name);
  const pathNames = pendingPaths.map((p) => p.split(/[/\\]/).pop());
  const names = [...browserNames, ...pathNames];
  if (!names.length) {
    $("pendingFiles").textContent = "";
    return;
  }
  $("pendingFiles").textContent =
    `待导入 ${names.length} 项：` + names.slice(0, 6).join("、") + (names.length > 6 ? "…" : "");
}

function togglePanel(id) {
  $(id).classList.toggle("hidden");
}

let rootReady = false;

async function loadConfig() {
  const data = await api("/api/config");
  let root = data.archive_root || "";
  if (!root) {
    // 常见默认路径提示
    $("rootInput").placeholder = "例如 C:\\Users\\PC\\Nutstore\\工作归档";
  } else {
    $("rootInput").value = root;
  }
  rootReady = !!data.exists;
  if (data.archive_root) $("rootInput").value = data.archive_root;
  $("btnPath").textContent = data.exists
    ? data.archive_root
    : data.archive_root
      ? "目录无效，点击设置"
      : "未连接 · 点这里设置";
  $("rootHint").textContent = data.exists
    ? "已连接。点右上角「导入」即可归档资料。"
    : "还没连上。点「一键连接坚果云」或浏览选择「工作归档」。";
  if (!data.exists) {
    $("setupBox").classList.remove("hidden");
    $("dropZone").classList.add("hidden");
  } else {
    $("setupBox").classList.add("hidden");
  }
  // 导入按钮始终可点：未连接时点开会引导去设置
  $("btnImportToggle").disabled = false;
}

async function saveRoot() {
  const archive_root = $("rootInput").value.trim();
  await api("/api/config", { method: "POST", body: JSON.stringify({ archive_root }) });
  await loadConfig();
  await reloadIndex(true);
  $("setupBox").classList.add("hidden");
  setStatus("根目录已保存");
}

async function browseRoot() {
  setStatus("请在弹出窗口中选择文件夹…");
  const data = await api("/api/pick_folder", { method: "POST", body: "{}" });
  $("rootInput").value = data.archive_root || "";
  await loadConfig();
  await reloadIndex(true);
  $("setupBox").classList.add("hidden");
  setStatus("根目录已更新");
}

function spineLabel(name) {
  const s = String(name || "");
  // 竖排可读：短名全显，长名保留头尾关键信息
  if (s.length <= 12) return s;
  return s.slice(0, 10) + "…";
}

function renderSpines() {
  const box = $("spines");
  const items = [{ name: "全部", key: "" }, ...projects.map((p) => ({ name: p, key: p }))];
  box.innerHTML = items
    .map((p, i) => {
      const on = activeProject === p.key ? "on" : "";
      const tone = i % 6;
      const label = spineLabel(p.name);
      return `<button type="button" class="spine ${on}" data-tone="${tone}" data-project="${escapeAttr(
        p.key,
      )}" title="${escapeAttr(p.name)}">${escapeHtml(label)}</button>`;
    })
    .join("");
}

function openAddProjectDlg() {
  if (!rootReady) {
    $("setupBox").classList.remove("hidden");
    setStatus("请先连接归档目录，再新建项目");
    return;
  }
  $("projectName").value = "";
  $("projectDlg").showModal();
  setTimeout(() => $("projectName").focus(), 30);
}

async function createProject(ev) {
  if (ev.submitter && ev.submitter.id !== "btnCreateProject") return;
  ev.preventDefault();
  const name = $("projectName").value.trim();
  if (!name) {
    setStatus("请填写项目名");
    return;
  }
  $("btnCreateProject").disabled = true;
  try {
    const data = await api("/api/projects", {
      method: "POST",
      body: JSON.stringify({ name }),
    });
    $("projectDlg").close();
    projects = data.projects || [];
    activeProject = data.name || name;
    $("importProject").value = activeProject;
    renderSpines();
    renderList();
    setStatus(`已新建项目「${activeProject}」。点「导入」往里归档即可。`);
  } finally {
    $("btnCreateProject").disabled = false;
  }
}

function filteredEntries() {
  const q = $("q").value.trim().toLowerCase();
  const parts = q ? q.split(/\s+/).filter(Boolean) : [];
  const weekAgo = Date.now() / 1000 - 7 * 86400;
  let list = allEntries;
  if (activeProject) list = list.filter((e) => e.project === activeProject);
  if (activeFilter === "fav") list = list.filter((e) => e.favorite);
  if (activeFilter === "pdf") list = list.filter((e) => (e.ext || "").toLowerCase() === ".pdf");
  if (activeFilter === "week") list = list.filter((e) => e.mtime >= weekAgo);
  if (parts.length) {
    list = list.filter((e) => {
      const blob = e._blob || "";
      return parts.every((p) => blob.includes(p));
    });
  }
  return list;
}

/** 去掉 项目/年份 前缀后的路径段（夹名…/文件名） */
function relPartsOf(e) {
  const parts = String(e.path || "")
    .split("/")
    .filter(Boolean);
  let i = 0;
  if (e.project && parts[0] === e.project) i = 1;
  if (parts[i] && /^\d{4}$/.test(parts[i])) i += 1;
  return parts.slice(i);
}

function collectTreeStats(node) {
  let count = node.files.length;
  let size = node.files.reduce((s, e) => s + (e.size || 0), 0);
  for (const child of node.children.values()) {
    const st = collectTreeStats(child);
    count += st.count;
    size += st.size;
  }
  return { count, size };
}

/** 按真实目录建树：地质/2026/夹/轨迹/文件 → 夹 → 轨迹 → 文件 */
function buildEntryTree(entries) {
  const root = { name: "", key: "", children: new Map(), files: [] };
  for (const e of entries) {
    const rel = relPartsOf(e);
    const proj = e.project || "未分类";
    const year = e.year || "";
    if (!rel.length) {
      root.files.push(e);
      continue;
    }
    if (rel.length === 1) {
      // 直接落在 项目/年份/ 下的散文件：挂到「项目 · 年份」虚拟夹，避免和子树混在一起
      const bucketKey = year ? `${proj}/${year}` : proj;
      const bucketName = year ? `${proj} · ${year}` : proj;
      if (!root.children.has(bucketKey)) {
        root.children.set(bucketKey, {
          name: bucketName,
          key: bucketKey,
          children: new Map(),
          files: [],
          virtual: true,
        });
      }
      root.children.get(bucketKey).files.push(e);
      continue;
    }
    let node = root;
    const dirs = rel.slice(0, -1);
    for (let i = 0; i < dirs.length; i++) {
      const name = dirs[i];
      const fullKey = [proj, year, ...dirs.slice(0, i + 1)].filter(Boolean).join("/");
      if (!node.children.has(fullKey)) {
        node.children.set(fullKey, {
          name,
          key: fullKey,
          children: new Map(),
          files: [],
          virtual: false,
        });
      }
      node = node.children.get(fullKey);
    }
    node.files.push(e);
  }
  return root;
}

function renderFileItem(e, opts = {}) {
  const kind = extKind(e.ext);
  const chips = (e.tags || []).map((t) => `<span class="tag">${escapeHtml(t)}</span>`).join("");
  const fav = e.favorite ? '<span class="fav">★</span>' : "";
  const meta = opts.compact
    ? `${fmtSize(e.size)} · ${fmtRel(e.mtime)}`
    : `${escapeHtml(e.path)} · ${fmtSize(e.size)} · ${fmtRel(e.mtime)}`;
  return `
    <article class="item" data-path="${escapeAttr(e.path)}">
      <div class="bar ${kind}"></div>
      <div>
        <h3>${escapeHtml(e.name)}${fav}</h3>
        <div class="meta">${meta}</div>
        ${e.note ? `<div class="meta">${escapeHtml(e.note)}</div>` : ""}
        <div class="chips">${chips}</div>
      </div>
      <div class="actions">
        <button class="btn-open" data-act="open" type="button">打开</button>
        <div class="more-wrap">
          <button type="button" class="btn-more" data-act="more" aria-label="更多">⋯</button>
          <div class="more-menu" hidden>
            <button type="button" data-act="edit">标签</button>
            <button type="button" data-act="fav">${e.favorite ? "取消收藏" : "收藏"}</button>
            <button type="button" class="btn-danger" data-act="del">删除</button>
          </div>
        </div>
      </div>
    </article>`;
}

function renderFolderNode(node, depth, forceOpen) {
  const stats = collectTreeStats(node);
  const open = forceOpen || expandedFolders.has(node.key);
  const parts = String(node.key).split("/").filter(Boolean);
  // 已进正式项目的夹 = 归档完成：夹内/子夹不再出现「归档」
  const stillLoose = !node.virtual && parts[0] === "未分类";
  const underUnsorted = stillLoose && parts.length >= 3;
  const promoteBtn = underUnsorted
    ? `<button type="button" class="btn-promote" data-folder-act="promote" data-folder-key="${escapeAttr(node.key)}" data-folder-title="${escapeAttr(node.name)}">升为项目</button>`
    : "";
  const archiveBtn = stillLoose
    ? `<button type="button" data-folder-act="archive" data-folder-key="${escapeAttr(node.key)}" data-folder-title="${escapeAttr(node.name)}">归档</button>`
    : "";
  // 已归档：删除收进 ⋯，默认只留展开，书架保持安静
  const moreBtn = node.virtual
    ? ""
    : `<div class="more-wrap folder-more">
        <button type="button" class="btn-more" data-folder-act="more" aria-label="更多">⋯</button>
        <div class="more-menu" hidden>
          <button type="button" class="btn-danger" data-folder-act="delete" data-folder-key="${escapeAttr(node.key)}" data-folder-title="${escapeAttr(node.name)}" data-folder-count="${stats.count}">删除整夹</button>
        </div>
      </div>`;
  const folderActions = `${promoteBtn}${archiveBtn}${moreBtn}`;
  const childFolders = [...node.children.values()].sort((a, b) =>
    a.name.localeCompare(b.name, "zh"),
  );
  const body = [
    ...childFolders.map((c) => renderFolderNode(c, depth + 1, forceOpen)),
    ...node.files.map((f) => renderFileItem(f, { compact: true })),
  ].join("");
  const nestClass = depth > 0 ? "folder-nested" : "";
  return `
    <section class="folder ${nestClass} ${open ? "open" : ""}" data-folder="${escapeAttr(node.key)}">
      <header class="folder-head" data-act-folder="${escapeAttr(node.key)}">
        <div class="folder-mark" aria-hidden="true"></div>
        <div>
          <h3>${escapeHtml(node.name)}</h3>
          <div class="meta">${stats.count} 个文件 · ${fmtSize(stats.size)}${
            underUnsorted ? " · 仍在未分类" : ""
          }</div>
        </div>
        <div class="folder-side">
          <div class="folder-actions">${folderActions}</div>
          <div class="folder-toggle">${open ? "收起" : "展开"}</div>
        </div>
      </header>
      <div class="folder-body ${open ? "" : "hidden"}">${body}</div>
    </section>`;
}

function renderTree(root, forceOpen) {
  const folders = [...root.children.values()].sort((a, b) => a.name.localeCompare(b.name, "zh"));
  const parts = [
    ...folders.map((n) => renderFolderNode(n, 0, forceOpen)),
    ...root.files.map((f) => renderFileItem(f)),
  ];
  return parts.join("");
}

function autoExpandTree(tree) {
  const walk = (n) => {
    if (n.key) expandedFolders.add(n.key);
    for (const c of n.children.values()) walk(c);
  };
  walk(tree);
}

function renderList() {
  const entries = filteredEntries();
  const box = $("list");
  if (!allEntries.length) {
    box.innerHTML = rootReady
      ? '<div class="empty">库是空的。点右上角「导入」，大文件夹请用「浏览文件夹」。</div>'
      : '<div class="empty">还没连接归档目录。请先点上方「一键连接坚果云」。连上后才能导入。</div>';
  } else if (!entries.length) {
    box.innerHTML = '<div class="empty">没有匹配结果。试试换个关键词，或点左侧「全部」。</div>';
  } else {
    const searching = !!$("q").value.trim();
    // 「全部」按书脊分段，恢复项目语境
    if (!activeProject) {
      const byProj = new Map();
      for (const e of entries) {
        const p = e.project || "未分类";
        if (!byProj.has(p)) byProj.set(p, []);
        byProj.get(p).push(e);
      }
      const order = [
        ...projects.filter((p) => byProj.has(p)),
        ...[...byProj.keys()].filter((p) => !projects.includes(p)),
      ];
      const chunks = [];
      for (const p of order) {
        const list = byProj.get(p) || [];
        if (!list.length) continue;
        const tree = buildEntryTree(list);
        if (searching) autoExpandTree(tree);
        chunks.push(`<div class="section-head">${escapeHtml(p)}</div>${renderTree(tree, searching)}`);
      }
      box.innerHTML = chunks.join("");
    } else {
      const tree = buildEntryTree(entries);
      if (searching) autoExpandTree(tree);
      box.innerHTML = renderTree(tree, searching);
    }
  }
  const favCount = allEntries.filter((e) => e.favorite).length;
  $("statsLine").textContent = `库内 ${allEntries.length} · 收藏 ${favCount} · 当前 ${entries.length}`;
  if (activeProject) $("importProject").value = activeProject;
}

function closeAllMoreMenus() {
  document.querySelectorAll(".more-menu.open").forEach((m) => {
    m.classList.remove("open");
    m.hidden = true;
  });
}

function scheduleFilter() {
  clearTimeout(filterTimer);
  filterTimer = setTimeout(() => {
    renderList();
    setStatus("即时检索");
  }, 40);
}

async function reloadIndex(force = false) {
  setStatus(force ? "正在重建索引…" : "加载索引…");
  const params = new URLSearchParams({ force: force ? "1" : "0" });
  const data = await api("/api/entries?" + params.toString());
  allEntries = (data.entries || []).map((e) => {
    const blob = [e.name, e.path, e.project, e.note, ...(e.tags || [])].join(" ").toLowerCase();
    return { ...e, _blob: blob };
  });
  projects = data.projects || [];
  if (activeProject && !projects.includes(activeProject)) activeProject = "";
  renderSpines();
  renderList();
  setStatus(force ? "索引已刷新" : "索引已就绪（检索本地过滤）");
}

async function onListClick(ev) {
  const btn = ev.target.closest("button[data-act]");
  if (!btn) return;
  const item = btn.closest(".item");
  const path = item?.dataset.path;
  if (!path) return;
  const act = btn.dataset.act;
  if (act === "more") {
    ev.stopPropagation();
    const menu = btn.parentElement?.querySelector(".more-menu");
    const wasOpen = menu?.classList.contains("open");
    closeAllMoreMenus();
    if (menu && !wasOpen) {
      menu.hidden = false;
      menu.classList.add("open");
    }
    return;
  }
  closeAllMoreMenus();
  try {
    if (act === "open") {
      await api("/api/open", { method: "POST", body: JSON.stringify({ path }) });
    } else if (act === "fav") {
      const entry = allEntries.find((e) => e.path === path);
      const makeFav = !(entry && entry.favorite);
      await api("/api/meta", { method: "POST", body: JSON.stringify({ path, favorite: makeFav }) });
      await reloadIndex(true);
    } else if (act === "edit") {
      editingPath = path;
      $("editTitle").textContent = path;
      const entry = allEntries.find((e) => e.path === path) || {};
      $("editTags").value = (entry.tags || []).join(", ");
      $("editNote").value = entry.note || "";
      $("editFav").checked = !!entry.favorite;
      $("editDlg").showModal();
    } else if (act === "del") {
      const entry = allEntries.find((e) => e.path === path);
      const name = entry?.name || path;
      if (!confirm(`确定删除「${name}」？\n文件将从归档目录移除（坚果云也会同步删除）。`)) return;
      await api("/api/delete", { method: "POST", body: JSON.stringify({ path }) });
      setStatus(`已删除：${name}`);
      await reloadIndex(true);
    }
  } catch (err) {
    setStatus(err.message);
  }
}

let organizeItems = [];

function openFolderArchiveDlg(key, title) {
  folderArchiveKey = key;
  const parts = String(key || "").split("/").filter(Boolean);
  const guessProject = parts.length >= 3 ? parts[2] : parts[0] || title || "";
  const guessYear = parts.length >= 2 && /^\d{4}$/.test(parts[1]) ? parts[1] : String(new Date().getFullYear());
  $("folderDlgTitle").textContent = `归档文件夹 · ${title || guessProject}`;
  $("folderDlgDesc").textContent = `将「${key}」整夹挪到目标项目，夹内结构不变。`;
  $("folderProject").value = guessProject === "未分类" ? "" : guessProject;
  $("folderYear").value = guessYear;
  const dl = $("projectList");
  dl.innerHTML = projects
    .filter((p) => p && p !== "未分类")
    .map((p) => `<option value="${escapeAttr(p)}"></option>`)
    .join("");
  $("folderDlg").showModal();
  setTimeout(() => $("folderProject").focus(), 30);
}

async function submitFolderArchive(ev) {
  if (ev.submitter && ev.submitter.id !== "btnFolderArchive") return;
  ev.preventDefault();
  const project = $("folderProject").value.trim();
  const year = $("folderYear").value.trim() || String(new Date().getFullYear());
  if (!project) {
    setStatus("请填写目标项目名");
    return;
  }
  if (!folderArchiveKey) {
    setStatus("未选择文件夹");
    return;
  }
  setStatus(`正在整夹归档到 ${project}/${year}…`);
  $("btnFolderArchive").disabled = true;
  try {
    const data = await api("/api/folder/archive", {
      method: "POST",
      body: JSON.stringify({ prefix: folderArchiveKey, project, year }),
    });
    $("folderDlg").close();
    const errN = (data.errors || []).length;
    setStatus(
      errN
        ? `整夹归档完成 ${data.count || 0} 个，失败 ${errN}`
        : `整夹已归档：${data.count || 0} 个文件 → ${data.target || project}`,
    );
    folderArchiveKey = "";
    await reloadIndex(true);
  } finally {
    $("btnFolderArchive").disabled = false;
  }
}

async function deleteFolder(key, title, count) {
  if (
    !confirm(
      `确定删除整个文件夹「${title}」？\n共 ${count || "?"} 个文件将从归档目录移除（坚果云也会同步删除）。`,
    )
  ) {
    return;
  }
  setStatus(`正在删除文件夹「${title}」…`);
  const data = await api("/api/folder/delete", {
    method: "POST",
    body: JSON.stringify({ prefix: key }),
  });
  const errN = (data.errors || []).length;
  setStatus(errN ? `已删除 ${data.count || 0}，失败 ${errN}` : `已删除文件夹「${title}」（${data.count || 0} 个文件）`);
  await reloadIndex(true);
}

async function promoteFolder(key, title) {
  if (
    !confirm(
      `把「${title}」升为独立项目？\n将从「未分类」挪到左侧书脊，夹内结构保持不变。`,
    )
  ) {
    return;
  }
  setStatus(`正在把「${title}」升为项目…`);
  const data = await api("/api/folder/promote", {
    method: "POST",
    body: JSON.stringify({ prefix: key }),
  });
  const errN = (data.errors || []).length;
  setStatus(
    errN
      ? `升为项目完成 ${data.count || 0} 个，失败 ${errN}`
      : `已升为项目「${title}」→ ${data.target || title}（${data.count || 0} 个文件）`,
  );
  activeProject = title;
  await reloadIndex(true);
}

async function openOrganize() {
  if (!rootReady) {
    setStatus("请先连接归档目录");
    return;
  }
  setStatus("正在分析可整理项（含文件夹）…");
  const data = await api("/api/organize/preview");
  organizeItems = data.items || [];
  const box = $("orgList");
  if (!organizeItems.length) {
    box.innerHTML = '<div class="org-row">没有需要整理的文件或文件夹。结构已经比较规范。</div>';
  } else {
    box.innerHTML = organizeItems
      .map((it, idx) => {
        const tags = (it.add_tags || []).map((t) => `<span class="tag">${escapeHtml(t)}</span>`).join(" ");
        const kind = it.kind === "folder" ? "整夹" : "文件";
        const move = it.need_move
          ? `${escapeHtml(it.from_project || "?")}/${escapeHtml(it.from_year || "?")} <span class="org-arrow">→</span> ${escapeHtml(
              it.to_project,
            )}/${escapeHtml(it.to_year)}${it.kind === "folder" ? "/" + escapeHtml((it.target || "").split("/").pop() || "") : ""}`
          : "位置不变，仅补标签";
        return `<label class="org-row"><input type="checkbox" data-org-idx="${idx}" checked /> <b>${escapeHtml(
          it.name,
        )}</b><div class="meta">[${kind}] ${move}</div>${tags ? `<div class="chips">${tags}</div>` : ""}</label>`;
      })
      .join("");
  }
  $("orgDlg").showModal();
  setStatus(`整理预览：${organizeItems.length} 项`);
}

async function applyOrganize() {
  const checked = [...$("orgList").querySelectorAll("input[data-org-idx]:checked")].map((el) =>
    Number(el.dataset.orgIdx),
  );
  const items = checked.map((i) => organizeItems[i]).filter(Boolean);
  if (!items.length) {
    setStatus("未勾选任何项");
    return;
  }
  setStatus(`正在整理 ${items.length} 项…`);
  $("btnOrgApply").disabled = true;
  try {
    const data = await api("/api/organize/apply", {
      method: "POST",
      body: JSON.stringify({ items }),
    });
    $("orgDlg").close();
    const errN = (data.errors || []).length;
    setStatus(
      errN
        ? `整理完成：移动/标签 ${(data.moved || []).length}/${(data.tagged || []).length}，失败 ${errN}`
        : `整理完成：移动 ${(data.moved || []).length}，补标签 ${(data.tagged || []).length}`,
    );
    await reloadIndex(true);
  } finally {
    $("btnOrgApply").disabled = false;
  }
}

async function saveMeta(ev) {
  if (ev.submitter && ev.submitter.id !== "btnSaveMeta") return;
  ev.preventDefault();
  const tags = $("editTags").value
    .split(/[,，]/)
    .map((s) => s.trim())
    .filter(Boolean);
  await api("/api/meta", {
    method: "POST",
    body: JSON.stringify({
      path: editingPath,
      tags,
      note: $("editNote").value,
      favorite: $("editFav").checked,
    }),
  });
  $("editDlg").close();
  await reloadIndex(true);
}

const BROWSER_UPLOAD_LIMIT = 80;

function setProgress(ratio) {
  const wrap = $("progressWrap");
  const bar = $("progressBar");
  if (ratio == null) {
    wrap.classList.add("hidden");
    bar.style.width = "0%";
    return;
  }
  wrap.classList.remove("hidden");
  bar.style.width = Math.max(0, Math.min(100, Math.round(ratio * 100))) + "%";
}

async function uploadBrowserFilesChunked(files, project, year) {
  const chunkSize = 25;
  let total = 0;
  let failed = 0;
  for (let i = 0; i < files.length; i += chunkSize) {
    const slice = files.slice(i, i + chunkSize);
    const fd = new FormData();
    fd.append("project", project);
    fd.append("year", year);
    for (const f of slice) {
      fd.append("files", f, f.webkitRelativePath || f.name);
    }
    const res = await fetch("/api/upload", { method: "POST", body: fd });
    let data;
    try {
      data = await res.json();
    } catch (_) {
      throw new Error("上传中断（Failed to fetch）。大文件夹请改用「本机路径」导入。");
    }
    if (!data.ok) throw new Error(data.error || "上传失败");
    total += data.count || (data.paths || []).length;
    failed += (data.failed || []).length;
    setProgress((i + slice.length) / files.length);
    setStatus(`上传中… ${Math.min(i + slice.length, files.length)} / ${files.length}`);
  }
  return { count: total, failed };
}

async function pollImportJob(jobId) {
  for (;;) {
    await new Promise((r) => setTimeout(r, 500));
    const data = await api("/api/import/status?job=" + encodeURIComponent(jobId));
    const job = data.job || {};
    const total = Number(job.total || 0);
    const done = Number(job.done || 0);
    if (total > 0) setProgress(done / total);
    else setProgress(null);
    setStatus(job.message || `导入中… ${done}/${total}`);
    if (job.status === "done") {
      return { count: job.count || done, failed: (job.failed || []).length };
    }
    if (job.status === "error") {
      throw new Error(job.message || "导入失败");
    }
  }
}

async function doImport() {
  if (!rootReady) {
    $("setupBox").classList.remove("hidden");
    setStatus("请先连接归档根目录，再导入");
    return;
  }
  const typed = $("importPath").value.trim();
  const srcs = [...new Set([...pendingPaths, ...(typed ? [typed] : [])])];
  const hasBrowser = pendingBrowserFiles.length > 0;
  if (!srcs.length && !hasBrowser) {
    setStatus("请选择少量文件，或浏览/粘贴大文件夹路径");
    return;
  }
  if (hasBrowser && pendingBrowserFiles.length > BROWSER_UPLOAD_LIMIT) {
    setStatus(
      `选了 ${pendingBrowserFiles.length} 个文件，浏览器上传会失败。请改用右侧「浏览文件夹 / 粘贴路径」。`,
    );
    return;
  }
  const project = $("importProject").value.trim() || activeProject || "未分类";
  const year = $("importYear").value.trim() || String(new Date().getFullYear());
  $("btnImport").disabled = true;
  setProgress(0);
  setStatus("正在导入…");
  try {
    let n = 0;
    let failed = 0;
    if (hasBrowser) {
      const data = await uploadBrowserFilesChunked(pendingBrowserFiles, project, year);
      n += data.count || 0;
      failed += data.failed || 0;
      pendingBrowserFiles = [];
      $("fileInput").value = "";
      $("folderInput").value = "";
    }
    if (srcs.length) {
      setStatus("已提交后台拷贝，请稍候…");
      const data = await api("/api/import", {
        method: "POST",
        body: JSON.stringify({ srcs, project, year, async: true }),
      });
      if (data.async && data.job) {
        const result = await pollImportJob(data.job);
        n += result.count || 0;
        failed += result.failed || 0;
      } else {
        n += data.count || (data.paths || []).length;
        failed += (data.failed || []).length;
      }
      pendingPaths = [];
      $("importPath").value = "";
    }
    showPending();
    setProgress(1);
    setStatus(failed ? `完成：导入 ${n}，失败 ${failed}` : `完成：已导入 ${n} 个文件`);
    await reloadIndex(true);
  } catch (err) {
    const msg = String(err.message || err);
    if (/Failed to fetch|NetworkError|fetch/i.test(msg)) {
      setStatus("和服务失联了。请确认黑窗口还在运行，然后重试「开始归档」。");
    } else {
      setStatus(msg);
    }
  } finally {
    $("btnImport").disabled = false;
    setTimeout(() => setProgress(null), 1200);
  }
}

function takeInputFiles(input, asFolder) {
  const list = [...(input.files || [])];
  if (!list.length) {
    setStatus(asFolder ? "未选择文件夹" : "未选择文件");
    return;
  }
  if (list.length > BROWSER_UPLOAD_LIMIT) {
    pendingBrowserFiles = [];
    input.value = "";
    showPending();
    setStatus(
      `这个文件夹有 ${list.length} 个文件，请改用「浏览文件夹…」或粘贴路径（本机拷贝，不卡）。`,
    );
    $("importPath").focus();
    return;
  }
  pendingBrowserFiles = list;
  pendingPaths = [];
  $("importMore").classList.remove("hidden");
  showPending();
  setStatus(asFolder ? `已选择 ${list.length} 个文件（小文件夹）` : `已选择 ${list.length} 个文件`);
}

async function browseImportFolder() {
  if (!rootReady) {
    setStatus("请先连接归档根目录");
    return;
  }
  setStatus("请选择要导入的本机文件夹…");
  const data = await api("/api/pick_import_folder", { method: "POST", body: "{}" });
  const paths = data.paths || [];
  if (!paths.length) {
    setStatus("未选择文件夹");
    return;
  }
  pendingBrowserFiles = [];
  pendingPaths = paths;
  $("importPath").value = paths[0];
  $("importMore").classList.remove("hidden");
  showPending();
  setStatus(`已选定文件夹：${paths[0]}`);
}

function clearPending() {
  pendingBrowserFiles = [];
  pendingPaths = [];
  $("importPath").value = "";
  $("fileInput").value = "";
  $("folderInput").value = "";
  showPending();
  setStatus("已清空待导入");
}

function openImportPanel() {
  if (!rootReady) {
    $("setupBox").classList.remove("hidden");
    $("dropZone").classList.add("hidden");
    setStatus("请先点「一键连接坚果云」或浏览选择归档目录，连上后再导入");
    return;
  }
  $("setupBox").classList.add("hidden");
  $("dropZone").classList.toggle("hidden");
  if (!$("dropZone").classList.contains("hidden")) {
    if (activeProject) $("importProject").value = activeProject;
    setStatus("① 选来源 ② 确认项目 ③ 开始归档");
  }
}

async function connectDefault() {
  setStatus("正在连接坚果云「工作归档」…");
  const data = await api("/api/connect_default", { method: "POST", body: "{}" });
  await loadConfig();
  if (rootReady) {
    $("setupBox").classList.add("hidden");
    await reloadIndex(true);
    setStatus("已连接，可以点「导入」了");
  } else {
    setStatus(data.error || "连接失败");
  }
}

function bindDropZone() {
  const zone = $("dropZone");
  const prevent = (e) => {
    e.preventDefault();
    e.stopPropagation();
  };
  ["dragenter", "dragover", "dragleave", "drop"].forEach((evt) => zone.addEventListener(evt, prevent));
  zone.addEventListener("dragover", () => zone.classList.add("dragover"));
  zone.addEventListener("dragleave", () => zone.classList.remove("dragover"));
  zone.addEventListener("drop", (e) => {
    zone.classList.remove("dragover");
    const items = [...(e.dataTransfer?.files || [])];
    if (!items.length) return;
    if (items.length > BROWSER_UPLOAD_LIMIT) {
      setStatus(`拖入 ${items.length} 个太多。请用「浏览文件夹…」走本机路径。`);
      return;
    }
    pendingBrowserFiles = items;
    showPending();
    setStatus(`已拖入 ${items.length} 个文件`);
  });
}

$("btnSaveRoot").addEventListener("click", () => saveRoot().catch((e) => setStatus(e.message)));
$("btnBrowseRoot").addEventListener("click", () => browseRoot().catch((e) => setStatus(e.message)));
$("btnConnectDefault").addEventListener("click", () => connectDefault().catch((e) => setStatus(e.message)));
$("btnPath").addEventListener("click", () => {
  $("dropZone").classList.add("hidden");
  $("setupBox").classList.remove("hidden");
});
$("btnSettings").addEventListener("click", () => {
  $("dropZone").classList.add("hidden");
  $("setupBox").classList.toggle("hidden");
});
$("btnImportToggle").addEventListener("click", () => openImportPanel());
$("btnOrganize").addEventListener("click", () => openOrganize().catch((e) => setStatus(e.message)));
$("btnOrgCancel").addEventListener("click", () => $("orgDlg").close());
$("btnOrgApply").addEventListener("click", () => applyOrganize().catch((e) => setStatus(e.message)));
$("btnOpenRoot").addEventListener("click", () =>
  api("/api/open_root", { method: "POST", body: "{}" }).catch((e) => setStatus(e.message)),
);
$("btnRefresh").addEventListener("click", () => reloadIndex(true).catch((e) => setStatus(e.message)));
$("q").addEventListener("input", scheduleFilter);
$("btnSearch").addEventListener("click", () => {
  renderList();
  setStatus($("q").value.trim() ? "检索完成" : "显示全部");
});
$("q").addEventListener("keydown", (ev) => {
  if (ev.key === "Enter") {
    ev.preventDefault();
    renderList();
  }
});
document.addEventListener("click", (ev) => {
  if (!ev.target.closest(".more-wrap")) closeAllMoreMenus();
});
$("filters").addEventListener("click", (ev) => {
  const btn = ev.target.closest("[data-filter]");
  if (!btn) return;
  activeFilter = btn.dataset.filter;
  [...$("filters").querySelectorAll(".chip")].forEach((c) => c.classList.toggle("on", c === btn));
  renderList();
});
$("spines").addEventListener("click", (ev) => {
  const btn = ev.target.closest(".spine");
  if (!btn) return;
  activeProject = btn.dataset.project || "";
  renderSpines();
  renderList();
  if (activeProject) $("importProject").value = activeProject;
});
$("btnAddProject").addEventListener("click", () => openAddProjectDlg());
$("projectForm").addEventListener("submit", (e) => createProject(e).catch((err) => setStatus(err.message)));
$("list").addEventListener("click", (ev) => {
  const folderBtn = ev.target.closest("[data-folder-act]");
  if (folderBtn) {
    ev.preventDefault();
    ev.stopPropagation();
    const key = folderBtn.dataset.folderKey || "";
    const title = folderBtn.dataset.folderTitle || key;
    const act = folderBtn.dataset.folderAct;
    if (act === "more") {
      const menu = folderBtn.parentElement?.querySelector(".more-menu");
      const wasOpen = menu?.classList.contains("open");
      closeAllMoreMenus();
      if (menu && !wasOpen) {
        menu.hidden = false;
        menu.classList.add("open");
      }
      return;
    }
    closeAllMoreMenus();
    if (act === "promote") {
      promoteFolder(key, title).catch((e) => setStatus(e.message));
    } else if (act === "archive") {
      openFolderArchiveDlg(key, title);
    } else if (act === "delete") {
      deleteFolder(key, title, Number(folderBtn.dataset.folderCount || 0)).catch((e) => setStatus(e.message));
    }
    return;
  }
  const fold = ev.target.closest("[data-act-folder]");
  if (fold) {
    closeAllMoreMenus();
    const key = fold.dataset.actFolder;
    if (expandedFolders.has(key)) expandedFolders.delete(key);
    else expandedFolders.add(key);
    renderList();
    return;
  }
  onListClick(ev);
});
$("btnToggleImportMore").addEventListener("click", () => {
  $("importMore").classList.toggle("hidden");
});
$("editForm").addEventListener("submit", (e) => saveMeta(e).catch((err) => setStatus(err.message)));
$("folderForm").addEventListener("submit", (e) => submitFolderArchive(e).catch((err) => setStatus(err.message)));
$("btnImport").addEventListener("click", () => doImport().catch(() => {}));
$("btnClearPending").addEventListener("click", clearPending);
$("btnBrowseImportFolder").addEventListener("click", () =>
  browseImportFolder().catch((e) => setStatus(e.message)),
);
$("btnPickFiles").addEventListener("click", () => {
  $("fileInput").value = "";
  $("fileInput").click();
});
$("btnPickFolder").addEventListener("click", () => {
  $("folderInput").value = "";
  $("folderInput").click();
});
$("fileInput").addEventListener("change", () => takeInputFiles($("fileInput"), false));
$("folderInput").addEventListener("change", () => takeInputFiles($("folderInput"), true));
$("importYear").value = String(new Date().getFullYear());
bindDropZone();

loadConfig()
  .then(() => (rootReady ? reloadIndex(true) : Promise.resolve()))
  .catch((e) => setStatus(e.message));
