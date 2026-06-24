const state = {
  projects: [],
  statuses: [],
  selectedId: "",
  q: "",
  status: "",
  source: "",
  sortBy: "priority",
  sortDir: "asc",
  detailProject: null,
  historyAsc: false,
  archiveOpen: false,
  resourceOpen: false,
};

const $ = (selector) => document.querySelector(selector);
const basePath = detectedBasePath("/birds-eye");

function fmtTime(value) {
  if (!value) return "never";
  return new Date(value * 1000).toLocaleString();
}

function statusMeta(id) {
  return state.statuses.find((item) => item.id === id) || { id, label: id, tone: "neutral" };
}

async function api(path, options = {}) {
  const response = await fetch(apiPath(path), {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  if (!response.ok) throw new Error(await response.text());
  return response.json();
}

function detectedBasePath(marker) {
  const configured = document.documentElement?.dataset?.basePath || "";
  if (configured) return configured.replace(/\/$/, "");
  const pathname = window.location.pathname || "";
  return pathname === marker || pathname.startsWith(`${marker}/`) ? marker : "";
}

function apiPath(path) {
  return `${basePath}${path}`;
}

async function loadMeta() {
  const meta = await api("/api/meta");
  state.statuses = meta.statuses;
  const scan = meta.last_scan ? `${meta.last_scan.status} scan · ${fmtTime(meta.last_scan.completed_at || meta.last_scan.started_at)}` : "no scan yet";
  $("#metaLine").textContent = `${meta.project_count} projects · ${scan} · v${meta.version}`;
  $("#statusFilter").innerHTML = `<option value="">All statuses</option>` + state.statuses.filter((item) => meta.status_counts[item.id]).map((item) => (
    `<option value="${item.id}">${item.label}</option>`
  )).join("");
  $("#stats").innerHTML = [
    stat("Projects", meta.project_count, { kind: "all" }),
    ...Object.entries(meta.source_counts).map(([type, count]) => stat(displayLabel(type), count, { kind: "source", value: type })),
    ...state.statuses
      .filter((item) => meta.status_counts[item.id])
      .map((item) => stat(item.label, meta.status_counts[item.id], { kind: "status", value: item.id })),
  ].join("");
  document.querySelectorAll(".stat[data-filter-kind]").forEach((tile) => {
    tile.addEventListener("click", () => {
      if (tile.dataset.filterKind === "all") {
        state.status = "";
        state.source = "";
        state.q = "";
        $("#searchInput").value = "";
      } else if (tile.dataset.filterKind === "status") {
        state.status = state.status === tile.dataset.filterValue ? "" : tile.dataset.filterValue;
      } else if (tile.dataset.filterKind === "source") {
        state.source = state.source === tile.dataset.filterValue ? "" : tile.dataset.filterValue;
      }
      $("#statusFilter").value = state.status;
      loadProjects();
      loadMeta();
    });
  });
}

function stat(label, value, filter = { kind: "", value: "" }) {
  const kind = filter.kind || "";
  const filterValue = filter.value || "";
  const active = (kind === "status" && state.status === filterValue) || (kind === "source" && state.source === filterValue) ? " active" : "";
  const title = kind === "all" ? "Clear filters" : `Filter by ${label}`;
  const attrs = kind ? ` data-filter-kind="${escapeHtml(kind)}" data-filter-value="${escapeHtml(filterValue)}" role="button" tabindex="0" title="${escapeHtml(title)}"` : "";
  return `<div class="stat${active}"${attrs}><strong>${value}</strong><span>${escapeHtml(label)}</span></div>`;
}

async function loadProjects(autoSelect = true) {
  const params = new URLSearchParams();
  if (state.q) params.set("q", state.q);
  if (state.status) {
    params.set("status", state.status);
  } else {
    params.set("exclude_status", "archived");
  }
  const payload = await api(`/api/projects?${params.toString()}`);
  const sourceFiltered = state.source
    ? payload.projects.filter((project) => String(project.source_types || "").split(",").includes(state.source))
    : payload.projects;
  state.projects = sortProjects(sourceFiltered);
  renderProjects();
  if (autoSelect && !state.selectedId && state.projects[0]) selectProject(state.projects[0].id);
}

function renderProjects() {
  $("#projectList").innerHTML = state.projects.map((project) => {
    const meta = statusMeta(project.status);
    const types = project.source_types ? project.source_types.split(",").map(displayLabel).join(" · ") : "No sources";
    return `
      <button class="project-row ${project.id === state.selectedId ? "active" : ""}" data-id="${project.id}">
        <span class="project-name">${escapeHtml(project.name)}</span>
        <span class="pill ${meta.tone}">${escapeHtml(meta.label)}</span>
        <span class="project-summary">${escapeHtml(project.summary || project.derived_status || "")}</span>
        <span class="muted">${project.source_count || 0} sources · ${escapeHtml(types)}</span>
      </button>
    `;
  }).join("");
  document.querySelectorAll(".project-row").forEach((row) => {
    row.addEventListener("click", () => selectProject(row.dataset.id));
  });
}

async function selectProject(id) {
  state.selectedId = id;
  renderProjects();
  const { project } = await api(`/api/projects/${id}`);
  renderDetail(project);
}

function renderDetail(project) {
  state.detailProject = project;
  const meta = statusMeta(project.status);
  $("#detail").innerHTML = `
    <div class="detail-head">
      <div>
        <div class="detail-title">
          <h2>${escapeHtml(project.name)}</h2>
          <span class="pill ${meta.tone}">${escapeHtml(meta.label)}</span>
          <span class="pill score-pill" data-tooltip="Scanner-derived 0-100 score based on local activity, Git state, and source signals. Higher usually means fresher or more active.">Score ${project.health_score}</span>
        </div>
        <p class="muted">${escapeHtml(project.summary || "No summary")}</p>
      </div>
      <div class="muted">Updated ${fmtTime(project.updated_at)}</div>
    </div>

    <div class="editor">
      <label class="field-label">Status
        <select id="editStatus">
          ${state.statuses.map((item) => `<option value="${item.id}" ${item.id === project.status ? "selected" : ""}>${item.label}</option>`).join("")}
        </select>
      </label>
      <label class="field-label">Priority
        <input id="editPriority" type="number" min="1" max="5" value="${project.priority}" title="Priority">
      </label>
      <button id="saveProject">Save</button>
      <button id="resourceProject">Resource</button>
      <button id="archiveProject" class="danger">Archive</button>
    </div>

    <div class="split" style="margin: 10px 0;">
      <textarea id="editSummary">${escapeHtml(project.summary || "")}</textarea>
    </div>

    <div id="archivePanel" class="archive-panel ${state.archiveOpen ? "" : "hidden"}">
      <label for="archiveReason">Archive reason</label>
      <textarea id="archiveReason" placeholder="Why is this project moving to 4-Archive?"></textarea>
      <div class="archive-actions">
        <button id="confirmArchive" class="danger">Move to 4-Archive</button>
        <button id="cancelArchive">Cancel</button>
      </div>
      <p id="archiveError" class="error-text"></p>
    </div>

    <div id="resourcePanel" class="resource-panel ${state.resourceOpen ? "" : "hidden"}">
      <strong>Move to 3-Resources</strong>
      <p>This moves the folder to a sibling 3-Resources directory and removes it from Birds Eye.</p>
      <div class="archive-actions">
        <button id="confirmResource">Move to 3-Resources</button>
        <button id="cancelResource">Cancel</button>
      </div>
      <p id="resourceError" class="error-text"></p>
    </div>

    <div class="source-health">${sourceHealthTemplate(project.sources)}</div>

    <div class="detail-grid">
      <div class="panel">
        <h3>Sources</h3>
        ${project.sources.map(sourceTemplate).join("") || `<p class="muted">No sources</p>`}
      </div>
      <div class="split">
        <div class="panel">
          <h3>Comment</h3>
          <div class="comment-box">
            <textarea id="commentBody"></textarea>
            <button id="addComment">Add comment</button>
          </div>
          <div class="comments">${project.comments.map(commentTemplate).join("") || `<p class="muted">No comments</p>`}</div>
        </div>
        <div class="panel">
          <div class="panel-head">
            <h3>History</h3>
            <button id="toggleHistory" title="Flip history sort">↕</button>
          </div>
          <p class="muted" id="historyRange"></p>
          <div class="history" id="historyList"></div>
        </div>
      </div>
    </div>
  `;
  $("#saveProject").addEventListener("click", () => saveProject(project.id));
  $("#resourceProject").addEventListener("click", () => {
    state.resourceOpen = true;
    state.archiveOpen = false;
    renderDetail(project);
  });
  $("#archiveProject").addEventListener("click", () => {
    state.archiveOpen = true;
    state.resourceOpen = false;
    renderDetail(project);
  });
  $("#cancelArchive").addEventListener("click", () => {
    state.archiveOpen = false;
    renderDetail(project);
  });
  $("#cancelResource").addEventListener("click", () => {
    state.resourceOpen = false;
    renderDetail(project);
  });
  $("#confirmArchive").addEventListener("click", () => archiveProject(project.id));
  $("#confirmResource").addEventListener("click", () => markResource(project.id));
  $("#addComment").addEventListener("click", () => addComment(project.id));
  $("#toggleHistory").addEventListener("click", () => {
    state.historyAsc = !state.historyAsc;
    renderHistory();
  });
  renderHistory();
}

function sourceHealthTemplate(sources) {
  if (!sources.length) return "";
  return sources.map((source) => {
    const meta = statusMeta(source.signal_status);
    return `<span class="pill ${meta.tone}">${escapeHtml(displayLabel(source.type))} · ${escapeHtml(displayLabel(source.signal_status))} · ${fmtTime(source.last_seen_at)}</span>`;
  }).join("");
}

function sourceTemplate(source) {
  const meta = statusMeta(source.signal_status);
  return `
    <section class="source">
      <div class="source-head">
        <strong>${escapeHtml(displayLabel(source.label))}</strong>
        <span class="pill ${meta.tone}">${escapeHtml(displayLabel(source.type))}</span>
      </div>
      <div class="source-ref">${linkForRef(source.ref)}</div>
      <p class="muted">${escapeHtml(source.signal_summary || "")} · seen ${fmtTime(source.last_seen_at)}</p>
      <div class="signals">
        ${source.signals.map(signalTemplate).join("")}
      </div>
    </section>
  `;
}

function signalTemplate(signal) {
  return `<span class="signal">${escapeHtml(signal.key)}: ${linkForRef(signal.value)}</span>`;
}

function commentTemplate(comment) {
  return `<div class="comment-row"><span>${escapeHtml(comment.body)}</span><time>${fmtTime(comment.created_at)}</time></div>`;
}

function historyTemplate(item) {
  const label = item.field ? `${item.field}: ${item.old_value || ""} → ${item.new_value || ""}` : item.note;
  return `<div class="history-row"><span>${escapeHtml(item.event_type)} · ${escapeHtml(label || "")}</span><time>${fmtTime(item.created_at)}</time></div>`;
}

function renderHistory() {
  const project = state.detailProject;
  if (!project) return;
  const rows = [...project.history].sort((a, b) => state.historyAsc ? a.created_at - b.created_at : b.created_at - a.created_at);
  const page = rows.slice(0, 10);
  $("#historyRange").textContent = rows.length ? `1-${page.length} of ${rows.length} · ${state.historyAsc ? "oldest" : "newest"} first` : "No history";
  $("#historyList").innerHTML = page.map(historyTemplate).join("") || `<p class="muted">No history</p>`;
}

async function saveProject(id) {
  const payload = {
    status: $("#editStatus").value,
    priority: Number($("#editPriority").value),
    summary: $("#editSummary").value,
  };
  const { project } = await api(`/api/projects/${id}`, { method: "PATCH", body: JSON.stringify(payload) });
  await loadMeta();
  await loadProjects();
  renderDetail(project);
}

async function addComment(id) {
  const body = $("#commentBody").value;
  if (!body.trim()) return;
  const { project } = await api(`/api/projects/${id}/comments`, { method: "POST", body: JSON.stringify({ body }) });
  renderDetail(project);
}

async function openPath(path) {
  try {
    await api("/api/open-path", { method: "POST", body: JSON.stringify({ path }) });
  } catch (err) {
    alert(err.message);
  }
}

async function archiveProject(id) {
  const nextId = nextProjectId(id);
  const button = $("#confirmArchive");
  const error = $("#archiveError");
  const reason = $("#archiveReason").value;
  button.disabled = true;
  error.textContent = "";
  try {
    await api(`/api/projects/${id}/archive`, { method: "POST", body: JSON.stringify({ reason }) });
    state.archiveOpen = false;
    await advanceAfterMove(nextId);
  } catch (err) {
    error.textContent = err.message;
  } finally {
    button.disabled = false;
  }
}

async function markResource(id) {
  const nextId = nextProjectId(id);
  const button = $("#confirmResource");
  const error = $("#resourceError");
  button.disabled = true;
  error.textContent = "";
  try {
    await api(`/api/projects/${id}/resource`, { method: "POST", body: JSON.stringify({}) });
    state.resourceOpen = false;
    await advanceAfterMove(nextId);
  } catch (err) {
    error.textContent = err.message;
  } finally {
    button.disabled = false;
  }
}

function nextProjectId(id) {
  const visible = state.projects.filter((project) => project.id !== id);
  const index = state.projects.findIndex((project) => project.id === id);
  if (index === -1) return visible[0]?.id || "";
  return visible[Math.min(index, visible.length - 1)]?.id || "";
}

async function advanceAfterMove(nextId) {
  state.selectedId = "";
  await loadMeta();
  await loadProjects(false);
  const target = nextId && state.projects.some((project) => project.id === nextId)
    ? nextId
    : state.projects[0]?.id;
  if (target) {
    await selectProject(target);
  } else {
    state.detailProject = null;
    $("#detail").innerHTML = `<div class="empty">Select a project</div>`;
  }
}

function formatValue(value) {
  if (value === null || value === undefined || value === "") return "none";
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}

function displayLabel(value) {
  const raw = String(value || "");
  const special = { github: "GitHub" };
  if (special[raw.toLowerCase()]) return special[raw.toLowerCase()];
  return raw
    .replaceAll("_", " ")
    .replaceAll("-", " ")
    .split(" ")
    .filter(Boolean)
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1).toLowerCase())
    .join(" ");
}

