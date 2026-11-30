/* Shorts Studio PWA — vanilla, no build step, offline-tolerant shell.
   Talks to the API in docs/PHOTO_TO_SHORTS_API.md (tools/photo_server.py locally,
   worker.js in production). */
(() => {
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => [...r.querySelectorAll(s)];
  const API = "/api/v1";

  const state = {
    photos: [],            // [{id,url,path,name}]
    style: "yellow",
    analysis: null,
    hook: "",
    job: null,
    jobs: [],
    inst: null,
  };

  const PHASES = {
    queued: "대기 중", analyze: "사진을 읽는 중", segments: "장면을 만드는 중",
    voice: "나레이션 합성 중", graph: "시네마틱 합성 중", done: "완성", error: "실패",
  };

  function toast(msg) {
    const t = $("#toast");
    t.textContent = msg;
    t.classList.add("show");
    clearTimeout(t._h);
    t._h = setTimeout(() => t.classList.remove("show"), 2200);
  }
  const fmt = (s) => `${Math.floor(s / 60)}:${String(Math.round(s % 60)).padStart(2, "0")}`;

  /* ── navigation ───────────────────────────────────── */
  function show(view) {
    $$(".view").forEach((v) => v.classList.toggle("is-active", v.id === `view-${view}`));
    $$(".tab").forEach((t) => {
      const on = t.dataset.view === view;
      t.classList.toggle("is-on", on);
      t.setAttribute("aria-current", on ? "page" : "false");
    });
    if (view === "library") loadLibrary();
    window.scrollTo({ top: 0, behavior: "smooth" });
  }
  $$(".tab").forEach((t) => t.addEventListener("click", () => show(t.dataset.view)));
  $("#planChip").addEventListener("click", () => show("settings"));

  /* ── photo picking ────────────────────────────────── */
  const input = $("#fileInput");
  const drop = $("#dropZone");
  drop.addEventListener("click", () => input.click());
  input.addEventListener("change", () => addFiles([...input.files]));
  ["dragenter", "dragover"].forEach((e) =>
    drop.addEventListener(e, (ev) => { ev.preventDefault(); drop.classList.add("dragging"); }));
  ["dragleave", "drop"].forEach((e) =>
    drop.addEventListener(e, (ev) => { ev.preventDefault(); drop.classList.remove("dragging"); }));
  drop.addEventListener("drop", (ev) => addFiles([...(ev.dataTransfer?.files || [])]));

  async function addFiles(files) {
    const imgs = files.filter((f) => f.type.startsWith("image/"));
    if (!imgs.length) return;
    if (state.photos.length + imgs.length > 10) {
      toast("사진은 최대 10장까지");
      return;
    }
    const fd = new FormData();
    imgs.slice(0, 10 - state.photos.length).forEach((f) => fd.append("photos", f));
    try {
      const r = await fetch(`${API}/photos`, { method: "POST", body: fd });
      if (!r.ok) throw new Error((await r.json()).error || r.status);
      const data = await r.json();
      data.photos.forEach((p, i) => {
        const file = imgs[i];
        state.photos.push({
          id: p.id, path: p.path, name: file?.name || `photo-${i + 1}`,
          url: URL.createObjectURL(file),
        });
      });
      renderThumbs();
    } catch (e) {
      toast(`업로드 실패: ${e.message}`);
    }
  }

  function renderThumbs() {
    const box = $("#thumbs");
    box.innerHTML = "";
    state.photos.forEach((p, i) => {
      const el = document.createElement("div");
      el.className = "thumb";
      el.innerHTML = `
        <img src="${p.url}" alt="${p.name}" />
        <span class="idx">${i + 1}</span>
        <button class="rm" aria-label="삭제">×</button>
        <div class="mv">
          <button data-mv="-1" ${i === 0 ? "disabled" : ""} aria-label="앞으로">←</button>
          <button data-mv="1" ${i === state.photos.length - 1 ? "disabled" : ""} aria-label="뒤로">→</button>
        </div>`;
      el.querySelector(".rm").onclick = () => {
        state.photos.splice(i, 1);
        resetScript();
        renderThumbs();
      };
      $$(".mv button", el).forEach((b) => (b.onclick = () => {
        const j = i + Number(b.dataset.mv);
        if (j < 0 || j >= state.photos.length) return;
        [state.photos[i], state.photos[j]] = [state.photos[j], state.photos[i]];
        renderThumbs();
      }));
      box.appendChild(el);
    });
    const n = state.photos.length;
    $("#photoHint").textContent = n
      ? `${n}장 선택됨 · ${n < 2 ? "한 장 더 넣으면 리듬이 생깁니다" : "좋아요. 이제 스타일을 고르세요"}`
      : "아직 사진이 없습니다.";
    $("#makeBtn").disabled = n === 0;
    $("#analyzeBtn").disabled = n === 0;
  }

  /* ── style / toggles ──────────────────────────────── */
  $$(".style-chip").forEach((c) => c.addEventListener("click", () => {
    state.style = c.dataset.style;
    $$(".style-chip").forEach((x) => {
      const on = x === c;
      x.classList.toggle("is-on", on);
      x.setAttribute("aria-checked", String(on));
    });
  }));

  function resetScript() {
    state.analysis = null;
    state.hook = "";
    $("#scriptCard").hidden = true;
  }

  /* ── analyze ──────────────────────────────────────── */
  $("#analyzeBtn").addEventListener("click", async () => {
    if (!state.photos.length) return;
    const btn = $("#analyzeBtn");
    btn.disabled = true;
    btn.textContent = "사진을 읽는 중…";
    try {
      const r = await fetch(`${API}/analyze`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ photos: state.photos.map((p) => ({ path: p.path })) }),
      });
      const data = await r.json();
      if (!r.ok) throw new Error(data.error || r.status);
      state.analysis = data.analysis;
      state.hook = data.analysis.chosen_hook || (data.hook_titles || [])[0] || "";
      renderScript(data);
    } catch (e) {
      toast(`대본 생성 실패: ${e.message}`);
    } finally {
      btn.disabled = false;
      btn.textContent = "대본만 먼저 보기";
    }
  });

  function renderScript(data) {
    const a = state.analysis;
    $("#scriptCard").hidden = false;
    $("#scriptSource").textContent = data.source === "gemini" ? "Gemini Vision" : "오프라인 템플릿";
    $("#hookInput").value = state.hook;
    const vars = $("#hookVariants");
    vars.innerHTML = "";
    (a.hook_titles || []).forEach((h) => {
      const b = document.createElement("button");
      b.textContent = h;
      b.onclick = () => { state.hook = h; $("#hookInput").value = h; };
      vars.appendChild(b);
    });
    const ol = $("#scriptLines");
    ol.innerHTML = "";
    (a.scenes || []).forEach((s) => {
      const li = document.createElement("li");
      li.textContent = s.line;
      ol.appendChild(li);
    });
    $("#scriptCard").scrollIntoView({ behavior: "smooth", block: "nearest" });
  }
  $("#hookInput").addEventListener("input", (e) => (state.hook = e.target.value));

  /* ── render ───────────────────────────────────────── */
  $("#makeBtn").addEventListener("click", async () => {
    if (!state.photos.length) return;
    const body = {
      photos: state.photos.map((p) => ({ path: p.path })),
      style: state.style,
      hook: state.hook || null,
      voice: $("#voiceToggle").checked,
      watermark: $("#wmToggle").checked,
    };
    setBusy(true);
    try {
      const r = await fetch(`${API}/jobs`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      if (!r.ok) throw new Error((await r.json()).error || r.status);
      state.job = await r.json();
      poll(state.job.id);
    } catch (e) {
      setBusy(false);
      toast(`생성 실패: ${e.message}`);
    }
  });

  function setBusy(on) {
    $("#progress").hidden = !on;
    if (on) $("#previewCol").scrollIntoView({ behavior: "smooth", block: "start" });
    $("#emptyPreview").style.display = on ? "none" : "";
    $("#video").hidden = true;
    $("#phoneMeta").hidden = true;
    $("#makeBtn").disabled = on || !state.photos.length;
    if (on) setProgress(0, "queued");
  }

  function setProgress(p, phase) {
    const pct = Math.round(p * 100);
    $("#ring").style.setProperty("--p", pct);
    $("#pct").textContent = `${pct}%`;
    $("#phase").textContent = PHASES[phase] || phase;
    $("#barFill").style.width = `${pct}%`;
  }

  async function poll(id) {
    const started = Date.now();
    while (Date.now() - started < 12 * 60 * 1000) {
      await new Promise((r) => setTimeout(r, 900));
      try {
        const r = await fetch(`${API}/jobs/${id}`);
        const job = await r.json();
        state.job = job;
        setProgress(job.progress || 0, job.phase || job.status);
        if (job.status === "done") return finish(job);
        if (job.status === "failed") {
          $("#progress").hidden = true;
          $("#emptyPreview").style.display = "";
          setBusy(false);
          toast(`실패: ${job.error || "다시 시도해 주세요"}`);
          return;
        }
      } catch { /* transient */ }
    }
    setBusy(false);
    toast("시간이 오래 걸립니다. 보관함에서 확인하세요.");
  }

  function finish(job) {
    const res = job.result || {};
    const v = $("#video");
    setBusy(false);                       // resets the stage (hides video) first
    $("#progress").hidden = true;
    $("#emptyPreview").style.display = "none";
    v.src = `${res.mp4_url}?t=${Date.now()}`;
    v.hidden = false;
    v.play().catch(() => {});
    $("#resultTitle").textContent = res.title || "완성된 쇼츠";
    $("#resultDesc").textContent =
      `${res.description || ""}\n\n고정 댓글: ${res.pinned_comment || ""}\n` +
      `${(res.hashtags || []).join(" ")}\n\n${res.duration_s ? "길이 " + fmt(res.duration_s) : ""}`;
    $("#downloadBtn").href = res.mp4_url;
    $("#downloadBtn").download = `${job.id}.mp4`;
    $("#phoneMeta").hidden = false;
    $("#makeBtn").disabled = false;
    setProgress(1, "done");
    toast(res.qa_passed ? "완성 · 품질 검사 통과" : "완성 (품질 경고)");
  }

  /* ── clipboard / share ────────────────────────────── */
  async function copy(text, label) {
    try {
      await navigator.clipboard.writeText(text);
      toast(`${label} 복사됨`);
    } catch {
      toast("복사할 수 없습니다");
    }
  }
  $("#copyBtn").onclick = () => copy($("#resultTitle").textContent, "제목");
  $("#copyDescBtn").onclick = () => copy($("#resultDesc").textContent, "설명");
  $("#shareBtn").onclick = async () => {
    const url = $("#video").src;
    try {
      const blob = await (await fetch(url)).blob();
      const file = new File([blob], "shorts.mp4", { type: "video/mp4" });
      if (navigator.canShare && navigator.canShare({ files: [file] })) {
        await navigator.share({ files: [file], title: $("#resultTitle").textContent });
        return;
      }
      await navigator.share({ title: $("#resultTitle").textContent, url });
    } catch { toast("공유를 취소했습니다"); }
  };

  /* ── library / plan ───────────────────────────────── */
  async function loadLibrary() {
    try {
      const r = await fetch(`${API}/library`);
      const data = await r.json();
      state.jobs = data.jobs || [];
    } catch { state.jobs = []; }
    const grid = $("#libraryGrid");
    grid.innerHTML = "";
    state.jobs.forEach((j) => {
      const res = j.result || {};
      const a = document.createElement("a");
      a.className = "card";
      a.href = res.mp4_url || "#";
      a.target = "_blank";
      a.innerHTML = `<img class="shot" src="${res.thumb_url || ""}" alt="" loading="lazy" />
        <div class="body"><h3>${res.title || j.id}</h3>
        <small>${res.duration_s ? fmt(res.duration_s) : ""} · ${(j.created || "").slice(5, 10)}</small></div>`;
      grid.appendChild(a);
    });
    $("#libraryHint").hidden = state.jobs.length > 0;
  }

  async function loadMe() {
    try {
      const me = await (await fetch(`${API}/me`)).json();
      $("#planChip").textContent = me.plan === "free" ? "Free" : me.plan;
      $("#creditCount").textContent = me.credits;
      $("#wmToggle").checked = !!me.watermark;
    } catch {
      const hint = $("#photoHint");
      if (hint) hint.textContent = "데모 모드 — 렌더 API는 Worker 연결 후 동작합니다.";
      toast("데모 UI입니다. 실제 생성은 API 연결이 필요합니다.");
    }
  }

  /* ── install ──────────────────────────────────────── */
  window.addEventListener("beforeinstallprompt", (e) => {
    e.preventDefault();
    state.inst = e;
    $("#installBtn").hidden = false;
  });
  $("#installBtn").addEventListener("click", async () => {
    if (!state.inst) return;
    state.inst.prompt();
    await state.inst.userChoice;
    state.inst = null;
    $("#installBtn").hidden = true;
  });

  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("sw.js").catch(() => {});
  }

  renderThumbs();
  loadMe();

  // deep link: /?job=<id> opens a finished result (shareable, also the Worker's
  // redirect target after a render)
  const jobId = new URLSearchParams(location.search).get("job");
  if (jobId) {
    (async () => {
      try {
        const job = await (await fetch(`${API}/jobs/${jobId}`)).json();
        if (job.status === "done") { state.job = job; finish(job); }
        else { state.job = job; setBusy(true); poll(jobId); }
      } catch { /* ignore */ }
    })();
  }
  const view = new URLSearchParams(location.search).get("view");
  if (view) show(view);
})();
