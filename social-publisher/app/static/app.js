"use strict";

const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (t) => String(t ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

const STATUS_LABELS = {
  queued: "En attente de traitement", processing: "Amélioration en cours", ready: "À valider",
  process_error: "Erreur de traitement", scheduled: "Programmée", publishing: "Publication en cours",
  done: "Publiée", partial: "Publiée partiellement", error: "Échec", cancelled: "Annulée",
};
const FORMAT_LABELS = { feed: "Publication", reel: "Reel", story: "Story" };
const TARGET_LABELS = { instagram: "Instagram", facebook: "Facebook" };

async function api(path, opts = {}) {
  const res = await fetch(path, opts);
  let data = null;
  try { data = await res.json(); } catch { /* vide */ }
  if (!res.ok) {
    let msg = data?.detail ?? `Erreur ${res.status}`;
    if (Array.isArray(msg)) msg = msg.map((d) => d.msg).join(", ");
    throw new Error(msg);
  }
  return data;
}
const postJSON = (path, body) => api(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body ?? {}) });

function setMsg(el, text, kind = "") { el.textContent = text || ""; el.className = "msg " + kind; }
function fmtDate(iso) { return iso ? new Date(iso).toLocaleString("fr-CH", { dateStyle: "medium", timeStyle: "short" }) : ""; }
function mediaUrl(postId, name) { return `/media/${postId}/prepared/${encodeURIComponent(name)}`; }

// ====================================================== Onglets
function showTab(name) {
  $$(".tabs button").forEach((b) => b.classList.toggle("active", b.dataset.tab === name));
  $$(".tab").forEach((t) => t.classList.toggle("active", t.id === "tab-" + name));
  if (name === "history") loadHistory();
  if (name === "settings") loadSettings();
}
$$(".tabs button").forEach((b) => b.addEventListener("click", () => { location.hash = b.dataset.tab; showTab(b.dataset.tab); }));

// ====================================================== État de connexion
let STATUS = null;
async function loadStatus() {
  try { STATUS = await api("/api/status"); } catch { return; }
  const s = STATUS;
  $("#unlock-banner").hidden = !s.sync.locked;
  $("#conn-status").innerHTML = s.connected
    ? `<span class="dot ok"></span>Page « ${esc(s.page_name)} »` + (s.ig_username ? ` · Instagram @${esc(s.ig_username)}` : " · <span class='error'>pas d'Instagram lié</span>")
    : `<span class="dot"></span>Non connecté — voir Paramètres`;
  const ai = s.ai;
  $("#ai-status").innerHTML = ai.ok === null ? "Test de l'IA en cours…"
    : ai.ok ? "<span class='ok-text'>IA disponible sur cet ordinateur.</span>"
    : `<span class='error'>IA indisponible : ${esc(ai.error)}</span> Les autres améliorations restent actives.`;
  if (ai.ok === null) setTimeout(loadStatus, 4000);
}

// ====================================================== Étape 1 : formulaire
let FILES = [];
const fileInput = $("#file-input");
const dz = $("#dropzone");

