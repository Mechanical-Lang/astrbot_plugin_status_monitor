// 状态监控 · 插件可视化页面
// 与后端通信走 AstrBot 的 bridge：window.AstrBotPluginPage
//   bridge.ready()               取上下文
//   bridge.apiGet(端点, 参数)     GET  /api/v1/plugins/extensions/<插件>/<端点>
//   bridge.apiPost(端点, 正文)    POST 同上

const bridge = window.AstrBotPluginPage;
const $ = (id) => document.getElementById(id);

let timer = null;
let pendingSkip = new Set();   // 页面上勾选的（未保存前）
let dirty = false;

const TIER_NAME = { 1: "①前台状态", 2: "②媒体-播放中", 3: "③媒体-暂停", 4: "④显示器亮起" };

function esc(s) {
  return String(s == null ? "" : s).replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

function held(sec) {
  if (sec == null) return "";
  const m = Math.floor(sec / 60);
  return m >= 60 ? `${Math.floor(m / 60)} 小时 ${m % 60} 分` : `${m} 分 ${sec % 60} 秒`;
}

async function load() {
  try {
    const data = await bridge.apiGet("overview");
    render(data);
  } catch (e) {
    $("conn").textContent = "读取失败：" + (e && e.message ? e.message : e);
    $("conn").className = "badge offline";
  }
}

function render(d) {
  $("version").textContent = "v" + (d.version || "?");

  const conn = $("conn");
  if (d.online) {
    conn.textContent = "游戏端在线（" + (d.last_contact_age ?? "?") + "s 前）";
    conn.className = "badge online";
  } else {
    conn.textContent = d.last_contact_age == null ? "从未连上" : "离线 " + d.last_contact_age + "s";
    conn.className = "badge offline";
  }

  // ---- 当前事实（游戏端原始） ----
  const fg = d.foreground || {};
  const cfg = d.config || {};
  const winLabel = { fullscreen: "全屏", maximized: "最大化", windowed: "窗口" }[fg.window] || fg.window || "—";
  $("facts").innerHTML = [
    ["前台进程（原始）", esc(fg.proc || "(无)")],
    ["窗口状态", esc(winLabel)],
    ["窗口标题", esc(fg.title || "(空)")],
    ["显示器", esc(d.display_state || "?")],
    ["空闲", (d.input_idle_sec ?? "?") + " 秒"],
    ["手动锁定", d.manual_lock ? "🔒 " + esc(d.manual_lock) : "未锁定"],
    ["拉取间隔", (cfg.fetch_interval ?? "?") + " 秒"],
    ["地址", esc(cfg.game_pc_url || "(未配置)")],
  ].map(([k, v]) => `<div class="fact"><span class="k">${k}</span><span class="v">${v}</span></div>`).join("");

  // ---- 当前状态 + 起点（页面主角） ----
  const st = d.fg_state || {};
  const rows = [];
  if (st.proc) {
    rows.push(`<div class="row on">
      <span class="tier">前台</span>
      <span class="txt">${esc(st.proc)}${st.title ? "：" + esc(st.title) : ""}${
        st.window === "fullscreen" ? "（全屏）" : st.window === "maximized" ? "（最大化）" : ""}
        · 自 ${esc(st.since_hhmm || "?")} 起（已 ${held(st.held_sec)}）</span>
      <span class="mark">会注入</span></div>`);
  } else {
    rows.push(`<div class="hint">（当前没有可报的前台：要么没在跑，要么落在跳过名单里）</div>`);
  }
  (d.media_state || []).forEach((m) => {
    rows.push(`<div class="row on">
      <span class="tier">媒体</span>
      <span class="txt">${esc(m.key)} · 自 ${esc(m.since_hhmm)} 起（已 ${held(m.held_sec)}）</span>
      <span class="mark">会注入</span></div>`);
  });
  $("state").innerHTML = rows.join("");

  // ---- 注入预览 ----
  $("preview").textContent = d.preview || "(这一轮没有要注入的内容)";
  $("preview-meta").textContent =
    `单条上限 ${cfg.max_item_chars} 字｜整段上限 ${cfg.max_total_chars} 字｜每轮最多 ${cfg.max_events} 条`;
  const refresh = cfg.inject_refresh_min;
  const lastAge = d.last_inject_age == null ? "还没有注入过" : `${Math.round(d.last_inject_age)} 秒前`;
  $("inject-meta").textContent =
    `注入刷新时间 ${refresh === 0 ? "0（相同内容永不重复）" : refresh + " 分钟"}` +
    `｜上次注入 ${lastAge}` + (d.force_next ? "｜下一轮强制注入（刚启动 / 失联恢复 / 亮屏）" : "");

  // ---- 候选 ----
  const cands = d.candidates || [];
  if (!cands.length) {
    $("candidates").innerHTML = `<div class="hint">（没有候选）</div>`;
  } else {
    const picked = new Set((d.preview || "").split("\n").map((l) => l.replace(/^【状态】/, "")));
    $("candidates").innerHTML = cands.map((c) => {
      const on = picked.has(c.text.length > (cfg.max_item_chars || 80) ? c.text.slice(0, (cfg.max_item_chars || 80) - 1) + "…" : c.text);
      return `<div class="row ${on ? "on" : ""}">
        <span class="tier">${TIER_NAME[c.tier] || c.tier}</span>
        <span class="txt">${esc(c.text)}</span>
        <span class="mark">${on ? "✅ 选中" : "落选"}</span>
      </div>`;
    }).join("");
  }

  // ---- 白名单（v4.1.0） ----
  const wl = d.whitelist || [];
  $("wl-warn").classList.toggle("hidden", wl.length > 0);
  const la = d.last_access || null;
  $("whitelist").innerHTML = [
    ["名单", wl.length ? esc(wl.join("　")) : "(空 → 不限制，谁都能注入)"],
    ["最近一次判定", la
      ? (la.allowed ? "✅ 放行" : "🚫 挡下") + `（${esc(la.reason || "")}）`
        + `｜QQ ${esc(la.sender_id || "—")}｜UMO ${esc(la.umo || "—")}`
      : "(还没判定过)"],
  ].map(([k, v]) => `<div class="fact"><span class="k">${k}</span><span class="v">${v}</span></div>`).join("");

  // ---- 跳过名单 ----
  const active = new Set(d.skip || []);
  $("skip-current").textContent = active.size ? Array.from(active).join("　") : "(空)";

  const seen = d.seen || [];
  if (!dirty) pendingSkip = new Set(active);
  $("skip-list").innerHTML = seen.length
    ? seen.map((r) => {
        const checked = pendingSkip.has(r.proc) || Array.from(pendingSkip).some((k) => k && r.title && r.title.includes(k)) ? "checked" : "";
        return `<label class="skip-row">
          <input type="checkbox" data-proc="${esc(r.proc)}" ${checked} />
          <span class="p">${esc(r.proc)}</span>
          <span class="t">${esc((r.title || "").slice(0, 60))}</span>
          <span class="c">${r.count}×</span>
        </label>`;
      }).join("")
    : `<div class="hint">（还没读到窗口，等游戏端有数据后这里会列出来）</div>`;

  $("skip-list").querySelectorAll("input[type=checkbox]").forEach((el) => {
    el.addEventListener("change", () => {
      const p = el.getAttribute("data-proc");
      if (el.checked) pendingSkip.add(p);
      else pendingSkip.delete(p);
      dirty = true;
      $("skip-status").textContent = "有未保存的改动";
    });
  });

  // ---- 媒体（游戏端原始） ----
  const media = d.media || [];
  $("media").innerHTML = media.length
    ? media.map((m) => `<div class="row ${m.status === "Playing" ? "on" : ""}">
        <span class="tier">${esc(m.status)}</span>
        <span class="txt">${esc(m.app)} — ${esc(m.title)}${m.artist ? " / " + esc(m.artist) : ""}</span>
      </div>`).join("")
    : `<div class="hint">（无媒体会话）</div>`;

  // ---- 游戏端健康 ----
  const g = d.game || {};
  const age = g.collect_age_sec;
  $("game").innerHTML = [
    ["游戏端版本", esc(g.app_version || "（老版本：没有这些字段）")],
    ["数据年龄", age == null ? "—" : `${age} 秒` + (g.collect_stalled ? "  ⚠️ 采集卡死/自愈中" : "")],
    ["采集间隔", g.check_interval == null ? "—" : g.check_interval + " 秒"],
    ["自愈次数", (g.collector_recoveries ?? "—") + "（重启进程 " + (g.process_restarts ?? "—") + " 次）"],
    ["媒体", `年龄 ${g.media_age_sec ?? "—"}s｜超时 ${g.media_timeouts ?? "—"}｜管理器超时 ${g.media_mgr_timeouts ?? "—"}｜属性超时 ${g.media_prop_timeouts ?? "—"}`],
    ["媒体缓存", g.manager_cached == null ? "—" : (g.manager_cached ? "已缓存 ✅" : "未缓存") + (g.media_error ? "｜最近错误: " + esc(g.media_error) : "")],
  ].map(([k, v]) => `<div class="fact"><span class="k">${k}</span><span class="v">${v}</span></div>`).join("");
}

async function saveSkip() {
  const list = Array.from(pendingSkip).filter((x) => x && x.trim());
  $("skip-status").textContent = "保存中…";
  try {
    const r = await bridge.apiPost("skip", { skip: list });
    if (r && r.saved) {
      dirty = false;
      $("skip-status").textContent = "已保存 ✓";
      await load();
    } else {
      $("skip-status").textContent = "保存失败：" + JSON.stringify(r);
    }
  } catch (e) {
    $("skip-status").textContent = "保存失败：" + (e && e.message ? e.message : e);
  }
}

function setAuto(on) {
  if (timer) { clearInterval(timer); timer = null; }
  if (on) timer = setInterval(load, 5000);
}

async function main() {
  if (!bridge) {
    $("conn").textContent = "bridge 未注入（页面可能不是通过 AstrBot 打开的）";
    return;
  }
  await bridge.ready();

  $("refresh").addEventListener("click", async () => {
    $("refresh").disabled = true;
    try { await bridge.apiPost("refresh", {}); } catch (e) { /* 忽略 */ }
    await load();
    $("refresh").disabled = false;
  });

  $("skip-save").addEventListener("click", saveSkip);

  $("skip-add").addEventListener("click", () => {
    const v = $("skip-input").value.trim();
    if (!v) return;
    pendingSkip.add(v);
    $("skip-input").value = "";
    dirty = true;
    $("skip-status").textContent = "有未保存的改动";
    $("skip-list").insertAdjacentHTML("afterbegin",
      `<label class="skip-row"><input type="checkbox" checked disabled /><span class="p">${esc(v)}</span><span class="t">（自定义关键词）</span></label>`);
  });

  $("auto").addEventListener("change", (e) => setAuto(e.target.checked));

  await load();
  setAuto(true);
}

main();