function isUrl(value) {
  return typeof value === "string" && /^https?:\/\//i.test(value);
}

function isLocalPath(value) {
  return typeof value === "string" && value.startsWith("/home/user/");
}

function linkForRef(value) {
  const text = formatValue(value);
  if (isUrl(value)) {
    return `<a href="${escapeHtml(value)}" target="_blank" rel="noopener noreferrer">${escapeHtml(text)}</a>`;
  }
  if (isLocalPath(value)) {
    return `<button class="inline-link path-link" data-path="${escapeHtml(value)}">${escapeHtml(text)}</button>`;
  }
  return escapeHtml(text);
}

function sortProjects(projects) {
  const rows = [...projects];
  const direction = state.sortDir === "asc" ? 1 : -1;
  const statusRank = (status) => {
    const order = ["blocked", "review", "active", "tracking", "intake", "shipped", "dormant", "archived"];
    const index = order.indexOf(status);
    return index === -1 ? 99 : index;
  };
  rows.sort((a, b) => {
    let left;
    let right;
    switch (state.sortBy) {
      case "score":
        left = a.health_score || 0;
        right = b.health_score || 0;
        break;
      case "updated":
        left = a.updated_at || 0;
        right = b.updated_at || 0;
        break;
      case "created":
        left = a.created_at || 0;
        right = b.created_at || 0;
        break;
      case "name":
        return direction * String(a.name || "").localeCompare(String(b.name || ""));
      case "last_signal":
        left = a.last_signal_at || 0;
        right = b.last_signal_at || 0;
        break;
      case "sources":
        left = a.source_count || 0;
        right = b.source_count || 0;
        break;
      case "priority":
        left = a.priority || 0;
        right = b.priority || 0;
        break;
      default:
        left = statusRank(a.status);
        right = statusRank(b.status);
        return left === right ? (b.updated_at || 0) - (a.updated_at || 0) : left - right;
    }
    if (left === right) return String(a.name || "").localeCompare(String(b.name || ""));
    return direction * (left - right);
  });
  return rows;
}

