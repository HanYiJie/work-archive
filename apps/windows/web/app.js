const $ = (id) => document.getElementById(id);

let allEntries = [];
let allFolders = []; // 磁盘上的文件夹路径（含空夹）
let allFolderTags = {}; // 展示用：含母夹继承
let allFolderTagsOwn = {}; // 编辑用：仅本夹自己的标签
let projects = [];
let folderTagKey = "";
let activeProject = ""; // "" = 全部
let activeFilter = "all"; // all | fav | pdf | week
let editingPath = "";
let pendingPaths = [];
let pendingBrowserFiles = []; // File objects from <input type=file>
let filterTimer = null;
let expandedFolders = new Set(); // 展开的文件夹分组
let folderArchiveKey = ""; // 正在归档的文件夹前缀
let mkdirParentKey = ""; // 在某夹下新建子夹时的上级
let importUnder = ""; // 导入目标夹（完整相对路径，如 地质/2026/某夹）

function setStatus(msg) {
  $("status").textContent = msg;
}

/** 芯片标签编辑器：回车/逗号添加，点 × 删除，避免手写分隔符出错 */
const tagEditors = {};

function parseTagTokens(raw) {
  return String(raw || "")
    .split(/[,，;；\n\t]+/)
    .map((s) => s.trim())
    .filter(Boolean);
}

function createTagEditor({ chipsId, draftId, hiddenId }) {
  const chipsEl = $(chipsId);
  const draftEl = $(draftId);
  const hiddenEl = $(hiddenId);
  const box = chipsEl?.closest(".tag-editor");
  let tags = [];

  function syncHidden() {
    if (hiddenEl) hiddenEl.value = tags.join("\u0001"); // 内部用不可见分隔，提交时走 getTags()
  }

  function render() {
    if (!chipsEl) return;
    chipsEl.innerHTML = tags
      .map(
        (t, i) =>
          `<span class="tag">${escapeHtml(t)}<button type="button" data-tag-i="${i}" aria-label="删除">×</button></span>`,
      )
      .join("");
    syncHidden();
  }

  function addMany(list) {
    for (const t of list) {
      if (!t || tags.includes(t)) continue;
      tags.push(t);
    }
    render();
  }

  function setTags(list) {
    tags = [];
    addMany(list || []);
  }

  function getTags() {
    return [...tags];
  }

  function commitDraft() {
    const parts = parseTagTokens(draftEl.value);
    draftEl.value = "";
    if (parts.length) addMany(parts);
  }

  chipsEl?.addEventListener("click", (ev) => {
    const btn = ev.target.closest("[data-tag-i]");
    if (!btn) return;
    const i = Number(btn.dataset.tagI);
    if (Number.isInteger(i)) {
      tags.splice(i, 1);
      render();
    }
  });

  draftEl?.addEventListener("keydown", (ev) => {
    if (ev.isComposing || ev.keyCode === 229) return;
    if (ev.key === "Enter" || ev.key === "," || ev.key === "，" || ev.key === ";" || ev.key === "；") {
      ev.preventDefault();
      commitDraft();
    }
    // 退格/删除键只编辑正在输入的文字，不删已有标签；删标签请点芯片上的 ×
  });

  draftEl?.addEventListener("blur", () => commitDraft());

  box?.addEventListener("click", (ev) => {
    if (ev.target === box || ev.target === chipsEl) draftEl?.focus();
  });

  return { setTags, getTags, render };
}

function ensureTagEditors() {
  if (!tagEditors.file) {
    tagEditors.file = createTagEditor({
      chipsId: "editTagChips",
      draftId: "editTagDraft",
      hiddenId: "editTags",
    });
  }
  if (!tagEditors.folder) {
    tagEditors.folder = createTagEditor({
      chipsId: "folderTagChips",
      draftId: "folderTagDraft",
      hiddenId: "folderTagInput",
    });
  }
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
    $("rootInput").placeholder = "例如 D:\\我的坚果云\\工作归档";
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
  const phones = data.phone_urls || [];
  const phone = phones[0] || "";
  $("rootHint").textContent = data.exists
    ? (phone
        ? `已连接。手机 App 填：${phone}（同 WiFi，只读下载，不必装坚果云）`
        : "已连接。点右上角「导入」即可归档资料。")
    : "还没连上。点「一键连接坚果云」或浏览选择「工作归档」。";
  if (phone) $("rootHint").title = phones.join("\n");
  const phoneBox = $("phoneUrls");
  if (phoneBox) {
    phoneBox.textContent = phones.length
      ? phones.join("  ·  ")
      : "未检测到局域网 IP。确认电脑已联网，服务监听 0.0.0.0。";
  }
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
  await reloadIndex(false);
  $("setupBox").classList.add("hidden");
  setStatus("根目录已保存");
}

async function browseRoot() {
  setStatus("请在弹出窗口中选择文件夹…");
  const data = await api("/api/pick_folder", { method: "POST", body: "{}" });
  $("rootInput").value = data.archive_root || "";
  await loadConfig();
  await reloadIndex(false);
  $("setupBox").classList.add("hidden");
  setStatus("根目录已更新");
}

function spineLabel(name) {
  const s = String(name || "");
  // 竖排可读：短名全显，长名保留头尾关键信息
  if (s.length <= 12) return s;
  return s.slice(0, 10) + "…";
}

function visibleProjects() {
  // 空「未分类」不占书脊
  return (projects || []).filter((p) => {
    if (p !== "未分类") return true;
    const hasFile = (allEntries || []).some((e) => (e.project || "") === "未分类");
    const hasFolder = (allFolders || []).some(
      (f) => f === "未分类" || String(f).startsWith("未分类/"),
    );
    return hasFile || hasFolder;
  });
}

