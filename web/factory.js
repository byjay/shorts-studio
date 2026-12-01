/* 무한 생산 관제 — 같은 Worker 의 /api/factory/* 를 토큰으로 호출한다. */
(function () {
  var tokenKey = "ss_admin_token";
  var $ = function (id) { return document.getElementById(id); };

  function token() { return localStorage.getItem(tokenKey) || ""; }

  function call(path, opts) {
    var o = opts || {};
    var headers = { Authorization: "Bearer " + token() };
    if (o.body) headers["Content-Type"] = "application/json";
    return fetch(path, { method: o.method || "GET", headers: headers, body: o.body })
      .then(function (res) {
        return res.json().then(function (data) { return { status: res.status, data: data }; });
      });
  }

  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }

  function kpi(label, value, note) {
    return '<div class="kpi"><span class="kpi-label">' + esc(label) + '</span>' +
      '<strong>' + esc(value) + "</strong>" +
      (note ? '<span class="kpi-note">' + esc(note) + "</span>" : "") + "</div>";
  }

  function render(d) {
    $("statusPanel").hidden = false;
    $("settingsPanel").hidden = false;
    $("recentPanel").hidden = false;
    var t = d.today || {};
    var tot = d.totals || {};
    $("kpis").innerHTML =
      kpi("오늘 글", t.posts || 0) + kpi("오늘 쇼츠", t.shorts || 0) +
      kpi("오늘 링크", t.links || 0) + kpi("오늘 틱", t.ticks || 0) +
      kpi("누적 글", tot.blog || 0) + kpi("누적 쇼츠", tot.short || 0) +
      kpi("누적 링크", tot.link || 0) +
      kpi("상품", (d.products && d.products.n) || 0, "미사용 " + ((d.products && d.products.unused) || 0));
    var last = (d.last_runs && d.last_runs[0]) || null;
    $("meta").textContent = "크론 " + (d.cron || "-") + " · 생산 " +
      (d.settings && d.settings.enabled === "1" ? "켜짐" : "꺼짐") +
      " · 마지막 틱 " + (last ? last.tick_at : "없음") +
      " · J-Hub 연결 " + (d.hub && d.hub.bound ? "OK" : "없음") + " · 지금 " + d.at;

    var f = $("settings");
    var s = d.settings || {};
    ["enabled", "per_tick_posts", "per_tick_shorts", "per_tick_links", "category",
     "min_conversion_fit", "queue_hub", "dispatch_github", "max_products_per_day"].forEach(function (k) {
      if (f.elements[k] && s[k] !== undefined) f.elements[k].value = s[k];
    });

    $("recent").innerHTML = (d.recent || []).map(function (r) {
      return "<li><span class='tag'>" + esc(r.kind) + "</span> " + esc(r.title) +
        ' <a href="' + esc(r.short_url) + '" target="_blank" rel="noopener">' + esc(r.short_url) + "</a>" +
        " <small>" + esc(r.created_at) + "</small></li>";
    }).join("") || "<li class='empty'>아직 없음</li>";

    $("runs").innerHTML = (d.last_runs || []).map(function (r) {
      return "<li>" + esc(r.tick_at) + " · <span class='tag'>" + esc(r.trigger) + "</span> " +
        "글 " + esc(r.posts) + " · 쇼츠 " + esc(r.shorts) + " · 링크 " + esc(r.links) +
        " · " + esc(r.ms) + "ms</li>";
    }).join("") || "<li class='empty'>아직 없음</li>";
  }

  function load() {
    return call("/api/factory/status").then(function (res) {
      if (res.status === 401 || res.status === 503) throw new Error("토큰이 맞지 않습니다(" + res.status + ")");
      if (!res.data || !res.data.ok) throw new Error((res.data && res.data.error) || "상태를 읽지 못했습니다");
      render(res.data);
      $("authPanel").hidden = true;
    });
  }

  function showErr(msg) {
    var el = $("authErr");
    el.hidden = false;
    el.textContent = msg;
  }

  $("saveToken").addEventListener("click", function () {
    localStorage.setItem(tokenKey, $("token").value.trim());
    $("authErr").hidden = true;
    load().catch(function (e) { showErr(e.message); });
  });

  $("settings").addEventListener("submit", function (ev) {
    ev.preventDefault();
    var f = ev.target;
    var body = {};
    ["enabled", "per_tick_posts", "per_tick_shorts", "per_tick_links", "category",
     "min_conversion_fit", "queue_hub", "dispatch_github", "max_products_per_day"].forEach(function (k) {
      body[k] = f.elements[k].value;
    });
    call("/api/factory/settings", { method: "POST", body: JSON.stringify(body) })
      .then(function (res) {
        if (res.status !== 200) throw new Error((res.data && res.data.error) || "저장 실패");
        $("saveMsg").hidden = false;
        $("saveMsg").textContent = "저장됨: " + new Date().toLocaleTimeString("ko-KR");
        return load();
      }).catch(function (e) { showErr(e.message); });
  });

  $("tickNow").addEventListener("click", function () {
    $("saveMsg").hidden = false;
    $("saveMsg").textContent = "생산 중…";
    call("/api/factory/tick", { method: "POST", body: "{}" }).then(function (res) {
      $("saveMsg").textContent = res.data && res.data.ok
        ? "생산 완료: 글 " + res.data.created.posts + " · 쇼츠 " + res.data.created.shorts +
          " · 링크 " + res.data.created.links + " (J-Hub " + res.data.created.hub_links + ")"
        : "실패: " + ((res.data && (res.data.error || res.data.skipped)) || res.status);
      return load();
    }).catch(function (e) { showErr(e.message); });
  });

  if (token()) load().catch(function () { $("authPanel").hidden = false; });
  else $("authPanel").hidden = false;
})();