function kindOf(f) {
  if (f.type.startsWith("video/") || /\.(mp4|mov|m4v|avi|mkv|webm)$/i.test(f.name)) return "video";
  if (f.type.startsWith("image/") || /\.(jpe?g|png|webp|bmp|gif|heic|heif|tiff?)$/i.test(f.name)) return "image";
  return null;
}
function addFiles(list) {
  for (const f of list) {
    const kind = kindOf(f);
    if (!kind) { alert(`Type de fichier non pris en charge : ${f.name}`); continue; }
    FILES.push({ file: f, kind, url: URL.createObjectURL(f) });
  }
  renderFiles();
}
function renderFiles() {
  const ul = $("#file-list");
  ul.innerHTML = "";
  FILES.forEach((it, i) => {
    const li = document.createElement("li");
    const preview = it.kind === "video"
      ? `<video class="thumb" src="${it.url}" muted preload="metadata"></video>`
      : `<img class="thumb" src="${it.url}" alt="" onerror="this.style.visibility='hidden'">`;
    li.innerHTML = `${preview}
      <div class="meta"><div class="name" title="${esc(it.file.name)}">${i + 1}. ${esc(it.file.name)}</div>
      ${it.kind === "video" ? "Vidéo" : "Image"} · ${(it.file.size / 1048576).toFixed(1)} Mo</div>
      <div class="tools">
        <button class="ghost" data-a="left" ${i === 0 ? "disabled" : ""} title="Avancer">◀</button>
        <button class="ghost" data-a="right" ${i === FILES.length - 1 ? "disabled" : ""} title="Reculer">▶</button>
        <button class="ghost danger" data-a="del" title="Retirer">✕</button></div>`;
    li.querySelector(".tools").addEventListener("click", (e) => {
      const a = e.target.dataset.a; if (!a) return;
      if (a === "del") { URL.revokeObjectURL(it.url); FILES.splice(i, 1); }
      if (a === "left" && i > 0) [FILES[i - 1], FILES[i]] = [FILES[i], FILES[i - 1]];
      if (a === "right" && i < FILES.length - 1) [FILES[i + 1], FILES[i]] = [FILES[i], FILES[i + 1]];
      renderFiles();
    });
    ul.appendChild(li);
  });
  checkForm();
}
fileInput.addEventListener("change", () => { addFiles(fileInput.files); fileInput.value = ""; });
["dragenter", "dragover"].forEach((ev) => dz.addEventListener(ev, (e) => { e.preventDefault(); dz.classList.add("over"); }));
["dragleave", "drop"].forEach((ev) => dz.addEventListener(ev, (e) => { e.preventDefault(); dz.classList.remove("over"); }));
dz.addEventListener("drop", (e) => addFiles(e.dataTransfer.files));

const getFormat = () => $("input[name=format]:checked").value;
const getTargets = () => $$("input[name=target]:checked").map((c) => c.value);