function renderSpines() {
  const box = $("spines");
  const shown = visibleProjects();
  if (activeProject === "未分类" && !shown.includes("未分类")) {
    activeProject = "";
  }
  const items = [{ name: "全部", key: "" }, ...shown.map((p) => ({ name: p, key: p }))];
  box.innerHTML = items
    .map((p, i) => {
      const on = activeProject === p.key ? "on" : "";
      const tone = i % 6;
      const label = spineLabel(p.name);
      const tip = p.key ? `${p.name}（右键或双击改名）` : p.name;
      return `<button type="button" class="spine ${on}" data-tone="${tone}" data-project="${escapeAttr(
        p.key,
      )}" title="${escapeAttr(tip)}">${escapeHtml(label)}</button>`;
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

function ensureTreeDir(root, proj, year, dirParts) {
  let node = root;
  for (let i = 0; i < dirParts.length; i++) {
    const name = dirParts[i];
    const fullKey = [proj, year, ...dirParts.slice(0, i + 1)].filter(Boolean).join("/");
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
  return node;
}

/** 按真实目录建树：地质/2026/夹/轨迹/文件 → 夹 → 轨迹 → 文件；空夹也会出现 */
function buildEntryTree(entries, folderPaths = []) {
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
      // 直接落在 项目/年份/ 下的散文件：只按年份成夹
      const bucketKey = year ? `${proj}/${year}` : proj;
      const bucketName = year || proj || "未分类";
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
    const dirs = rel.slice(0, -1);
    const node = ensureTreeDir(root, proj, year, dirs);
    node.files.push(e);
  }
  // 合并空文件夹（无文件时仍显示树节点）；年份夹也建出来
  for (const fp of folderPaths || []) {
    const parts = String(fp).split("/").filter(Boolean);
    if (parts.length < 2) continue;
    const proj = parts[0];
    if (activeProject && proj !== activeProject) continue;
    if (parts[1] && /^\d{4}$/.test(parts[1])) {
      const yearKey = `${proj}/${parts[1]}`;
      if (!root.children.has(yearKey)) {
        root.children.set(yearKey, {
          name: parts[1],
          key: yearKey,
          children: new Map(),
          files: [],
          virtual: true,
        });
      }
      if (parts.length > 2) ensureTreeDir(root, proj, parts[1], parts.slice(2));
    } else {
      ensureTreeDir(root, proj, "", parts.slice(1));
    }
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
  // 年份虚夹 / 真实夹都可以在下面建子夹
  const canMkdir =
    !!parts[0] &&
    parts[0] !== "全部" &&
    (node.virtual
      ? parts.length >= 2 && /^\d{4}$/.test(parts[1])
      : true);
  // 对外只留两条主操作：从电脑「导入」、库内「移到」；其余进 ⋯
  const importHereBtn = canMkdir
    ? `<button type="button" class="btn-folder-primary" data-folder-act="import-here" data-folder-key="${escapeAttr(node.key)}" data-folder-title="${escapeAttr(node.name)}">导入</button>`
    : "";
  const moveBtn = node.virtual
    ? ""
    : `<button type="button" class="btn-folder-primary" data-folder-act="move-to" data-folder-key="${escapeAttr(node.key)}" data-folder-title="${escapeAttr(node.name)}">移到</button>`;
  const mkdirItem = canMkdir
    ? `<button type="button" data-folder-act="mkdir" data-folder-key="${escapeAttr(node.key)}" data-folder-title="${escapeAttr(node.name)}">新建子夹</button>`
    : "";
  const tagItem = node.virtual
    ? ""
    : `<button type="button" data-folder-act="tags" data-folder-key="${escapeAttr(node.key)}" data-folder-title="${escapeAttr(node.name)}">标签</button>`;
  const renameItem = node.virtual
    ? ""
    : `<button type="button" data-folder-act="rename" data-folder-key="${escapeAttr(node.key)}" data-folder-title="${escapeAttr(node.name)}">改名</button>`;
  const deleteItem = node.virtual
    ? ""
    : `<button type="button" class="btn-danger" data-folder-act="delete" data-folder-key="${escapeAttr(node.key)}" data-folder-title="${escapeAttr(node.name)}" data-folder-count="${stats.count}">删除整夹</button>`;
  const moreInner = `${mkdirItem}${tagItem}${promoteBtn}${archiveBtn}${renameItem}${deleteItem}`;
  const moreBtn = moreInner
    ? `<div class="more-wrap folder-more">
        <button type="button" class="btn-more" data-folder-act="more" aria-label="更多">⋯</button>
        <div class="more-menu" hidden>${moreInner}</div>
      </div>`
    : "";
  const folderActions = `${importHereBtn}${moveBtn}${moreBtn}`;
  const childFolders = [...node.children.values()].sort((a, b) =>
    a.name.localeCompare(b.name, "zh"),
  );
  const body = [
    ...childFolders.map((c) => renderFolderNode(c, depth + 1, forceOpen)),
    ...node.files.map((f) => renderFileItem(f, { compact: true })),
  ].join("");
  const nestClass = depth > 0 ? "folder-nested" : "";
  const selected = importUnder === node.key ? " folder-selected" : "";
  const fTags = allFolderTags[node.key] || [];
  const tagChips = fTags.map((t) => `<span class="tag">${escapeHtml(t)}</span>`).join("");
  return `
    <section class="folder ${nestClass}${selected} ${open ? "open" : ""}" data-folder="${escapeAttr(node.key)}">
      <header class="folder-head" data-act-folder="${escapeAttr(node.key)}">
        <div class="folder-mark" aria-hidden="true"></div>
        <div>
          <h3>${escapeHtml(node.name)}</h3>
          <div class="meta">${stats.count} 个文件 · ${fmtSize(stats.size)}${
            underUnsorted ? " · 仍在未分类" : ""
          }</div>
          ${tagChips ? `<div class="chips">${tagChips}</div>` : ""}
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

/** 剪掉当前视图下 0 个文件的夹（检索时空壳特别吵） */
function pruneEmptyFolders(node, { keepImportPath = true } = {}) {
  for (const [k, child] of [...node.children.entries()]) {
    pruneEmptyFolders(child, { keepImportPath });
    const st = collectTreeStats(child);
    if (st.count > 0) continue;
    if (
      keepImportPath &&
      importUnder &&
      (importUnder === child.key || importUnder.startsWith(child.key + "/"))
    ) {
      continue; // 刚选定的导入目标空夹先留着
    }
    node.children.delete(k);
  }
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
  const searching = !!$("q").value.trim();
  const projectFolders = (p) =>
    (allFolders || []).filter((f) => f === p || f.startsWith(p + "/"));

  if (!rootReady) {
    box.innerHTML = '<div class="empty">还没连接归档目录。请先点上方「一键连接坚果云」。连上后才能导入。</div>';
  } else if (!allEntries.length && !allFolders.length) {
    box.innerHTML =
      '<div class="empty">库是空的。点左侧「＋」建项目，或点「导入」归档资料。</div>';
  } else if (!activeProject) {
    const byProj = new Map();
    for (const e of entries) {
      const p = e.project || "未分类";
      if (!byProj.has(p)) byProj.set(p, []);
      byProj.get(p).push(e);
    }
    // 检索时：不要只因空夹硬塞进项目段
    if (!searching) {
      for (const f of allFolders || []) {
        const p = String(f).split("/")[0];
        if (p && !byProj.has(p)) byProj.set(p, []);
      }
    }
    const order = [
      ...projects.filter((p) => byProj.has(p)),
      ...[...byProj.keys()].filter((p) => !projects.includes(p)),
    ];
    const chunks = [];
    for (const p of order) {
      const list = byProj.get(p) || [];
      const folders = searching
        ? projectFolders(p).filter((f) =>
            list.some((e) => e.path === f || e.path.startsWith(f + "/")),
          )
        : projectFolders(p);
      if (!list.length && (searching || !folders.length)) continue;
      const tree = buildEntryTree(list, folders);
      if (searching) pruneEmptyFolders(tree);
      if (searching) autoExpandTree(tree);
      const body = renderTree(tree, searching);
      if (!body) continue;
      chunks.push(`<div class="section-head">${escapeHtml(p)}</div>${body}`);
    }
    box.innerHTML =
      chunks.join("") ||
      (searching
        ? '<div class="empty">没有匹配结果。试试换个关键词，或点左侧「全部」。</div>'
        : '<div class="empty">没有内容。</div>');
  } else {
    const folders = searching
      ? projectFolders(activeProject).filter((f) =>
          entries.some((e) => e.path === f || e.path.startsWith(f + "/")),
        )
      : projectFolders(activeProject);
    if (!entries.length && (searching || !folders.length)) {
      box.innerHTML = searching
        ? '<div class="empty">没有匹配结果。</div>'
        : '<div class="empty">这个项目还是空的。点上方「新建文件夹」搭树状目录，或「导入」资料。</div>';
    } else {
      const tree = buildEntryTree(entries, folders);
      if (searching) pruneEmptyFolders(tree);
      if (searching) autoExpandTree(tree);
      const html = renderTree(tree, searching);
      box.innerHTML =
        html ||
        (searching
          ? '<div class="empty">没有匹配结果。</div>'
          : '<div class="empty">这个项目还是空的。点上方「新建文件夹」，或「导入」资料。</div>');
    }
  }
  const favCount = allEntries.filter((e) => e.favorite).length;
  $("statsLine").textContent = `库内 ${allEntries.length} · 收藏 ${favCount} · 当前 ${entries.length}`;
  if (activeProject) $("importProject").value = activeProject;
  updateNewFolderBtn();
}

function updateNewFolderBtn() {
  const btn = $("btnNewFolder");
  if (!btn) return;
  const ok = rootReady && !!activeProject && activeProject !== "全部";
  btn.disabled = !ok;
  btn.title = ok ? `在「${activeProject}」下新建文件夹` : "请先点左侧某个项目书脊";
  const hint = $("howHint");
  if (!hint) return;
  if (!rootReady) {
    hint.textContent = "先连接坚果云「工作归档」。";
  } else if (!activeProject) {
    hint.textContent = "点左侧项目；夹上「导入」进电脑资料，「移到」挪库里的夹。";
  } else if (importUnder) {
    const short = importUnder.split("/").pop() || importUnder;
    hint.textContent = `导入位置：${short}。选好来源后点「开始归档」。`;
  } else {
    hint.textContent = `「${activeProject}」· 导入=从电脑放进来；移到=挪已有夹。书脊右键可改名。`;
  }
}

function syncImportPanelTitle() {
  const titleEl = document.querySelector("#dropZone .panel-title");
  const descEl = document.querySelector("#dropZone .panel-desc");
  if (!titleEl) return;
  if (importUnder) {
    const short = importUnder.split("/").pop() || importUnder;
    titleEl.textContent = `导入到「${short}」`;
    if (descEl) descEl.textContent = `路径：${importUnder}`;
  } else if (activeProject) {
    titleEl.textContent = `导入到「${activeProject}」`;
    if (descEl) descEl.textContent = "选来源 → 确认项目/年份 → 开始归档。";
  } else {
    titleEl.textContent = "导入";
    if (descEl) descEl.textContent = "选来源 → 确认项目 → 开始归档。";
  }
}

function startImportInto(folderKey, title) {
  if (!folderKey) return;
  ensureActiveProjectFromKey(folderKey);
  const parts = String(folderKey).split("/").filter(Boolean);
  if (parts[1] && /^\d{4}$/.test(parts[1])) {
    $("importYear").value = parts[1];
  } else if (!$("importYear").value.trim()) {
    $("importYear").value = String(new Date().getFullYear());
  }
  importUnder = folderKey;
  expandedFolders.add(folderKey);
  renderSpines();
  renderList();
  updateNewFolderBtn();
  $("setupBox").classList.add("hidden");
  $("dropZone").classList.remove("hidden");
  syncImportPanelTitle();
  setStatus(`导入位置：${title || folderKey}。选文件夹或文件后点「开始归档」。`);
}

function openRenameDlg(key, title) {
  if (!key) return;
  $("renameKind").value = "folder";
  $("renameTitle").textContent = "修改文件夹名";
  $("renamePrefix").value = key;
  $("renameName").value = title || key.split("/").pop() || "";
  $("renameDesc").textContent = `当前：${title || key}。只改名字，位置不变。`;
  $("renameDlg").showModal();
  setTimeout(() => {
    const inp = $("renameName");
    inp.focus();
    inp.select();
  }, 30);
}

function openProjectRenameDlg(name) {
  if (!name || name === "全部" || name === "未分类") {
    setStatus(name === "未分类" ? "「未分类」不能改名" : "请选具体项目书脊");
    return;
  }
  $("renameKind").value = "project";
  $("renameTitle").textContent = "修改项目名（左侧书脊）";
  $("renamePrefix").value = name;
  $("renameName").value = name;
  $("renameDesc").textContent = `当前书脊「${name}」。改名后夹内路径会一起更新。`;
  $("renameDlg").showModal();
  setTimeout(() => {
    const inp = $("renameName");
    inp.focus();
    inp.select();
  }, 30);
}

function collectMoveTargets() {
  const set = new Set();
  for (const p of projects || []) {
    if (p && p !== "未分类" && p !== "全部") set.add(p);
  }
  for (const f of allFolders || []) {
    if (f) set.add(f);
  }
  // 年份夹：来自文件路径与已有夹前缀（如 地质/2026）
  for (const e of allEntries || []) {
    if (e.project && e.year && /^\d{4}$/.test(String(e.year))) {
      set.add(`${e.project}/${e.year}`);
    }
  }
  for (const f of allFolders || []) {
    const parts = String(f).split("/").filter(Boolean);
    if (parts.length >= 2 && /^\d{4}$/.test(parts[1])) {
      set.add(`${parts[0]}/${parts[1]}`);
    }
  }
  return [...set];
}

function openMoveDlg(srcKey, srcTitle) {
  if (!srcKey) return;
  const destSel = $("moveDest");
  const parentOf = srcKey.includes("/") ? srcKey.slice(0, srcKey.lastIndexOf("/")) : "";
  const srcProj = srcKey.split("/")[0] || "";
  // 任何已有夹都可作目标（含年份夹、项目根）
  const options = collectMoveTargets()
    .filter((f) => {
      if (!f || f === srcKey) return false;
      if (f.startsWith(srcKey + "/")) return false; // 不能移入自己的子夹
      if (parentOf && f === parentOf) return false; // 已在此夹下，不必再选
      return true;
    })
    .sort((a, b) => {
      if (a === srcProj) return -1;
      if (b === srcProj) return 1;
      return a.localeCompare(b, "zh");
    });
  if (!options.length) {
    setStatus("没有可选的目标文件夹。请先「新建子夹」再建目标。");
    return;
  }
  $("moveSrc").value = srcKey;
  $("moveSrcTitle").value = srcTitle || srcKey.split("/").pop() || srcKey;
  $("moveDesc").textContent = `把「${srcTitle || srcKey}」挪进下面选中的夹（可选年份夹、业务夹或项目根）。`;
  destSel.innerHTML = options
    .map((f) => {
      const label = f.replace(/\//g, " / ");
      const selected = importUnder && importUnder === f ? " selected" : "";
      return `<option value="${escapeAttr(f)}"${selected}>${escapeHtml(label)}</option>`;
    })
    .join("");
  if (!destSel.value && options.length) destSel.value = options[0];
  $("moveDlg").showModal();
  setTimeout(() => destSel.focus(), 30);
}

async function submitMove(ev) {
  if (ev.submitter && ev.submitter.id !== "btnMoveSave") return;
  ev.preventDefault();
  const src = $("moveSrc").value.trim();
  const title = $("moveSrcTitle").value.trim() || src;
  const dest = $("moveDest").value.trim();
  if (!src || !dest) {
    setStatus("请选择目标文件夹");
    return;
  }
  setStatus(`正在把「${title}」移入…`);
  $("btnMoveSave").disabled = true;
  try {
    const data = await api("/api/folder/move", {
      method: "POST",
      body: JSON.stringify({ src, dest }),
    });
    $("moveDlg").close();
    const errN = (data.errors || []).length;
    const target = data.target || `${dest}/${title}`;
    setStatus(
      errN
        ? `移入完成 ${data.count || 0} 个，失败 ${errN}`
        : `已移入：${title} → ${target}`,
    );
    importUnder = dest;
    expandedFolders.add(dest);
    expandedFolders.add(target);
    await reloadIndex(false);
  } finally {
    $("btnMoveSave").disabled = false;
  }
}

async function submitRename(ev) {
  if (ev.submitter && ev.submitter.id !== "btnRenameSave") return;
  ev.preventDefault();
  const prefix = $("renamePrefix").value.trim();
  const name = $("renameName").value.trim();
  const kind = $("renameKind").value || "folder";
  if (!prefix) {
    setStatus("未选择要改名的项");
    return;
  }
  if (!name) {
    setStatus("请填写新名称");
    return;
  }
  setStatus(`正在改名为「${name}」…`);
  $("btnRenameSave").disabled = true;
  try {
    if (kind === "project") {
      const data = await api("/api/projects/rename", {
        method: "POST",
        body: JSON.stringify({ old: prefix, name }),
      });
      $("renameDlg").close();
      projects = data.projects || projects;
      if (activeProject === prefix) activeProject = name;
      if (importUnder === prefix || importUnder.startsWith(prefix + "/")) {
        importUnder = importUnder === prefix ? name : name + importUnder.slice(prefix.length);
      }
      $("importProject").value = activeProject || "";
      setStatus(`项目已改名：${prefix} → ${name}`);
      await reloadIndex(false);
      return;
    }
    const data = await api("/api/folder/rename", {
      method: "POST",
      body: JSON.stringify({ prefix, name }),
    });
    $("renameDlg").close();
    const errN = (data.errors || []).length;
    const target = data.target || name;
    setStatus(
      errN
        ? `改名完成，部分失败 ${errN}`
        : `已改名：${name}（${data.count || 0} 项）`,
    );
    if (importUnder === prefix) importUnder = target;
    else if (importUnder.startsWith(prefix + "/")) {
      importUnder = target + importUnder.slice(prefix.length);
    }
    expandedFolders.delete(prefix);
    expandedFolders.add(target);
    await reloadIndex(false);
  } finally {
    $("btnRenameSave").disabled = false;
  }
}

function closeAllMoreMenus() {
  document.querySelectorAll(".more-menu.open, .more-menu[data-ported='1']").forEach((m) => {
    m.classList.remove("open");
    m.hidden = true;
    m.style.top = "";
    m.style.left = "";
    m.style.right = "";
    // 弹回原父节点，避免列表重绘后丢菜单
    const home = m._menuHome;
    if (home && m.parentElement !== home) {
      home.appendChild(m);
    }
    delete m.dataset.ported;
  });
}

/** 挂到 body + 贴着 ⋯ 按钮，避开 filter/overflow 把菜单位移飞掉 */
function openMoreMenu(btn) {
  const wrap = btn.closest(".more-wrap") || btn.parentElement;
  const menu = wrap?.querySelector(".more-menu");
  if (!menu) return;
  const wasOpen = menu.classList.contains("open");
  closeAllMoreMenus();
  if (wasOpen) return;

  menu._menuHome = wrap;
  document.body.appendChild(menu);
  menu.dataset.ported = "1";
  menu.hidden = false;
  menu.classList.add("open");

  // 先显示再量尺寸
  const rect = btn.getBoundingClientRect();
  const mw = Math.max(menu.getBoundingClientRect().width, 148);
  const mh = Math.max(menu.getBoundingClientRect().height, 40);
  let left = rect.right - mw;
  let top = rect.bottom + 8;
  if (left < 8) left = 8;
  if (left + mw > window.innerWidth - 8) left = window.innerWidth - mw - 8;
  if (top + mh > window.innerHeight - 8) top = Math.max(8, rect.top - mh - 8);
  menu.style.left = `${Math.round(left)}px`;
  menu.style.top = `${Math.round(top)}px`;
  menu.style.right = "auto";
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
  allFolders = data.folders || [];
  allFolderTags = data.folder_tags || {};
  allFolderTagsOwn = data.folder_tags_own || {};
  projects = data.projects || [];
  if (activeProject && !projects.includes(activeProject)) activeProject = "";
  renderSpines();
  renderList();
  setStatus(force ? "索引已刷新" : "索引已就绪（检索本地过滤）");
}

function openFolderTagsDlg(key, title) {
  if (!key) return;
  ensureTagEditors();
  folderTagKey = key;
  $("folderTagTitle").textContent = `标签 · ${title || key.split("/").pop() || key}`;
  $("folderTagDesc").textContent =
    `给「${title || key}」打标签（回车添加）。保存后会连同母夹标签同步到下级文件夹和文件。`;
  tagEditors.folder.setTags(allFolderTagsOwn[key] || allFolderTags[key] || []);
  $("folderTagDlg").showModal();
  setTimeout(() => $("folderTagDraft")?.focus(), 30);
}

async function submitFolderTags(ev) {
  if (ev.submitter && ev.submitter.id !== "btnFolderTagSave") return;
  ev.preventDefault();
  const prefix = folderTagKey;
  if (!prefix) {
    setStatus("未选择文件夹");
    return;
  }
  ensureTagEditors();
  // 提交前把草稿框里未回车的也收进去
  $("folderTagDraft")?.dispatchEvent(new Event("blur"));
  const tags = tagEditors.folder.getTags();
  setStatus(`正在保存标签并同步到下级文件夹和文件…`);
  $("btnFolderTagSave").disabled = true;
  try {
    const data = await api("/api/folder/tags", {
      method: "POST",
      body: JSON.stringify({ prefix, tags, sync: true }),
    });
    $("folderTagDlg").close();
    const errN = (data.errors || []).length;
    const eff = (data.effective_tags || data.tags || []).join("、");
    const sf = data.synced_files ?? data.synced ?? 0;
    const sd = data.synced_folders ?? 0;
    setStatus(
      errN
        ? `标签已存（含母夹：${eff || "无"}），同步文件 ${sf}、子夹 ${sd}，失败 ${errN}`
        : `已保存；生效「${eff || "无"}」，同步文件 ${sf}、子文件夹 ${sd}`,
    );
    folderTagKey = "";
    await reloadIndex(false);
  } finally {
    $("btnFolderTagSave").disabled = false;
  }
}

/** 从文件夹路径带出项目；点夹上的按钮时不必先点书脊 */
function ensureActiveProjectFromKey(key) {
  const proj = String(key || "")
    .split("/")
    .filter(Boolean)[0];
  if (!proj || proj === "全部") return !!activeProject;
  if (activeProject !== proj) {
    activeProject = proj;
    $("importProject").value = activeProject;
    renderSpines();
    updateNewFolderBtn();
  }
  return true;
}

function openMkdirDlg(parentKey = "") {
  if (!rootReady) {
    setStatus("请先连接归档目录");
    return;
  }
  if (parentKey) ensureActiveProjectFromKey(parentKey);
  if (!activeProject) {
    setStatus("请先点左侧项目书脊（如「地质」），再新建文件夹");
    return;
  }
  mkdirParentKey = parentKey || "";
  const parts = String(mkdirParentKey).split("/").filter(Boolean);
  // 有上级就跟上级；无上级则与年份平级，不塞进 2026
  const underYear = parts.length >= 2 && /^\d{4}$/.test(parts[1]) ? parts[1] : "";
  $("mkdirYear").value = underYear;
  $("mkdirYearWrap")?.classList.toggle("hidden", !underYear);
  $("mkdirName").value = "";
  $("mkdirUnder").value = mkdirParentKey;
  $("mkdirTitle").textContent = mkdirParentKey ? "新建子文件夹" : "新建文件夹";
  $("mkdirDesc").textContent = mkdirParentKey
    ? `将建在「${mkdirParentKey}」下面。`
    : `将建在「${activeProject}」下，与「2026」等年份夹平级。`;
  $("mkdirDlg").showModal();
  setTimeout(() => $("mkdirName").focus(), 30);
}

async function createMkdir(ev) {
  if (ev.submitter && ev.submitter.id !== "btnMkdirCreate") return;
  ev.preventDefault();
  const name = $("mkdirName").value.trim();
  const under = $("mkdirUnder").value.trim();
  // 无上级时不传 year，避免又建到 项目/2026/ 里
  const year = under ? ($("mkdirYear").value.trim() || "") : "";
  if (!name) {
    setStatus("请填写文件夹名");
    return;
  }
  if (!activeProject) {
    setStatus("请先选择左侧项目");
    return;
  }
  $("btnMkdirCreate").disabled = true;
  try {
    const data = await api("/api/folders", {
      method: "POST",
      body: JSON.stringify({ project: activeProject, name, year, under }),
    });
    $("mkdirDlg").close();
    if (data.path) {
      expandedFolders.add(data.path);
      const parent = data.path.includes("/")
        ? data.path.slice(0, data.path.lastIndexOf("/"))
        : "";
      if (parent) expandedFolders.add(parent);
      importUnder = data.path; // 空夹也留在视图里，方便接着导入
    }
    setStatus(
      data.path
        ? `已建「${name}」。可点「导入」往里放资料。`
        : `已新建文件夹：${name}`,
    );
    await reloadIndex(false);
    syncImportPanelTitle();
  } finally {
    $("btnMkdirCreate").disabled = false;
  }
}

async function handleFileAct(act, path) {
  if (!path) return;
  if (act === "open") {
    await api("/api/open", { method: "POST", body: JSON.stringify({ path }) });
  } else if (act === "fav") {
    const entry = allEntries.find((e) => e.path === path);
    const makeFav = !(entry && entry.favorite);
    await api("/api/meta", { method: "POST", body: JSON.stringify({ path, favorite: makeFav }) });
    await reloadIndex(false);
  } else if (act === "edit") {
    ensureTagEditors();
    editingPath = path;
    $("editTitle").textContent = path;
    const entry = allEntries.find((e) => e.path === path) || {};
    tagEditors.file.setTags(entry.tags || []);
    $("editNote").value = entry.note || "";
    $("editFav").checked = !!entry.favorite;
    $("editDlg").showModal();
    setTimeout(() => $("editTagDraft")?.focus(), 30);
  } else if (act === "del") {
    const entry = allEntries.find((e) => e.path === path);
    const name = entry?.name || path;
    if (!confirm(`确定删除「${name}」？\n文件将从归档目录移除（坚果云也会同步删除）。`)) return;
    await api("/api/delete", { method: "POST", body: JSON.stringify({ path }) });
    setStatus(`已删除：${name}`);
    await reloadIndex(false);
  }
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
    if (menu) menu.dataset.filePath = path;
    openMoreMenu(btn);
    return;
  }
  closeAllMoreMenus();
  try {
    await handleFileAct(act, path);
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
    await reloadIndex(false);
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
  await reloadIndex(false);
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
  await reloadIndex(false);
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
    await reloadIndex(false);
  } finally {
    $("btnOrgApply").disabled = false;
  }
}

async function saveMeta(ev) {
  if (ev.submitter && ev.submitter.id !== "btnSaveMeta") return;
  ev.preventDefault();
  ensureTagEditors();
  $("editTagDraft")?.dispatchEvent(new Event("blur"));
  const tags = tagEditors.file.getTags();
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
  await reloadIndex(false);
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

let pendingDeclSuggestions = [];

function showDeclSuggestDialog(suggestions) {
  const list = suggestions || [];
  if (!list.length) return;
  pendingDeclSuggestions = list;
  const box = $("declSuggestList");
  $("declSuggestDesc").textContent =
    `在「导入模版文件」下检出 ${list.length} 个文件前 5 行含偏角/磁偏角。确认后才会添加「磁偏角」标签，跳过则不改。`;
  box.innerHTML = list
    .map((s) => {
      const decl =
        s.decl != null && String(s.decl).trim() !== ""
          ? `偏角值：${escapeHtml(String(s.decl))}`
          : "含「偏角/磁偏角」字段";
      const note = s.note ? ` · ${escapeHtml(s.note)}` : "";
      return `<div class="org-row"><b>${escapeHtml(s.name || s.path)}</b><span class="meta">${decl}${note}</span><div class="meta">${escapeHtml(s.path)}</div></div>`;
    })
    .join("");
  $("declSuggestDlg").showModal();
}

async function applyDeclSuggestions() {
  const list = pendingDeclSuggestions || [];
  if (!list.length) {
    $("declSuggestDlg").close();
    return;
  }
  $("btnDeclApply").disabled = true;
  try {
    const data = await api("/api/meta/batch_add_tag", {
      method: "POST",
      body: JSON.stringify({
        tag: "磁偏角",
        paths: list.map((s) => s.path),
      }),
    });
    pendingDeclSuggestions = [];
    $("declSuggestDlg").close();
    setStatus(`已为 ${data.count || 0} 个文件添加「磁偏角」标签`);
    await reloadIndex(false);
  } catch (err) {
    setStatus(err.message || String(err));
  } finally {
    $("btnDeclApply").disabled = false;
  }
}

async function uploadBrowserFilesChunked(files, project, year, under = "") {
  const chunkSize = 25;
  let total = 0;
  let failed = 0;
  const suggestions = [];
  for (let i = 0; i < files.length; i += chunkSize) {
    const slice = files.slice(i, i + chunkSize);
    const fd = new FormData();
    fd.append("project", project);
    fd.append("year", year);
    if (under) fd.append("under", under);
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
    if (Array.isArray(data.declination_suggestions)) {
      suggestions.push(...data.declination_suggestions);
    }
    setProgress((i + slice.length) / files.length);
    setStatus(`上传中… ${Math.min(i + slice.length, files.length)} / ${files.length}`);
  }
  return { count: total, failed, declination_suggestions: suggestions };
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
      return {
        count: job.count || done,
        failed: (job.failed || []).length,
        declination_suggestions: job.declination_suggestions || [],
        paths: job.paths || [],
      };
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
  const under = importUnder || "";
  $("btnImport").disabled = true;
  setProgress(0);
  setStatus(under ? `正在导入到「${under}」…` : "正在导入…");
  try {
    let n = 0;
    let failed = 0;
    const suggestions = [];
    if (hasBrowser) {
      const data = await uploadBrowserFilesChunked(pendingBrowserFiles, project, year, under);
      n += data.count || 0;
      failed += data.failed || 0;
      if (data.declination_suggestions) suggestions.push(...data.declination_suggestions);
      pendingBrowserFiles = [];
      $("fileInput").value = "";
      $("folderInput").value = "";
    }
    if (srcs.length) {
      setStatus("已提交后台拷贝，请稍候…");
      const data = await api("/api/import", {
        method: "POST",
        body: JSON.stringify({ srcs, project, year, under, async: true }),
      });
      if (data.async && data.job) {
        const result = await pollImportJob(data.job);
        n += result.count || 0;
        failed += result.failed || 0;
        if (result.declination_suggestions) suggestions.push(...result.declination_suggestions);
      } else {
        n += data.count || (data.paths || []).length;
        failed += (data.failed || []).length;
        if (data.declination_suggestions) suggestions.push(...data.declination_suggestions);
      }
      pendingPaths = [];
      $("importPath").value = "";
    }
    showPending();
    setProgress(1);
    setStatus(
      failed
        ? `完成：导入 ${n}，失败 ${failed}`
        : under
          ? `完成：已导入 ${n} 个文件 → ${under}`
          : `完成：已导入 ${n} 个文件`,
    );
    importUnder = "";
    updateNewFolderBtn();
    await reloadIndex(false);
    const uniq = [];
    const seen = new Set();
    for (const s of suggestions) {
      if (!s?.path || seen.has(s.path)) continue;
      seen.add(s.path);
      uniq.push(s);
    }
    if (uniq.length) showDeclSuggestDialog(uniq);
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
    if (!activeProject) {
      const first = (projects || []).find((p) => p && p !== "未分类");
      if (first) {
        activeProject = first;
        renderSpines();
        renderList();
      }
    }
    if (activeProject) $("importProject").value = activeProject;
    if (!$("importYear").value.trim()) {
      $("importYear").value = String(new Date().getFullYear());
    }
    syncImportPanelTitle();
    setStatus(
      importUnder
        ? `导入到「${importUnder.split("/").pop()}」：选来源后开始归档`
        : "选来源 → 确认项目 → 开始归档",
    );
  }
}

async function connectDefault() {
  setStatus("正在查找坚果云「工作归档」（优先 D 盘）…");
  const data = await api("/api/connect_default", {
    method: "POST",
    body: JSON.stringify({ prefer_d: true, force: true }),
  });
  await loadConfig();
  if (rootReady) {
    $("setupBox").classList.add("hidden");
    await reloadIndex(false);
    setStatus(`已连接：${data.archive_root || ""}`);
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
$("btnDeclSkip").addEventListener("click", () => {
  pendingDeclSuggestions = [];
  $("declSuggestDlg").close();
  setStatus("已跳过磁偏角标签推荐");
});
$("btnDeclApply").addEventListener("click", () => applyDeclSuggestions().catch((e) => setStatus(e.message)));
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
  // 菜单已挂到 body：点菜单内不关；点外面才关
  if (ev.target.closest(".more-menu") || ev.target.closest(".more-wrap") || ev.target.closest(".btn-more")) {
    return;
  }
  closeAllMoreMenus();
});
// 菜单挂到 body 后，点击项不在 #list 里，需在 document 上接管
document.addEventListener("click", (ev) => {
  const folderBtn = ev.target.closest(".more-menu[data-ported='1'] [data-folder-act]");
  if (folderBtn) {
    ev.preventDefault();
    ev.stopPropagation();
    const key = folderBtn.dataset.folderKey || "";
    const title = folderBtn.dataset.folderTitle || key;
    const act = folderBtn.dataset.folderAct;
    closeAllMoreMenus();
    if (act === "mkdir") {
      if (key) ensureActiveProjectFromKey(key);
      openMkdirDlg(key);
    } else if (act === "import-here") {
      startImportInto(key, title);
    } else if (act === "move-to") {
      openMoveDlg(key, title);
    } else if (act === "tags") {
      openFolderTagsDlg(key, title);
    } else if (act === "rename") {
      openRenameDlg(key, title);
    } else if (act === "promote") {
      promoteFolder(key, title).catch((e) => setStatus(e.message));
    } else if (act === "archive") {
      openFolderArchiveDlg(key, title);
    } else if (act === "delete") {
      deleteFolder(key, title, Number(folderBtn.dataset.folderCount || 0)).catch((e) =>
        setStatus(e.message),
      );
    }
    return;
  }
  const fileBtn = ev.target.closest(".more-menu[data-ported='1'] [data-act]");
  if (fileBtn) {
    // 文件菜单：把路径记在菜单 dataset 上
    const menu = fileBtn.closest(".more-menu");
    const path = menu?.dataset.filePath;
    if (!path) return;
    ev.preventDefault();
    ev.stopPropagation();
    const act = fileBtn.dataset.act;
    closeAllMoreMenus();
    handleFileAct(act, path).catch((e) => setStatus(e.message));
  }
});
window.addEventListener(
  "scroll",
  () => {
    closeAllMoreMenus();
  },
  true,
);
window.addEventListener("resize", () => closeAllMoreMenus());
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
  if (importUnder && activeProject && !importUnder.startsWith(activeProject)) {
    importUnder = "";
  }
  if (activeProject) {
    $("importProject").value = activeProject;
    // 进入项目时全部收起，由用户自己点「展开」
    for (const k of [...expandedFolders]) {
      if (k === activeProject || k.startsWith(activeProject + "/")) expandedFolders.delete(k);
    }
  }
  renderSpines();
  renderList();
  syncImportPanelTitle();
  updateNewFolderBtn();
});
$("spines").addEventListener("contextmenu", (ev) => {
  const btn = ev.target.closest(".spine");
  if (!btn) return;
  const name = btn.dataset.project || "";
  if (!name) return; // 「全部」不可改
  ev.preventDefault();
  activeProject = name;
  renderSpines();
  renderList();
  $("importProject").value = activeProject;
  updateNewFolderBtn();
  openProjectRenameDlg(name);
});
$("spines").addEventListener("dblclick", (ev) => {
  const btn = ev.target.closest(".spine");
  if (!btn) return;
  const name = btn.dataset.project || "";
  if (!name) return;
  ev.preventDefault();
  openProjectRenameDlg(name);
});
$("btnAddProject").addEventListener("click", () => openAddProjectDlg());
$("projectForm").addEventListener("submit", (e) => createProject(e).catch((err) => setStatus(err.message)));
$("mkdirForm").addEventListener("submit", (e) => createMkdir(e).catch((err) => setStatus(err.message)));
$("renameForm").addEventListener("submit", (e) => submitRename(e).catch((err) => setStatus(err.message)));
$("folderTagForm").addEventListener("submit", (e) => submitFolderTags(e).catch((err) => setStatus(err.message)));
$("moveForm").addEventListener("submit", (e) => submitMove(e).catch((err) => setStatus(err.message)));
$("btnNewFolder").addEventListener("click", () => openMkdirDlg(""));
// 所有弹窗「取消」：不走表单校验，直接关闭
document.addEventListener("click", (ev) => {
  const closer = ev.target.closest("[data-close-dlg]");
  if (!closer) return;
  ev.preventDefault();
  const id = closer.getAttribute("data-close-dlg");
  const dlg = id && $(id);
  if (dlg && typeof dlg.close === "function") dlg.close();
});
document.addEventListener("keydown", (ev) => {
  if (ev.key !== "Escape") return;
  for (const id of ["projectDlg", "mkdirDlg", "renameDlg", "folderTagDlg", "moveDlg", "folderDlg", "editDlg", "orgDlg"]) {
    const dlg = $(id);
    if (dlg && dlg.open) {
      dlg.close();
      ev.preventDefault();
      break;
    }
  }
});
$("list").addEventListener("click", (ev) => {
  const folderBtn = ev.target.closest("[data-folder-act]");
  if (folderBtn) {
    ev.preventDefault();
    ev.stopPropagation();
    const key = folderBtn.dataset.folderKey || "";
    const title = folderBtn.dataset.folderTitle || key;
    const act = folderBtn.dataset.folderAct;
    if (act === "more") {
      openMoreMenu(folderBtn);
      return;
    }
    closeAllMoreMenus();
    if (act === "mkdir") {
      if (key) ensureActiveProjectFromKey(key);
      openMkdirDlg(key);
    } else if (act === "import-here") {
      startImportInto(key, title);
    } else if (act === "move-to") {
      openMoveDlg(key, title);
    } else if (act === "tags") {
      openFolderTagsDlg(key, title);
    } else if (act === "rename") {
      openRenameDlg(key, title);
    } else if (act === "promote") {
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
  .then(() => (rootReady ? reloadIndex(false) : Promise.resolve()))
  .catch((e) => setStatus(e.message));