function escapeHtml(value) {
  return String(value)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

$("#searchInput").addEventListener("input", (event) => {
  state.q = event.target.value;
  loadProjects();
});

$("#statusFilter").addEventListener("change", (event) => {
  state.status = event.target.value;
  loadProjects();
  loadMeta();
});

$("#sortBy").addEventListener("change", (event) => {
  state.sortBy = event.target.value;
  loadProjects();
});

$("#sortDirToggle").addEventListener("click", (event) => {
  state.sortDir = state.sortDir === "asc" ? "desc" : "asc";
  event.currentTarget.dataset.direction = state.sortDir;
  event.currentTarget.title = state.sortDir === "asc" ? "Ascending" : "Descending";
  event.currentTarget.setAttribute("aria-label", state.sortDir === "asc" ? "Sort ascending" : "Sort descending");
  loadProjects();
});

document.addEventListener("click", (event) => {
  const pathButton = event.target.closest(".path-link");
  if (!pathButton) return;
  event.preventDefault();
  openPath(pathButton.dataset.path);
});

$("#scanButton").addEventListener("click", async () => {
  $("#scanButton").disabled = true;
  try {
    await api("/api/scan", { method: "POST", body: JSON.stringify({}) });
    await loadMeta();
    await loadProjects();
  } finally {
    $("#scanButton").disabled = false;
  }
});

$("#sortBy").value = state.sortBy;
$("#sortDirToggle").dataset.direction = state.sortDir;
$("#sortDirToggle").title = "Ascending";
$("#sortDirToggle").setAttribute("aria-label", "Sort ascending");

loadMeta().then(loadProjects).catch((error) => {
  $("#detail").innerHTML = `<pre>${escapeHtml(error.message)}</pre>`;
});