const tagsIn = (t) => t.match(/#[\p{L}\p{N}_]+/gu) || [];
let REVIEW_FORMAT = null;

function captionCounter(textarea, counter) {
  const t = textarea.value;
  const tags = tagsIn(t);
  counter.textContent = `${t.length} / 2200 caractères · ${tags.length} / 30 hashtags`;
  const bad = t.length > 2200 || tags.length > 30;
  counter.classList.toggle("bad", bad);
  // Doublons
  const seen = new Set(), dups = new Set();
  tags.forEach((x) => { const k = x.toLowerCase(); if (seen.has(k)) dups.add(x); seen.add(k); });
  const warns = [];
  if (tags.length > 30) warns.push(`Trop de hashtags : ${tags.length} (Instagram en accepte 30 au maximum).`);
  if (dups.size) warns.push(`Hashtags en double : ${[...dups].join(" ")}`);
  $("#tag-warn").innerHTML = warns.map((w) => `<div class="warn-box">${esc(w)}</div>`).join("")
    + (dups.size ? `<button class="ghost small" id="btn-dedupe">Retirer les doublons</button>` : "");
  // Légende obligatoire (sauf stories)
  const required = REVIEW_FORMAT !== "story";
  const textOnly = t.replace(/#[\p{L}\p{N}_]+/gu, "").trim();
  const missing = required && !textOnly;
  $("#caption-req").textContent = required ? (missing ? "obligatoire" : "✓") : "facultative (non affichée sur les stories)";
  $("#caption-req").classList.toggle("done", !missing);
  textarea.classList.toggle("invalid", missing);
  $("#btn-publish").disabled = missing || bad;
}
$("#review-caption").addEventListener("input", () => captionCounter($("#review-caption"), $("#review-caption-counter")));
$("#tag-warn").addEventListener("click", (e) => {
  if (e.target.id !== "btn-dedupe") return;
  const seen = new Set();
  const ta = $("#review-caption");
  ta.value = ta.value.replace(/\s*#[\p{L}\p{N}_]+/gu, (m) => {
    const k = m.trim().toLowerCase();
    if (seen.has(k)) return "";
    seen.add(k); return m;
  });
  captionCounter(ta, $("#review-caption-counter"));
});

// Groupes de hashtags : ajout en un clic
let HASHTAGS = { groups: [], default: "" };
async function loadHashtags() {
  try { HASHTAGS = await api("/api/hashtags"); } catch { return; }
  $("#tag-groups").innerHTML = HASHTAGS.groups.length
    ? HASHTAGS.groups.map((g, i) => `<button class="ghost" data-g="${i}" title="${esc(g.tags)}">+ ${esc(g.name)}</button>`).join("")
    : `<span class="hint">Astuce : créez des groupes de hashtags dans Paramètres pour les ajouter ici en un clic.</span>`;
}
$("#tag-groups").addEventListener("click", (e) => {
  const g = HASHTAGS.groups[e.target.dataset.g];
  if (!g) return;
  const ta = $("#review-caption");
  const have = new Set(tagsIn(ta.value).map((x) => x.toLowerCase()));
  const add = g.tags.split(/\s+/).filter((x) => x && !have.has(x.toLowerCase()));
  if (add.length) ta.value = ta.value.replace(/\s*$/, "") + (ta.value.trim() ? (tagsIn(ta.value.split("\n").pop()).length ? " " : "\n\n") : "") + add.join(" ");
  captionCounter(ta, $("#review-caption-counter"));
  ta.focus();
});
$$("input[name=format], input[name=target]").forEach((el) => el.addEventListener("change", checkForm));

function formProblems() {
  const errs = [], warns = [];
  const fmt = getFormat(), targets = getTargets(), n = FILES.length;
  const videos = FILES.filter((f) => f.kind === "video").length;
  if (!n) errs.push("Ajoutez au moins un fichier.");
  if (n > 10) errs.push("10 fichiers au maximum.");
  if (!targets.length) errs.push("Choisissez Instagram et/ou Facebook.");
  if (fmt === "reel" && (n !== 1 || videos !== 1)) errs.push("Un Reel doit contenir exactement une vidéo.");
  if (fmt === "feed" && n === 1 && videos === 1 && targets.includes("instagram"))
    warns.push("Sur Instagram, une vidéo seule est publiée comme Reel (visible aussi dans le fil).");
  if (fmt === "feed" && n > 1 && videos && targets.includes("facebook"))
    warns.push("Facebook ne mélange pas photos et vidéos : les photos formeront une publication, chaque vidéo une publication séparée.");
  if (fmt === "story") warns.push("Les stories n'affichent pas de légende (texte ignoré). Chaque fichier devient une story.");
  if (fmt === "feed" && n > 1 && targets.includes("instagram"))
    warns.push("Carrousel Instagram : toutes les images sont affichées au format de la première.");
  if (STATUS && !STATUS.connected) warns.push("Vous n'êtes pas encore connecté : vous pourrez préparer les fichiers, mais pas publier.");
  return { errs, warns };
}
function checkForm() {
  const { errs, warns } = formProblems();
  $("#form-warnings").innerHTML = [...errs.map((e) => `<div class="warn-box error">${esc(e)}</div>`),
    ...warns.map((w) => `<div class="warn-box">${esc(w)}</div>`)].join("");
  $("#btn-process").disabled = errs.length > 0;
}

$("#btn-process").addEventListener("click", async () => {
  const { errs } = formProblems();
  if (errs.length) return;
  const fd = new FormData();
  FILES.forEach((f) => fd.append("files", f.file, f.file.name));
  fd.append("format", getFormat());
  fd.append("targets", getTargets().join(","));
  fd.append("ai_upscale", $("#opt-ai").checked);
  fd.append("retouch", $("#opt-retouch").checked);
  fd.append("stabilize", $("#opt-stab").checked);
  const btn = $("#btn-process");
  btn.disabled = true;
  setMsg($("#form-msg"), "Envoi des fichiers à l'application…");
  try {
    const post = await api("/api/posts", { method: "POST", body: fd });
    setMsg($("#form-msg"), "");
    FILES.forEach((f) => URL.revokeObjectURL(f.url));
    FILES = []; renderFiles();
    openReview(post.id);
  } catch (e) {
    setMsg($("#form-msg"), e.message, "err");
  } finally { btn.disabled = false; }
});

// ====================================================== Étape 2 : traitement et aperçu
let CURRENT = null, pollTimer = null, reviewRendered = null;

function openReview(id) {
  CURRENT = id;
  localStorage.setItem("currentPost", id);
  reviewRendered = null;
  $("#step-form").hidden = true;
  $("#step-review").hidden = false;
  showTab("compose");
  pollReview();
}
function closeReview() {
  CURRENT = null; localStorage.removeItem("currentPost"); clearTimeout(pollTimer);
  $("#step-form").hidden = false; $("#step-review").hidden = true;
  checkForm();
}
$("#btn-new").addEventListener("click", closeReview);

async function pollReview() {
  clearTimeout(pollTimer);
  if (!CURRENT) return;
  let post;
  try { post = await api(`/api/posts/${CURRENT}`); } catch { closeReview(); return; }
  renderReview(post);
  if (["queued", "processing"].includes(post.status)) pollTimer = setTimeout(pollReview, 2000);
}

function renderReview(post) {
  const busy = ["queued", "processing"].includes(post.status);
  const ready = ["ready", "cancelled"].includes(post.status);
  $("#review-title").textContent = busy ? "Amélioration de la qualité en cours…"
    : ready ? "Aperçu : comparez avant / après, puis publiez" : STATUS_LABELS[post.status] || post.status;
  $("#review-sub").textContent = `${FORMAT_LABELS[post.format]} · ${post.targets.map((t) => TARGET_LABELS[t]).join(" + ")}`
    + (busy ? " · vous pouvez laisser cette page ouverte, le traitement continue en arrière-plan." : "");

  const box = $("#review-files");
  const key = post.status + post.updated_at;
  if (busy || reviewRendered !== post.status) {
    box.innerHTML = post.files.map((f, i) => {
      const head = `<h3>${i + 1}. ${esc(f.original)}</h3>`;
      if (f.error) return `<div class="rfile">${head}<p class="error">${esc(f.error)}</p></div>`;
      if (busy || f.progress < 100) {
        return `<div class="rfile">${head}<div class="progress"><div style="width:${f.progress || 0}%"></div></div>
          <div class="stage">${esc(f.stage || "")}</div></div>`;
      }
      const warns = (f.warnings || []).map((w) => `<div class="warn-box">${esc(w)}</div>`).join("");
      const steps = `<ul class="steps">${(f.steps || []).map((s) => `<li>${esc(s)}</li>`).join("")}</ul>`;
      const video = f.preview_video ? `<video src="${mediaUrl(post.id, f.preview_video)}" controls preload="metadata"></video>
        <p class="hint">Vidéo finale, telle qu'elle sera envoyée.</p>` : "";
      return `<div class="rfile">${head}${warns}<div class="review-grid">
        <div class="cmp-slot" data-before="${mediaUrl(post.id, f.preview_before)}" data-after="${mediaUrl(post.id, f.preview_after)}"></div>
        <div>${video}<strong>Traitements appliqués</strong>${steps}</div></div></div>`;
    }).join("");
    $$(".cmp-slot", box).forEach((slot) => slot.appendChild(makeCompare(slot.dataset.before, slot.dataset.after)));
    if (!busy) reviewRendered = post.status;
  }

  REVIEW_FORMAT = post.format;
  $("#review-actions").hidden = !ready;
  $("#review-error").hidden = post.status !== "process_error";
  if (ready && document.activeElement !== $("#review-caption") && $("#review-caption").dataset.post !== String(post.id)) {
    $("#review-caption").value = post.caption;
    $("#review-caption").dataset.post = post.id;
  }
  if (ready) captionCounter($("#review-caption"), $("#review-caption-counter"));
  if (["scheduled", "publishing", "done", "partial", "error"].includes(post.status)) {
    $("#review-actions").hidden = true;
  }
  void key;
}

function makeCompare(before, after) {
  const node = $("#tpl-compare").content.firstElementChild.cloneNode(true);
  const t = Date.now();
  $(".before", node).src = before + "?t=" + t;
  $(".after", node).src = after + "?t=" + t;
  const range = $("input", node), b = $(".before", node), h = $(".handle", node);
  range.addEventListener("input", () => {
    b.style.clipPath = `inset(0 ${100 - range.value}% 0 0)`;
    h.style.left = range.value + "%";
  });
  return node;
}

$("#btn-publish").addEventListener("click", async () => {
  const later = $("input[name=when]:checked").value === "later";
  let scheduled_at = null;
  if (later) {
    const v = $("#scheduled-at").value;
    if (!v) { setMsg($("#review-msg"), "Choisissez la date et l'heure.", "err"); return; }
    const d = new Date(v);
    if (d < new Date()) { setMsg($("#review-msg"), "Cette date est déjà passée.", "err"); return; }
    scheduled_at = d.toISOString();
  }
  const btn = $("#btn-publish"); btn.disabled = true;
  try {
    const post = await postJSON(`/api/posts/${CURRENT}/publish`, { caption: $("#review-caption").value, scheduled_at });
    setMsg($("#review-msg"), "");
    closeReview();
    location.hash = "history"; showTab("history");
    void post;
  } catch (e) { setMsg($("#review-msg"), e.message, "err"); }
  finally { btn.disabled = false; }
});

async function reprocess() {
  try {
    await postJSON(`/api/posts/${CURRENT}/reprocess`, {
      ai_upscale: $("#opt-ai").checked, retouch: $("#opt-retouch").checked, stabilize: $("#opt-stab").checked,
    });
    reviewRendered = null; pollReview();
  } catch (e) { alert(e.message); }
}
$("#btn-reprocess").addEventListener("click", reprocess);
$("#btn-reprocess-err").addEventListener("click", reprocess);

// ====================================================== Historique
let histTimer = null;
async function loadHistory() {
  clearTimeout(histTimer);
  let posts = [];
  try { posts = await api("/api/posts"); } catch (e) { $("#history").innerHTML = `<p class="error">${esc(e.message)}</p>`; return; }
  const box = $("#history");
  if (!posts.length) { box.innerHTML = `<div class="empty">Aucune publication pour l'instant.</div>`; return; }
  box.innerHTML = posts.map((p) => {
    const f0 = p.files[0] || {};
    const thumb = f0.preview_after ? `<img src="${mediaUrl(p.id, f0.preview_after)}" alt="">` : "";
    const results = p.targets.map((t) => {
      const r = p.results[t];
      if (!r) return "";
      const links = (r.links || []).filter((l) => l.url).map((l, i) => `<a href="${esc(l.url)}" target="_blank" rel="noopener">voir${r.links.length > 1 ? " " + (i + 1) : ""}</a>`).join(" · ");
      const cls = r.status === "done" ? "ok-text" : r.status === "error" ? "error" : "";
      return `<div class="presult"><strong>${TARGET_LABELS[t]}</strong> : <span class="${cls}">${esc(r.message)}</span> ${links}</div>`;
    }).join("");
    const when = p.status === "scheduled" ? `Programmée le ${fmtDate(p.scheduled_at)}`
      : ["done", "partial", "error", "publishing"].includes(p.status) ? `Publication : ${fmtDate(p.scheduled_at)}`
      : `Créée le ${fmtDate(p.created_at)}`;
    const acts = [];
    if (["ready", "cancelled", "queued", "processing", "process_error"].includes(p.status)) acts.push(`<button data-a="open" data-id="${p.id}">Ouvrir l'aperçu</button>`);
    if (p.status === "scheduled") acts.push(`<button class="ghost" data-a="cancel" data-id="${p.id}">Annuler</button>`);
    if (["error", "partial"].includes(p.status)) acts.push(`<button data-a="retry" data-id="${p.id}">Relancer</button>`);
    if (!["processing", "publishing"].includes(p.status)) acts.push(`<button class="ghost danger" data-a="del" data-id="${p.id}">Supprimer</button>`);
    return `<div class="card hpost"><div class="thumbs">${thumb}</div>
      <div><span class="badge ${p.status}">${STATUS_LABELS[p.status] || p.status}</span>
        <strong>${FORMAT_LABELS[p.format]}</strong> · ${p.files.length} fichier${p.files.length > 1 ? "s" : ""} ·
        ${p.targets.map((t) => TARGET_LABELS[t]).join(" + ")}
        <div class="when">${when}</div>
        <div class="cap">${esc(p.caption)}</div>${results}</div>
      <div class="actions">${acts.join("")}</div></div>`;
  }).join("");
  if (posts.some((p) => ["queued", "processing", "scheduled", "publishing"].includes(p.status)) && $("#tab-history").classList.contains("active")) {
    histTimer = setTimeout(loadHistory, 5000);
  }
}
$("#btn-refresh").addEventListener("click", loadHistory);
$("#history").addEventListener("click", async (e) => {
  const a = e.target.dataset.a, id = e.target.dataset.id;
  if (!a) return;
  try {
    if (a === "open") { location.hash = "compose"; openReview(Number(id)); return; }
    if (a === "cancel") await postJSON(`/api/posts/${id}/cancel`);
    if (a === "retry") await postJSON(`/api/posts/${id}/retry`);
    if (a === "del") {
      if (!confirm("Supprimer cette publication de l'historique ? (Rien n'est supprimé sur Instagram / Facebook.)")) return;
      await api(`/api/posts/${id}`, { method: "DELETE" });
      if (String(CURRENT) === id) closeReview();
    }
    loadHistory();
  } catch (err) { alert(err.message); }
});

// ====================================================== Paramètres
async function loadSettings() {
  const s = await api("/api/settings");
  $("#app-id").value = s.app_id;
  $("#app-secret").value = "";
  $("#app-secret").placeholder = s.has_secret ? "•••••• (enregistrée — laisser vide pour la garder)" : "";
  $("#graph-version").value = s.graph_version;
  $("#redirect-uri").textContent = s.redirect_uri;
  await loadStatus();
  const st = STATUS;
  $("#conn-detail").innerHTML = st.connected
    ? `<p class="ok-text">Connecté à la Page « ${esc(st.page_name)} »${st.ig_username ? ` et au compte Instagram @${esc(st.ig_username)}` : ""}.</p>`
      + (st.has_instagram ? "" : `<p class="error">Aucun compte Instagram professionnel n'est lié à cette Page.</p>`)
    : `<p>Non connecté.</p>`;
  const pages = await api("/api/pages");
  $("#pages-box").hidden = pages.pages.length < 2;
  $("#pages-select").innerHTML = pages.pages.map((p) =>
    `<option value="${esc(p.id)}" ${p.id === pages.selected ? "selected" : ""}>${esc(p.name)}${p.instagram ? " (@" + esc(p.instagram) + ")" : " (sans Instagram)"}</option>`).join("");
  $("#btn-test").hidden = $("#btn-disconnect").hidden = !st.connected;
  $("#admin-box").open = !st.connected && !st.sync.locked;
  renderSync(st.sync);
  const tags = await api("/api/hashtags");
  if (document.activeElement?.closest?.("#groups-editor") == null) { $("#default-tags").value = tags.default; renderGroups(tags.groups); }
  const t = st.tools;
  const line = (ok, label) => `<div>${ok ? "✅" : "⚠️"} ${label}</div>`;
  $("#tools-status").innerHTML = line(t.ffmpeg, "FFmpeg (traitement vidéo)")
    + line(t.vidstab, "Stabilisation vid.stab" + (t.vidstab ? "" : " (méthode de secours utilisée)"))
    + line(t.hdr_tonemap, "Conversion HDR → SDR (vidéos iPhone)")
    + line(t.realesrgan, "Real-ESRGAN installé")
    + line(st.ai.ok, "IA fonctionnelle sur cet ordinateur" + (st.ai.ok === false ? ` : ${esc(st.ai.error)}` : st.ai.ok === null ? " (test en cours…)" : ""));
}
function renderGroups(groups) {
  $("#groups-editor").innerHTML = groups.map((g) => `<div class="grp">
      <input class="g-name" placeholder="Nom (ex. Paysage)" value="${esc(g.name)}">
      <textarea class="g-tags" rows="2" placeholder="#montagne #lac #suisse">${esc(g.tags)}</textarea>
      <button class="ghost danger small g-del" title="Supprimer ce groupe">✕</button></div>`).join("")
    || `<p class="hint">Aucun groupe pour l'instant.</p>`;
}
function readGroups() {
  return $$("#groups-editor .grp").map((el) => ({ name: $(".g-name", el).value, tags: $(".g-tags", el).value }));
}
$("#groups-editor").addEventListener("click", (e) => {
  if (!e.target.classList.contains("g-del")) return;
  e.target.closest(".grp").remove();
  if (!$$("#groups-editor .grp").length) renderGroups([]);
});
$("#btn-add-group").addEventListener("click", () => renderGroups([...readGroups(), { name: "", tags: "" }]));
$("#btn-save-tags").addEventListener("click", async () => {
  try {
    const r = await postJSON("/api/hashtags", { groups: readGroups().filter((g) => g.name || g.tags), default: $("#default-tags").value });
    HASHTAGS = r; $("#default-tags").value = r.default; renderGroups(r.groups); loadHashtags();
    setMsg($("#tags-msg"), "Hashtags enregistrés.", "ok");
  } catch (e) { setMsg($("#tags-msg"), e.message, "err"); }
});

function renderSync(sy) {
  const git = sy.git || {};
  const gitLine = git.message ? `<p class="${git.status === "error" ? "error" : "hint"}">${esc(git.message)}</p>` : "";
  if (sy.locked) {
    $("#sync-detail").innerHTML = `<p class="error">Comptes synchronisés trouvés : déverrouillez-les avec le bandeau en haut de la page.</p>`;
    $("#sync-pass-form").hidden = true;
  } else if (sy.has_password && !sy.admin) {
    $("#sync-detail").innerHTML = `<p class="ok-text">✅ Comptes de l'événement déverrouillés. Ils sont mis à jour automatiquement à chaque lancement de l'outil.</p>`;
    $("#sync-pass-form").hidden = true;
  } else if (sy.has_password) {
    $("#sync-detail").innerHTML = `<p class="ok-text">✅ Partage actif : les comptes et les hashtags sont enregistrés chiffrés dans le dépôt et récupérés automatiquement par tous les PC.</p>` + gitLine;
    $("#sync-pass-form").hidden = true;
  } else {
    $("#sync-detail").innerHTML = `<p>Synchronisation non activée : les comptes restent uniquement sur ce PC.</p>`;
    $("#sync-pass-form").hidden = false;
  }
}
$("#sync-pass-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const pass = $("#sync-pass").value;
  if (!confirm(`Mot de passe de l'événement :\n\n${pass}\n\nL'avez-vous bien noté ? Il ne pourra pas être récupéré.`)) return;
  try {
    await postJSON("/api/sync/password", { password: pass });
    $("#sync-pass").value = "";
    setMsg($("#settings-msg"), "Partage des comptes activé. Donnez le mot de passe aux personnes qui utiliseront l'outil.", "ok"); loadSettings();
  } catch (err) { setMsg($("#settings-msg"), err.message, "err"); }
});
$("#btn-gen-pass").addEventListener("click", () => {
  // 4 groupes de 4 caractères faciles à dicter (sans 0/O, 1/l/I)
  const chars = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789";
  const rnd = new Uint32Array(16); crypto.getRandomValues(rnd);
  const groups = [];
  for (let g = 0; g < 4; g++) groups.push([...rnd.slice(g * 4, g * 4 + 4)].map((n) => chars[n % chars.length]).join(""));
  $("#sync-pass").value = groups.join("-");
});
$("#unlock-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    await postJSON("/api/sync/unlock", { password: $("#unlock-pass").value });
    $("#unlock-pass").value = ""; setMsg($("#unlock-msg"), "");
    await loadStatus(); loadHashtags();
    if ($("#tab-settings").classList.contains("active")) loadSettings();
  } catch (err) { setMsg($("#unlock-msg"), err.message, "err"); }
});

