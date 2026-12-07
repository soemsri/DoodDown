let currentRecords = [];
let selectedRecordId = null;
let isPaused = false;

// Theme Engine: Instagram (new) & Cosmic (original preserved!)
function setTheme(theme, persist = true) {
  const isIg = theme === 'instagram';
  document.body.classList.toggle('theme-instagram', isIg);
  const btnIg = document.getElementById('btn-theme-ig');
  const btnCo = document.getElementById('btn-theme-cosmic');
  if (btnIg) btnIg.classList.toggle('active', isIg);
  if (btnCo) btnCo.classList.toggle('active', !isIg);
  const q = isIg ? '?theme=instagram' : '?theme=cosmic';
  const lh = document.getElementById('link-handbook');
  const ls = document.getElementById('link-slides');
  if (lh) lh.href = `/docs-files/course_handbook.html${q}`;
  if (ls) ls.href = `/docs-files/training_slides.html${q}`;
  if (persist) {
    try { localStorage.setItem('dooddown_theme', theme); } catch {}
    showToast(isIg ? '📸 สลับเป็น Instagram Theme แล้ว!' : '✦ สลับกลับเป็น Cosmic Theme เดิมแล้ว!');
  }
}

(function initTheme() {
  const params = new URLSearchParams(window.location.search);
  const fromUrl = params.get('theme');
  let saved = null;
  try { saved = localStorage.getItem('dooddown_theme'); } catch {}
  const chosen = (fromUrl === 'cosmic' || fromUrl === 'instagram')
    ? fromUrl
    : (saved === 'cosmic' || saved === 'instagram') ? saved : 'instagram';
  setTheme(chosen, false);
})();

function showToast(msg) {
  const el = document.getElementById('toast');
  el.textContent = msg;
  el.style.display = 'block';
  clearTimeout(window.__toastTimer);
  window.__toastTimer = setTimeout(() => { el.style.display = 'none'; }, 3500);
}

