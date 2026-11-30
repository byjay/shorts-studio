/* Shorts Studio dashboard.
 *
 * Rules this file keeps:
 *   - the admin token lives in sessionStorage only: never written to a
 *     persistent store, a cookie, or a query string. It is sent as
 *     `Authorization: Bearer`;
 *   - every piece of text from the API is written with textContent, never
 *     innerHTML, so a hostile episode title cannot inject markup;
 *   - R2 assets are fetched with the token and shown as blob: URLs, because a
 *     <video src> cannot carry an Authorization header;
 *   - no external request of any kind (the CSP is `default-src 'self'`).
 */
(function () {
  "use strict";

  var TOKEN_KEY = "shorts-studio-token";
  var STATUS_LABEL = {
    draft: "초안", scripted: "대본", review: "검수", approved: "승인",
    queued: "대기", rendering: "렌더중", rendered: "렌더됨", failed: "실패",
    rejected: "반려", published: "게시"
  };
  var KIND_LABEL = {
    still: "실사", capture: "캡처", cap: "캡처", route: "라이브", text: "카드"
  };

  var state = {
    token: "",
    demo: false,
    dash: null,
    episodes: [],
    filter: "all",
    selected: null,
    detail: null,
    presetId: "",
    blobUrls: [],
    timer: null,
    busy: false
  };

  function $(id) { return document.getElementById(id); }

  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function fmtInt(n) {
    var v = Number(n || 0);
    try { return v.toLocaleString("ko-KR"); } catch (e) { return String(v); }
  }

  function fmtBytes(n) {
    var v = Number(n || 0);
    if (v < 1024) return v + " B";
    if (v < 1024 * 1024) return (v / 1024).toFixed(1) + " KB";
    if (v < 1024 * 1024 * 1024) return (v / 1024 / 1024).toFixed(1) + " MB";
    return (v / 1024 / 1024 / 1024).toFixed(2) + " GB";
  }

  function fmtTime(iso) {
    if (!iso) return "–";
    var s = String(iso).replace(" ", "T");
    if (s.length === 16) s += ":00Z";
    else if (s.length === 19) s += "Z";
    var d = new Date(s);
    if (isNaN(d.getTime())) return String(iso);
    var p = function (n) { return (n < 10 ? "0" : "") + n; };
    return p(d.getMonth() + 1) + "-" + p(d.getDate()) + " " + p(d.getHours()) + ":" + p(d.getMinutes());
  }

  function toast(message, bad) {
    var t = $("toast");
    t.textContent = message;
    t.className = "toast is-on" + (bad ? " is-bad" : "");
    window.clearTimeout(toast._t);
    toast._t = window.setTimeout(function () { t.className = "toast"; }, 3600);
  }

  function setConn(kind, label) {
    var c = $("conn");
    c.textContent = label;
    c.className = "pill " + (kind === "on" ? "pill-on" : kind === "bad" ? "pill-bad" : "pill-off");
  }

  function releaseBlobs() {
    for (var i = 0; i < state.blobUrls.length; i += 1) {
      try { URL.revokeObjectURL(state.blobUrls[i]); } catch (e) { /* ignore */ }
    }
    state.blobUrls = [];
  }

  /* ── API ───────────────────────────────────────────────────────────── */

  function api(path, options) {
    var opts = options || {};
    var headers = {};
    if (state.token) headers.Authorization = "Bearer " + state.token;
    if (opts.body !== undefined) headers["Content-Type"] = "application/json";
    return fetch(path, {
      method: opts.method || "GET",
      headers: headers,
      body: opts.body === undefined ? undefined : JSON.stringify(opts.body),
      cache: "no-store"
    }).then(function (res) {
      if (res.status === 401 || res.status === 403) {
        enterDemo();
        throw new Error("unauthorized");
      }
      return res.json().catch(function () { return {}; }).then(function (body) {
        if (!res.ok) {
          var err = new Error(body.message || body.error || ("HTTP " + res.status));
          err.body = body;
          err.status = res.status;
          throw err;
        }
        return body;
      });
    });
  }

  function assetBlobUrl(key) {
    if (!state.token) return Promise.reject(new Error("asset: demo"));
    return fetch("/api/assets/" + key, {
      headers: { Authorization: "Bearer " + state.token },
      cache: "no-store"
    }).then(function (res) {
      if (!res.ok) throw new Error("asset " + res.status);
      return res.blob();
    }).then(function (blob) {
      var url = URL.createObjectURL(blob);
      state.blobUrls.push(url);
      return url;
    });
  }

  /* ── public mode ───────────────────────────────────────────────────── */

  // The dashboard opens for everyone. The Worker's admin endpoints keep their
  // Bearer check, so an operator can still pass ?token=... (kept in memory for
  // the tab); without it the page runs as a public demo instead of a login wall.
  var DEMO = {
    show: { label: "기사클럽" },
    renderer: { dispatch_ready: false },
    totals: {
      reviewing: 3, approved: 1, renders_today: 0, renders: 10, assets: 0,
      qa_pass_rate: 100, qa_checks: 100, incidents_open: 0,
      steps_today: 0, api_failures_today: 0
    },
    budget: {
      neurons: { used: 0, limit: 10000 }, tts_chars: { used: 0, limit: 1000000 },
      day: "2026-11-30", usd_today: 0
    },
    presets: [
      { id: "hook_punch", label: "훅 펀치", accent: "#ff5252", description: "첫 3초 크래시 줌" },
      { id: "clean_typography", label: "실사 타이포", accent: "#ffd640", description: "느린 푸시 + 큰 타이포" },
      { id: "app_demo", label: "앱 데모", accent: "#78dcff", description: "화면 56% + 하단 카피" }
    ],
    incidents: [],
    runs: [
      { source: "render", status: "ok", episode_id: "gisa-01-commute", started_at: "2026-11-30T09:00:00" },
      { source: "qa", status: "ok", episode_id: "gisa-02-d7", started_at: "2026-11-30T09:02:10" }
    ],
    episodes: []
  };
  var DEMO_EPISODES = [
    { id: "gisa-01-commute", title: "출퇴근 20분, 폰만 있으면 됩니다", status: "review",
      preset_id: "hook_punch", scene_count: 5, duration_s: 15.6, render_count: 1 },
    { id: "gisa-03-cbt", title: "실전처럼 풀어봤습니까?", status: "scripted",
      preset_id: "app_demo", scene_count: 5, duration_s: 16.4, render_count: 0 },
    { id: "gisa-04-wrong", title: "틀린 문제, 그냥 넘기셨죠?", status: "approved",
      preset_id: "clean_typography", scene_count: 4, duration_s: 15.8, render_count: 0 }
  ];

  // The dashboard opens for everyone: no login wall. The Worker's admin
  // endpoints keep their Bearer check, so with ?token=... an operator still
  // gets live data; without it the page runs on a small built-in demo set.
  function enterDemo() {
    if (state.demo) return;
    state.demo = true;
    setConn("off", "공개 데모");
    state.dash = DEMO;
    state.episodes = DEMO_EPISODES;
    renderKpis(DEMO);
    renderQueue();
    renderPresets();
    renderBudget(DEMO);
    renderIncidents(DEMO);
    renderLogs();
    var sub = $("brandSub");
    if (sub) sub.textContent = "공개 데모 · 샘플 편성";
    renderPreview();
  }

  function bootToken() {
    var q = "";
    try { q = new URLSearchParams(window.location.search).get("token") || ""; } catch (e) { q = ""; }
    if (q) {
      // operator hand-off: keep it for this tab only, then drop it from the URL
      sessionStorage.setItem(TOKEN_KEY, q);
      try { window.history.replaceState(null, "", window.location.pathname); } catch (e) { /* ignore */ }
    }
    state.token = q || sessionStorage.getItem(TOKEN_KEY) || "";
  }

  /* ── render: KPI ───────────────────────────────────────────────────── */

  function renderKpis(dash) {
    var t = dash.totals || {};
    var b = dash.budget || {};
    $("kpiReview").textContent = fmtInt(t.reviewing);
    $("kpiReviewSub").textContent = "승인 " + fmtInt(t.approved) + " · 초안 포함";
    $("kpiRenders").textContent = fmtInt(t.renders_today);
    $("kpiRendersSub").textContent = "누적 " + fmtInt(t.renders) + "편 · 자산 " + fmtInt(t.assets);

    var neurons = b.neurons || { used: 0, limit: 1 };
    var pct = Math.min(100, Math.round((neurons.used / Math.max(1, neurons.limit)) * 100));
    $("kpiNeurons").textContent = pct + "%";
    $("kpiNeuronsSub").textContent = fmtInt(Math.max(0, neurons.limit - neurons.used)) + " 뉴런 남음";
    var bar = $("barNeurons");
    bar.style.width = pct + "%";
    bar.className = pct > 90 ? "is-bad" : pct > 65 ? "is-warn" : "";

    $("kpiQa").textContent = t.qa_pass_rate === null || t.qa_pass_rate === undefined
      ? "–" : t.qa_pass_rate + "%";
    $("kpiQaSub").textContent = fmtInt(t.qa_checks) + "개 검사 기록";
    $("kpiIncidents").textContent = fmtInt(t.incidents_open);
    $("kpiIncidentsSub").textContent = "오늘 단계 " + fmtInt(t.steps_today) + " · 실패 "
      + fmtInt(t.api_failures_today);

    $("brandSub").textContent = (dash.show && dash.show.label ? dash.show.label : "기사클럽")
      + " · " + (dash.renderer && dash.renderer.dispatch_ready ? "Actions 연결됨" : "Actions 대기");
  }

  /* ── render: queue ─────────────────────────────────────────────────── */

  function tag(status) {
    var s = el("span", "tag tag-" + status, STATUS_LABEL[status] || status);
    return s;
  }

  function filteredEpisodes() {
    var f = state.filter;
    return state.episodes.filter(function (e) {
      if (f === "all") return e.status !== "published" && e.status !== "rejected";
      if (f === "review") return e.status === "review" || e.status === "draft" || e.status === "scripted";
      if (f === "approved") return e.status === "approved" || e.status === "queued" || e.status === "rendering";
      return e.status === f;
    });
  }

  function renderQueue() {
    var list = $("queueList");
    list.textContent = "";
    var items = filteredEpisodes();
    $("queueEmpty").hidden = items.length > 0;
    items.forEach(function (ep, i) {
      var li = el("li");
      var btn = el("button", "ep" + (state.selected === ep.id ? " is-on" : ""));
      btn.type = "button";
      btn.setAttribute("data-id", ep.id);

      btn.appendChild(el("span", "ep-idx", String(i + 1).padStart(2, "0")));
      var main = el("span", "ep-main");
      main.appendChild(el("span", "ep-title", ep.title || ep.id));
      main.appendChild(el("span", "ep-meta",
        (ep.preset_id ? ep.preset_id + " · " : "") + (ep.scene_count || 0) + "씬 · "
        + (ep.duration_s ? Number(ep.duration_s).toFixed(1) + "s" : "–")
        + (ep.render_count ? " · 렌더 " + ep.render_count : "")));
      btn.appendChild(main);

      var side = el("span", "ep-side");
      side.appendChild(tag(ep.status));
      btn.appendChild(side);

      btn.addEventListener("click", function () { selectEpisode(ep.id); });
      li.appendChild(btn);
      list.appendChild(li);
    });
  }

  /* ── render: preview ───────────────────────────────────────────────── */

  function renderPreview() {
    var d = state.detail;
    var video = $("player");
    var poster = $("poster");
    var hint = $("stageHint");
    releaseBlobs();
    video.hidden = true;
    poster.hidden = true;
    hint.hidden = false;

    if (!d || !d.episode) {
      $("previewStatus").className = "pill pill-off";
      $("previewStatus").textContent = "없음";
      $("detailTitle").textContent = "–";
      $("detailMeta").textContent = "–";
      $("sceneList").textContent = "";
      $("btnApprove").disabled = true;
      $("btnReject").disabled = true;
      $("btnRender").disabled = true;
      $("actionNote").textContent = "";
      return;
    }

    var ep = d.episode;
    $("previewStatus").textContent = STATUS_LABEL[ep.status] || ep.status;
    $("previewStatus").className = "pill " + (ep.status === "failed" ? "pill-bad"
      : ep.status === "rendered" || ep.status === "published" ? "pill-on"
        : ep.status === "approved" ? "pill-on" : "pill-warn");
    $("detailTitle").textContent = ep.title || ep.id;
    $("detailMeta").textContent = (ep.preset_id || "프리셋 없음") + " · "
      + (ep.duration_s ? Number(ep.duration_s).toFixed(1) + "초 · " : "")
      + (d.episode.scenes ? d.episode.scenes.length : 0) + "장면"
      + (ep.approved_at ? " · 승인 " + fmtTime(ep.approved_at) : "")
      + (ep.size_bytes ? " · " + fmtBytes(ep.size_bytes) : "");

    var ol = $("sceneList");
    ol.textContent = "";
    (d.episode.scenes || []).forEach(function (sc, i) {
      var li = el("li");
      li.appendChild(el("span", "k", String(i + 1) + " " + (KIND_LABEL[sc.kind] || sc.kind)));
      var body = el("span");
      body.textContent = sc.line || sc.onscreen || sc.asset;
      li.appendChild(body);
      ol.appendChild(li);
    });

    var failed = (d.qa || []).filter(function (c) { return !c.passed; });
    if (failed.length) {
      var failLine = el("li");
      failLine.appendChild(el("span", "k", "QA"));
      failLine.appendChild(el("span", "", failed.map(function (c) {
        return c.check + "=" + String(c.observed);
      }).join(", ")));
      ol.appendChild(failLine);
    }

    var canApprove = ep.status === "draft" || ep.status === "scripted" || ep.status === "review"
      || ep.status === "failed";
    var canRender = ep.status === "approved" || ep.status === "rendered" || ep.status === "failed";
    $("btnApprove").disabled = !canApprove;
    $("btnReject").disabled = !canApprove;
    $("btnRender").disabled = !canRender;
    $("actionNote").textContent = canRender
      ? "렌더는 GitHub Actions 로 넘어갑니다. 결과는 /api/jobs/report 로 돌아옵니다."
      : "승인하면 렌더 요청 버튼이 열립니다.";

    if (ep.r2_key) {
      hint.textContent = "영상 불러오는 중…";
      hint.hidden = false;
      assetBlobUrl(ep.r2_key).then(function (url) {
        if (!state.detail || state.detail.episode.id !== ep.id) return;
        video.src = url;
        video.hidden = false;
        hint.hidden = true;
      }).catch(function (err) {
        hint.textContent = state.demo
          ? "데모 에피소드 · 실제 영상은 Worker 연결 후 표시됩니다"
          : "영상을 불러오지 못했습니다 (" + err.message + ")";
      });
    } else {
      hint.textContent = "아직 렌더된 영상이 없습니다 — 승인 후 렌더를 요청하세요.";
    }
  }

  /* ── render: presets, budget, incidents, logs ──────────────────────── */

  function renderPresets() {
    var wrap = $("presetList");
    wrap.textContent = "";
    var presets = (state.dash && state.dash.presets) || [];
    if (!state.presetId && presets.length) state.presetId = presets[0].id;
    presets.forEach(function (p) {
      var btn = el("button", "preset" + (state.presetId === p.id ? " is-on" : ""));
      btn.type = "button";
      var name = el("span", "preset-name", p.label);
      var sw = el("span", "swatch");
      sw.style.background = p.accent || "#fff";
      btn.appendChild(name);
      btn.appendChild(sw);
      btn.appendChild(el("span", "preset-desc", p.description || ""));
      btn.addEventListener("click", function () {
        state.presetId = p.id;
        renderPresets();
      });
      wrap.appendChild(btn);
    });
  }

  function renderBudget(dash) {
    var b = dash.budget || {};
    var neurons = b.neurons || { used: 0, limit: 1 };
    var tts = b.tts_chars || { used: 0, limit: 1 };
    $("meterNeurons").textContent = fmtInt(neurons.used) + " / " + fmtInt(neurons.limit);
    $("meterTts").textContent = fmtInt(tts.used) + " / " + fmtInt(tts.limit);
    var np = Math.min(100, Math.round((neurons.used / Math.max(1, neurons.limit)) * 100));
    var tp = Math.min(100, Math.round((tts.used / Math.max(1, tts.limit)) * 100));
    var bn = $("barMeterNeurons");
    var bt = $("barMeterTts");
    bn.style.width = np + "%";
    bn.className = np > 90 ? "is-bad" : np > 65 ? "is-warn" : "";
    bt.style.width = tp + "%";
    bt.className = tp > 90 ? "is-bad" : tp > 65 ? "is-warn" : "";
    $("budgetNote").textContent = b.day ? (b.day + " (UTC) · 오늘 비용 $" + Number(b.usd_today || 0).toFixed(4)) : "–";
  }

  function renderIncidents(dash) {
    var list = $("incidentList");
    list.textContent = "";
    var items = dash.incidents || [];
    $("incidentEmpty").hidden = items.length > 0;
    items.forEach(function (inc) {
      var li = el("li");
      li.appendChild(el("div", "", inc.code + " · " + inc.message));
      li.appendChild(el("div", "inc-meta", fmtTime(inc.created_at) + " · " + inc.severity));
      var btn = el("button", "btn btn-ghost", "해결됨");
      btn.type = "button";
      btn.addEventListener("click", function () {
        api("/api/incidents/" + inc.id + "/resolve", { method: "POST", body: {} })
          .then(function () { toast("알림을 닫았습니다."); refresh(); })
          .catch(function (e) { toast(e.message, true); });
      });
      li.appendChild(btn);
      list.appendChild(li);
    });
  }

  function renderLogs() {
    var list = $("logList");
    list.textContent = "";
    var items = (state.dash && state.dash.runs) || [];
    items.slice(0, 6).forEach(function (r) {
      var li = el("li");
      li.appendChild(el("span", "agent", r.source || "run"));
      li.appendChild(el("span", r.status === "failed" ? "fail" : "",
        (r.episode_id || r.purpose) + " · " + r.status + " · " + fmtTime(r.started_at)));
      list.appendChild(li);
    });
    if (!items.length) list.appendChild(el("li", "", "기록 없음"));
  }

  /* ── data flows ────────────────────────────────────────────────────── */

  function refresh() {
    return Promise.all([
      api("/api/dashboard"),
      api("/api/episodes?limit=60")
    ]).then(function (res) {
      state.dash = res[0];
      state.episodes = res[1].episodes || [];
      setConn("on", "API 연결됨");
      renderKpis(state.dash);
      renderQueue();
      renderPresets();
      renderBudget(state.dash);
      renderIncidents(state.dash);
      renderLogs();
      if (state.selected && !state.detail) selectEpisode(state.selected);
    }).catch(function (err) {
      if (err.message === "unauthorized" || !state.token) {
        enterDemo();
        renderPreview();
        return;
      }
      setConn("bad", "API 오류");
    });
  }

  function demoDetail(ep) {
    return {
      episode: Object.assign({}, ep, {
        scenes: [
          { kind: "still", line: "출퇴근 이십 분이면 충분합니다" },
          { kind: "capture", line: "보기만 눌러도 바로 채점됩니다", asset: "assets/shots/08_cbt_timer.png" },
          { kind: "still", line: "오답만 다시 풀 수 있습니다" },
          { kind: "still", line: "오늘 십 문항부터 시작하세요" }
        ]
      }),
      qa: [], renders: []
    };
  }

  function selectEpisode(id) {
    state.selected = id;
    renderQueue();
    if (state.demo) {
      var found = null;
      for (var i = 0; i < DEMO_EPISODES.length; i += 1) {
        if (DEMO_EPISODES[i].id === id) found = DEMO_EPISODES[i];
      }
      state.detail = found ? demoDetail(found) : null;
      renderPreview();
      return Promise.resolve();
    }
    return api("/api/episodes/" + encodeURIComponent(id)).then(function (d) {
      state.detail = d;
      renderPreview();
    }).catch(function (err) {
      if (err.message !== "unauthorized") toast("에피소드를 열 수 없습니다: " + err.message, true);
    });
  }

  function withBusy(button, label, work) {
    if (state.busy) return;
    state.busy = true;
    var old = button.textContent;
    button.disabled = true;
    button.textContent = label;
    work().catch(function (err) {
      if (err.message !== "unauthorized") toast(err.message, true);
    }).then(function () {
      state.busy = false;
      button.disabled = false;
      button.textContent = old;
    });
  }

  function actApprove() {
    var ep = state.detail && state.detail.episode;
    if (!ep) return;
    withBusy($("btnApprove"), "승인 중…", function () {
      return api("/api/episodes/" + encodeURIComponent(ep.id) + "/approve",
        { method: "POST", body: { by: "dashboard" } }).then(function () {
          toast("승인했습니다 — 이제 렌더를 요청할 수 있습니다.");
          return selectEpisode(ep.id).then(refresh);
        });
    });
  }

  function actReject() {
    var ep = state.detail && state.detail.episode;
    if (!ep) return;
    var reason = window.prompt("반려 사유 (선택)");
    if (reason === null) return;
    withBusy($("btnReject"), "반려 중…", function () {
      return api("/api/episodes/" + encodeURIComponent(ep.id) + "/reject",
        { method: "POST", body: { reason: reason } }).then(function () {
          toast("반려했습니다.");
          return selectEpisode(ep.id).then(refresh);
        });
    });
  }

  function actRender() {
    var ep = state.detail && state.detail.episode;
    if (!ep) return;
    withBusy($("btnRender"), "요청 중…", function () {
      return api("/api/jobs/dispatch", { method: "POST", body: { episode_id: ep.id } })
        .then(function (res) {
          if (res.dispatched) toast("GitHub Actions 로 렌더를 넘겼습니다.");
          else toast(res.note || "대기열에 넣었습니다 (Actions 미연결).", true);
          return selectEpisode(ep.id).then(refresh);
        });
    });
  }

  function actCreate() {
    var topic = $("topicInput").value.trim();
    if (topic.length < 2) { toast("주제를 2자 이상 입력하세요.", true); return; }
    var count = Number($("countSelect").value) || 1;
    withBusy($("btnCreate"), "만드는 중…", function () {
      return api("/api/episodes", {
        method: "POST",
        body: { preset_id: state.presetId, topic: topic, count: count }
      }).then(function (res) {
        $("topicInput").value = "";
        toast(res.episodes.length + "편 초안을 만들었습니다.");
        return refresh().then(function () {
          if (res.episodes.length) return selectEpisode(res.episodes[0].id);
        });
      });
    });
  }

  function actImage() {
    var prompt = $("imagePrompt").value.trim();
    if (prompt.length < 3) { toast("프롬프트를 3자 이상 입력하세요.", true); return; }
    var size = ($("imageSize").value || "768x1344").split("x");
    var steps = Number($("imageSteps").value) || 4;
    withBusy($("btnImage"), "그리는 중…", function () {
      return api("/api/images/generate", {
        method: "POST",
        body: { prompt: prompt, width: Number(size[0]), height: Number(size[1]), steps: steps }
      }).then(function (res) {
        return assetBlobUrl(res.key).then(function (url) {
          var img = $("imageResult");
          if (img.dataset.url) { try { URL.revokeObjectURL(img.dataset.url); } catch (e) { /* */ } }
          img.src = url;
          img.dataset.url = url;
          img.hidden = false;
          $("imageNote").textContent = "R2 " + res.key + " · " + res.neurons + " 뉴런 ("
            + fmtInt(res.budget.used) + "/" + fmtInt(res.budget.limit) + ")";
          toast("이미지를 생성했습니다.");
          return refresh();
        });
      });
    });
  }

  /* ── wire up ───────────────────────────────────────────────────────── */

  function bind() {
    var swap = $("btnPhoto");
    if (swap) swap.addEventListener("click", function () { window.location.href = "/photo/"; });

    $("filters").addEventListener("click", function (e) {
      var btn = e.target.closest ? e.target.closest(".seg-btn") : null;
      if (!btn) return;
      state.filter = btn.getAttribute("data-filter");
      var all = document.querySelectorAll(".seg-btn");
      for (var i = 0; i < all.length; i += 1) all[i].classList.remove("is-on");
      btn.classList.add("is-on");
      renderQueue();
    });

    $("btnApprove").addEventListener("click", actApprove);
    $("btnReject").addEventListener("click", actReject);
    $("btnRender").addEventListener("click", actRender);
    $("btnCreate").addEventListener("click", actCreate);
    $("btnImage").addEventListener("click", actImage);

    document.addEventListener("visibilitychange", function () {
      if (document.visibilityState === "visible") refresh();
    });
  }

  function boot() {
    bind();
    bootToken();
    setConn("idle", "연결 확인 중");
    renderPreview();
    refresh().then(function () {
      if (state.demo) return;
      window.clearInterval(state.timer);
      state.timer = window.setInterval(function () {
        if (document.visibilityState === "visible") refresh();
      }, 20000);
    });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot);
  } else {
    boot();
  }
}());