$("#btn-save-settings").addEventListener("click", async () => {
  try {
    await postJSON("/api/settings", { app_id: $("#app-id").value, app_secret: $("#app-secret").value, graph_version: $("#graph-version").value });
    setMsg($("#settings-msg"), "Paramètres enregistrés.", "ok"); loadSettings();
  } catch (e) { setMsg($("#settings-msg"), e.message, "err"); }
});
$("#btn-copy").addEventListener("click", () => navigator.clipboard.writeText($("#redirect-uri").textContent));
$("#btn-login").addEventListener("click", (e) => {
  if (!$("#app-id").value) { e.preventDefault(); setMsg($("#settings-msg"), "Renseignez et enregistrez d'abord l'App ID et la clé secrète.", "err"); }
});
$("#btn-token").addEventListener("click", async () => {
  try {
    await postJSON("/api/token", { token: $("#manual-token").value });
    $("#manual-token").value = "";
    setMsg($("#settings-msg"), "Connexion réussie.", "ok"); loadSettings();
  } catch (e) { setMsg($("#settings-msg"), e.message, "err"); }
});
$("#btn-select-page").addEventListener("click", async () => {
  try { await postJSON("/api/pages/select", { page_id: $("#pages-select").value }); setMsg($("#settings-msg"), "Page sélectionnée.", "ok"); loadSettings(); }
  catch (e) { setMsg($("#settings-msg"), e.message, "err"); }
});
$("#btn-test").addEventListener("click", async () => {
  try {
    const r = await postJSON("/api/test");
    setMsg($("#settings-msg"), `Connexion OK : Facebook « ${r.facebook} »` + (r.instagram ? `, Instagram ${r.instagram}` : "") + (r.quota ? ` — ${r.quota}` : ""), "ok");
  } catch (e) { setMsg($("#settings-msg"), e.message, "err"); }
});
$("#btn-disconnect").addEventListener("click", async () => {
  if (!confirm("Se déconnecter de Facebook / Instagram ?")) return;
  await postJSON("/api/disconnect"); setMsg($("#settings-msg"), "Déconnecté.", "ok"); loadSettings();
});

// ====================================================== Démarrage
(function init() {
  const h = location.hash.replace("#", "");
  const [tab, query] = h.split("?");
  const params = new URLSearchParams(query || "");
  if (params.get("error")) setMsg($("#settings-msg"), "Connexion refusée : " + params.get("error"), "err");
  if (params.get("ok")) setMsg($("#settings-msg"), "Connexion réussie.", "ok");
  loadStatus().then(checkForm);
  loadHashtags();
  const cur = localStorage.getItem("currentPost");
  if (cur && (!tab || tab === "compose")) openReview(Number(cur));
  else showTab(["history", "settings"].includes(tab) ? tab : "compose");
  checkForm();
})();
window.addEventListener("hashchange", () => {
  const tab = location.hash.replace("#", "").split("?")[0];
  if (["compose", "history", "settings"].includes(tab)) showTab(tab);
});