function escapeHtml(str) {
  return String(str ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

async function api(path, options = {}) {
  const resp = await fetch(path, {
    headers: { 'Content-Type': 'application/json', ...(options.headers || {}) },
    ...options,
  });
  if (!resp.ok) {
    const txt = await resp.text();
    throw new Error(`HTTP ${resp.status}: ${txt.slice(0, 180)}`);
  }
  return resp.json();
}

// Tabs
document.querySelectorAll('.tab-btn').forEach(btn => {
  btn.addEventListener('click', () => {
    document.querySelectorAll('.tab-btn').forEach(b => b.classList.remove('active'));
    document.querySelectorAll('.tab-panel').forEach(p => p.classList.remove('active'));
    btn.classList.add('active');
    const target = btn.dataset.tab;
    document.getElementById(`tab-${target}`).classList.add('active');
    if (target === 'proxies') loadProxies();
    if (target === 'records') loadRecords();
    if (target === 'lineage') loadLineage();
  });
});

// Worker controls
const slider = document.getElementById('worker-scale-slider');
const scaleVal = document.getElementById('worker-scale-val');
slider.addEventListener('input', () => { scaleVal.textContent = slider.value; });
slider.addEventListener('change', async () => {
  try {
    const res = await api('/api/workers/scale', { method: 'POST', body: JSON.stringify({ count: Number(slider.value) }) });
    showToast(`ปรับจำนวน Crawler Workers เป็น ${res.worker_count} ตัวแล้ว`);
    refreshOverview();
  } catch (e) { showToast(`Error: ${e.message}`); }
});

document.getElementById('global-noise-select').addEventListener('change', async (e) => {
  try {
    const res = await api('/api/rate-limiter/profile', { method: 'POST', body: JSON.stringify({ profile: e.target.value }) });
    showToast(`เปลี่ยน Noise Profile เป็น ${res.label_th}`);
    refreshOverview();
  } catch (err) { showToast(`Error: ${err.message}`); }
});

document.getElementById('btn-pause-resume').addEventListener('click', async () => {
  try {
    if (isPaused) {
      await api('/api/workers/resume', { method: 'POST' });
      showToast('เริ่มทำงานต่อ (Resumed)');
    } else {
      await api('/api/workers/pause', { method: 'POST' });
      showToast('หยุดพักชั่วคราว (Paused)');
    }
    refreshOverview();
  } catch (e) { showToast(`Error: ${e.message}`); }
});

document.getElementById('btn-stop').addEventListener('click', async () => {
  try {
    const res = await api('/api/workers/stop', { method: 'POST' });
    showToast(`Stop & Drain สำเร็จ — ยกเลิกงานค้าง ${res.cancelled} รายการ`);
    refreshOverview();
  } catch (e) { showToast(`Error: ${e.message}`); }
});

document.getElementById('btn-repair').addEventListener('click', async () => {
  try {
    const res = await api('/api/jobs/repair-failed', { method: 'POST' });
    showToast(`Repair Failed: นำงานกลับมาเข้าคิว ${res.repaired} รายการ`);
    refreshOverview();
  } catch (e) { showToast(`Error: ${e.message}`); }
});

// Custom crawl form
document.getElementById('custom-crawl-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  const urls = document.getElementById('crawl-urls').value.split(/\r?\n/).map(s => s.trim()).filter(Boolean);
  if (!urls.length) return showToast('กรุณาระบุอย่างน้อย 1 URL');
  const payload = {
    name: document.getElementById('crawl-name').value.trim() || 'Custom Mission',
    urls,
    job_kind: document.getElementById('crawl-kind').value,
    queue_name: document.getElementById('crawl-queue').value,
    use_proxy: document.getElementById('crawl-use-proxy').checked,
    noise_profile: document.getElementById('crawl-noise').value,
    robots_policy: document.getElementById('crawl-robots').value,
    follow_pagination: document.getElementById('crawl-pagination').checked,
    css_selector: document.getElementById('crawl-css').value.trim() || null,
  };
  try {
    const res = await api('/api/crawl', { method: 'POST', body: JSON.stringify(payload) });
    showToast(`ปล่อยภารกิจสำเร็จ! เข้าคิว ${res.enqueued} งาน`);
    refreshOverview();
  } catch (err) { showToast(`Error: ${err.message}`); }
});

async function runScenario(scenario) {
  try {
    const res = await api('/api/workshop/scenario', { method: 'POST', body: JSON.stringify({ scenario }) });
    showToast(`เริ่มภารกิจ: ${res.run.name}`);
    refreshOverview();
  } catch (err) { showToast(`Error: ${err.message}`); }
}

function renderOverview(data) {
  isPaused = data.paused;
  const pauseBtn = document.getElementById('btn-pause-resume');
  pauseBtn.textContent = isPaused ? '▶ Resume' : '⏸ Pause';
  pauseBtn.className = isPaused ? 'btn btn-success' : 'btn btn-warn';

  // Workers KPI
  const workers = data.workers || [];
  const busyCount = workers.filter(w => w.status === 'busy').length;
  document.getElementById('kpi-workers').textContent = `${workers.length} Online`;
  document.getElementById('kpi-workers-sub').textContent = isPaused ? 'สถานะ: พักชั่วคราว (Paused)' : `กำลังทำงาน ${busyCount} | ว่าง ${workers.length - busyCount}`;
  if (workers.length && document.activeElement !== slider) {
    slider.value = workers.length;
    scaleVal.textContent = workers.length;
  }

  // Queue KPI
  const q = data.queue || {};
  document.getElementById('kpi-queue').textContent = `${q.queued || 0} / ${q.running || 0} / ${q.deferred || 0}`;
  document.getElementById('kpi-queue-sub').textContent = `สำเร็จ ${q.succeeded || 0} • พลาด ${q.failed || 0} • บล็อก ${q.blocked || 0}`;
  document.getElementById('kpi-rate').textContent = `${q.success_rate_pct ?? 100}%`;
  document.getElementById('kpi-records').textContent = q.records_total || 0;

  // Proxy KPI
  const ps = data.proxy_stats || {};
  document.getElementById('kpi-proxies').textContent = `${ps.active || 0} / ${ps.total || 0}`;
  document.getElementById('kpi-proxies-sub').textContent = `Real: ${ps.active_real || 0} • Sandbox: ${ps.active_sandbox || 0} • Avg ${ps.avg_latency_ms ?? '-'}ms`;
  const diagBadge = document.getElementById('proxy-diagram-live-badge');
  if (diagBadge) {
    diagBadge.textContent = `Active: ${ps.active || 0} | Quarantined: ${ps.quarantined || 0} | Avg ${ps.avg_latency_ms ?? '-'}ms`;
  }

  // Sandbox Rate Limit KPI
  const sb = data.sandbox_stats || {};
  document.getElementById('kpi-sandbox').textContent = `${sb.rate_limit_200 || 0} OK / ${sb.rate_limit_429 || 0} 429`;
  const distinctIps = Object.keys(sb.exit_ip_counts || {}).length;
  document.getElementById('kpi-sandbox-sub').textContent = `เห็น Exit IP แตกต่างกัน ${distinctIps} ไอพี`;

  // Rate limiter bar
  const rl = data.rate_limiter || {};
  document.getElementById('rate-limiter-summary').textContent = `Profile: ${rl.profile_label_th || rl.profile} | Global In-Flight: ${rl.global_in_flight || 0} / ${rl.max_global || 8}`;
  const noiseSel = document.getElementById('global-noise-select');
  if (rl.profile && document.activeElement !== noiseSel) noiseSel.value = rl.profile;

  // Worker Cards
  const wGrid = document.getElementById('worker-grid');
  wGrid.innerHTML = workers.map(w => `
    <div class="worker-card ${escapeHtml(w.status)}">
      <div class="worker-top">
        <strong class="mono"><span class="dot ${escapeHtml(w.status)}"></span>${escapeHtml(w.worker_id)}</strong>
        <span class="pill ${w.status === 'busy' ? 'running' : (w.status === 'paused' ? 'deferred' : 'active')}">${escapeHtml(w.status)}</span>
      </div>
      <div class="worker-url mono" title="${escapeHtml(w.current_url || 'Idle waiting for job...')}">
        ${w.current_url ? escapeHtml(w.current_url) : 'รอหยิบงานจากคิว...'}
      </div>
      <div style="display:flex; justify-content:space-between; font-size:11.5px; color: var(--text-muted);">
        <span>✓ ${w.jobs_completed} | ✕ ${w.jobs_failed}</span>
        <span class="mono">Slot #${w.slot_index}</span>
      </div>
    </div>
  `).join('');

  // Runs summary
  const runs = data.runs || [];
  document.getElementById('runs-summary').textContent = `${runs.length} ล่าสุด | รอบล่าสุด: ${runs[0] ? runs[0].name.slice(0, 44) : '-'}`;

  // Jobs Table
  const jobs = data.jobs || [];
  const tbody = document.getElementById('jobs-tbody');
  if (!jobs.length) {
    tbody.innerHTML = '<tr><td colspan="7" style="text-align:center;color:var(--text-dim);padding:24px;">ยังไม่มีงานในคิว — กดเลือก Classroom Lab ด้านบนเพื่อเริ่มดูดดาวได้เลย!</td></tr>';
  } else {
    tbody.innerHTML = jobs.slice(0, 45).map(j => `
      <tr>
        <td><span class="pill ${escapeHtml(j.status)}">${escapeHtml(j.status)}</span></td>
        <td class="mono" style="color:var(--text-muted)">${escapeHtml(j.queue_name)}</td>
        <td style="max-width:280px;word-break:break-all;">
          <div class="mono" style="font-size:11.5px;">${escapeHtml(j.url)}</div>
          ${j.error_message ? `<div style="font-size:11px;color:var(--red);margin-top:2px;">${escapeHtml(j.error_message.slice(0, 120))}</div>` : ''}
        </td>
        <td class="mono">${j.http_status ?? '-'}</td>
        <td class="mono" style="font-size:11.5px;color:var(--cyan);">${escapeHtml(j.exit_ip || j.proxy_used || 'direct')}</td>
        <td class="mono">${j.latency_ms != null ? Math.round(j.latency_ms) : '-'}</td>
        <td class="mono" style="color:var(--text-muted)">${j.attempt_count}/${j.max_attempts} · f${j.fence_token}</td>
      </tr>
    `).join('');
  }

  // Initial events if empty
  if (data.events && data.events.length && !document.getElementById('telemetry-log').children.length) {
    appendEvents(data.events);
  }
}

function appendEvents(events) {
  const box = document.getElementById('telemetry-log');
  events.forEach(ev => {
    if (document.getElementById(`ev-${ev.event_id}`)) return;
    const div = document.createElement('div');
    div.id = `ev-${ev.event_id}`;
    div.className = `log-line ${ev.level || 'info'}`;
    const timeStr = (ev.created_at || '').slice(11, 19);
    div.innerHTML = `
      <span class="log-time">${escapeHtml(timeStr)}</span>
      <span class="log-cat">[${escapeHtml(ev.category)}]</span>
      <span class="log-msg">${escapeHtml(ev.message)}</span>
    `;
    box.appendChild(div);
  });
  while (box.children.length > 120) box.removeChild(box.firstChild);
  box.scrollTop = box.scrollHeight;
}

async function refreshOverview() {
  try {
    const data = await api('/api/overview');
    renderOverview(data);
  } catch (e) { /* keep polling gracefully */ }
}

// Proxy Pool Tab
async function loadProxies() {
  try {
    const res = await api('/api/proxies');
    const items = res.proxies || [];
    document.getElementById('proxy-roster-sub').textContent = `ทั้งหมด ${items.length} โหนด (Active: ${res.stats.active} | Quarantined: ${res.stats.quarantined} | Dead: ${res.stats.dead})`;
    const tbody = document.getElementById('proxies-tbody');
    if (!items.length) {
      tbody.innerHTML = '<tr><td colspan="9" style="text-align:center;color:var(--text-dim);padding:24px;">ยังไม่มี Proxy ใน Pool</td></tr>';
      return;
    }
    tbody.innerHTML = items.map(p => `
      <tr>
        <td><span class="pill ${escapeHtml(p.status)}">${escapeHtml(p.status)}</span></td>
        <td class="mono">${escapeHtml(p.display_url)}</td>
        <td><span class="mod-chip">${escapeHtml(p.source_type)}</span></td>
        <td>${p.is_trusted ? '🔒 Trusted' : '⚠️ Public'}</td>
        <td class="mono" style="color:var(--cyan);">${escapeHtml(p.exit_ip || '-')}</td>
        <td>${escapeHtml(p.country || '-')}</td>
        <td class="mono">${Math.round(p.latency_ms)} ms</td>
        <td class="mono">${p.success_count} / ${p.fail_count}</td>
        <td><button class="btn btn-sm btn-danger" onclick="deleteProxy('${escapeHtml(p.proxy_id)}')">ลบ</button></td>
      </tr>
    `).join('');
  } catch (e) { showToast(`โหลด Proxy ไม่สำเร็จ: ${e.message}`); }
}

async function seedSandboxProxies() {
  await api('/api/proxies/seed-sandbox', { method: 'POST' });
  showToast('เติม 6 Classroom Virtual Exit Nodes เรียบร้อย!');
  loadProxies();
  refreshOverview();
}

async function discoverPublicProxies() {
  const btn = document.getElementById('btn-discover-proxies');
  btn.disabled = true;
  btn.textContent = '⏳ กำลังสแกนและทดสอบ TLS...';
  try {
    const res = await api('/api/proxies/discover?needed=6', { method: 'POST' });
    showToast(`สแกน ${res.tested} โหนด → ผ่าน TLS ${res.verified} โหนด`);
    loadProxies();
    refreshOverview();
  } catch (e) {
    showToast(`Auto-discover error: ${e.message}`);
  } finally {
    btn.disabled = false;
    btn.textContent = '🔍 Auto-Discover Public Proxies (Live TLS)';
  }
}

async function healthCheckProxies() {
  showToast('กำลังทดสอบสุขภาพทุก Proxy...');
  const res = await api('/api/proxies/health-check', { method: 'POST' });
  showToast(`Health-Check เสร็จสิ้น: พร้อมใช้ ${res.healthy} / เสีย ${res.failed}`);
  loadProxies();
  refreshOverview();
}

async function importCustomProxies() {
  const lines = document.getElementById('custom-proxies-input').value.split(/\r?\n/).map(s => s.trim()).filter(Boolean);
  if (!lines.length) return showToast('กรุณากรอก Proxy อย่างน้อย 1 บรรทัด');
  const res = await api('/api/proxies/custom', {
    method: 'POST',
    body: JSON.stringify({
      proxies: lines,
      verify: document.getElementById('custom-proxy-verify').checked,
      is_trusted: document.getElementById('custom-proxy-trusted').checked,
    }),
  });
  showToast(`นำเข้าสำเร็จ ${res.added} โหนด (รูปแบบผิด ${res.invalid})`);
  document.getElementById('custom-proxies-input').value = '';
  loadProxies();
  refreshOverview();
}

async function deleteProxy(id) {
  await api(`/api/proxies/${id}`, { method: 'DELETE' });
  loadProxies();
  refreshOverview();
}

// Records Tab
async function loadRecords() {
  const res = await api('/api/records?limit=80');
  currentRecords = res.records || [];
  const listEl = document.getElementById('records-list');
  if (!currentRecords.length) {
    listEl.innerHTML = '<p style="color:var(--text-dim);padding:20px;text-align:center;">ยังไม่มีข้อมูลที่ถูกสกัด — ลองรัน Lab 1, 2 หรือ 3 ในหน้า Mission Control!</p>';
    return;
  }
  listEl.innerHTML = currentRecords.map(r => `
    <div class="record-item ${r.record_id === selectedRecordId ? 'selected' : ''}" onclick="inspectRecord('${escapeHtml(r.record_id)}')">
      <div style="display:flex;justify-content:space-between;gap:8px;margin-bottom:4px;">
        <span class="pill ${escapeHtml(r.completeness)}">${escapeHtml(r.record_type)} · ${escapeHtml(r.completeness)}</span>
        <span class="mono" style="font-size:11px;color:var(--text-dim);">sha:${escapeHtml(r.content_sha256.slice(0, 10))}</span>
      </div>
      <div style="font-weight:700;font-size:13.5px;margin-bottom:2px;">${escapeHtml(r.title)}</div>
      <div class="mono" style="font-size:11px;color:var(--cyan);word-break:break-all;">${escapeHtml(r.url)}</div>
    </div>
  `).join('');

  if (!selectedRecordId && currentRecords.length) inspectRecord(currentRecords[0].record_id);
}

function inspectRecord(recordId) {
  selectedRecordId = recordId;
  const r = currentRecords.find(x => x.record_id === recordId);
  if (!r) return;
  document.querySelectorAll('.record-item').forEach(el => el.classList.remove('selected'));
  const tablesHtml = (r.structured?.tables || []).map(t => `
    <div style="margin-top:12px;">
      <strong style="font-size:12.5px;color:var(--gold);">📊 ตารางที่สกัดได้ (${t.row_count} แถว — แปลง พ.ศ.→ค.ศ. อัตโนมัติ)</strong>
      <div class="table-wrap" style="margin-top:6px;">
        <table>
          <thead><tr>${Object.keys(t.rows[0] || {}).map(k => `<th>${escapeHtml(k)}</th>`).join('')}</tr></thead>
          <tbody>${t.rows.map(row => `<tr>${Object.values(row).map(v => `<td>${escapeHtml(v)}</td>`).join('')}</tr>`).join('')}</tbody>
        </table>
      </div>
    </div>
  `).join('');

  document.getElementById('record-inspector').innerHTML = `
    <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;">
      <span class="pill ${escapeHtml(r.completeness)}">${escapeHtml(r.record_type)}</span>
      <span class="mono" style="font-size:11px;color:var(--text-muted);">SHA-256: ${escapeHtml(r.content_sha256.slice(0, 24))}…</span>
    </div>
    <h3 style="font-size:16px;margin-bottom:4px;">${escapeHtml(r.title)}</h3>
    <div style="font-size:12px;color:var(--text-muted);margin-bottom:10px;">
      ผู้เขียน: ${escapeHtml(r.author || '-')} | เผยแพร่: ${escapeHtml(r.published_at || '-')} | ขนาด: ${r.bytes_size} B
    </div>
    <div style="font-size:13px;background:var(--bg);color:var(--text);padding:12px;border-radius:10px;border:1px solid var(--border);margin-bottom:12px;max-height:180px;overflow-y:auto;white-space:pre-line;">
      ${escapeHtml(r.full_text || r.summary || '(ไม่มีข้อความ)')}
    </div>
    ${tablesHtml}
    <details style="margin-top:12px;" open>
      <summary style="cursor:pointer;font-size:12.5px;font-weight:700;color:var(--cyan);margin-bottom:6px;">Structured Metadata (JSON-LD / OpenGraph / Cards / Custom CSS)</summary>
      <pre class="json-pre">${escapeHtml(JSON.stringify(r.structured, null, 2))}</pre>
    </details>
  `;
}

// Security Playground
function testSecurityPreset(url, resType) {
  document.getElementById('sec-url').value = url;
  document.getElementById('sec-res-type').value = resType;
  runSecurityCheck();
}

async function runSecurityCheck() {
  const url = document.getElementById('sec-url').value.trim();
  const resource_type = document.getElementById('sec-res-type').value;
  try {
    const res = await api('/api/security/check', { method: 'POST', body: JSON.stringify({ url, resource_type }) });
    document.getElementById('sec-result').textContent = JSON.stringify(res, null, 2);
  } catch (e) {
    document.getElementById('sec-result').textContent = `Error: ${e.message}`;
  }
}

// Lineage Tab
let lineageLoaded = false;
async function loadLineage() {
  if (lineageLoaded) return;
  const res = await api('/api/lineage');
  lineageLoaded = true;
  document.getElementById('lineage-grid').innerHTML = (res.projects || []).map(p => `
    <div class="lineage-card">
      <h3>${escapeHtml(p.project)}</h3>
      <div class="domain">${escapeHtml(p.domain)}</div>
      <ul>${p.patterns_harvested.map(pt => `<li>${escapeHtml(pt)}</li>`).join('')}</ul>
      <div>${p.key_modules.map(m => `<span class="mod-chip mono">${escapeHtml(m)}</span>`).join('')}</div>
    </div>
  `).join('');
}

// SSE Live Stream
function connectSSE() {
  const es = new EventSource('/api/events/stream');
  es.onmessage = (ev) => {
    try {
      const msg = JSON.parse(ev.data);
      if (msg.events) appendEvents(msg.events);
    } catch {}
  };
  es.onerror = () => {
    es.close();
    setTimeout(connectSSE, 3000);
  };
}

// Init
refreshOverview();
setInterval(refreshOverview, 1800);
connectSSE();
