const $ = (s) => document.querySelector(s);
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const usd = (v) => v == null ? "—" : Number(v).toLocaleString("en-US", {style: "currency", currency: "USD"});
// The admin key lives only for this browser tab (sessionStorage); the reviewer name can persist.
const store = { get: (k, area = localStorage) => { try { return area.getItem(k) || ""; } catch { return ""; } },
                set: (k, v, area = localStorage) => { try { area.setItem(k, v); } catch {} } };
let selected = null, pollTimer = null;

$("#apikey").value = store.get("cp_key", sessionStorage); $("#reviewer").value = store.get("cp_reviewer");
$("#apikey").onchange = e => { store.set("cp_key", e.target.value, sessionStorage); loadInfo(); refresh(); };
$("#reviewer").onchange = e => store.set("cp_reviewer", e.target.value);

async function api(path, opts = {}) {
  const r = await fetch(path, { ...opts, headers: { "Content-Type": "application/json", "X-API-Key": $("#apikey").value, ...(opts.headers || {}) } });
  const body = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail ?? body));
  return body;
}

function statusChip(s) {
  const cls = {approved: "ok", denied: "bad", awaiting_approval: "warn", error: "bad"}[s] || "";
  return `<span class="chip ${cls}">${esc((s || "").replace("_", " "))}</span>`;
}

async function loadMetrics() {
  const m = await api("/api/metrics");
  const cells = [
    ["Decided", m.decisions.total], ["Straight-through", m.decisions.straight_through_rate == null ? "—" : Math.round(m.decisions.straight_through_rate * 100) + "%"],
    ["Waiting for review", m.reviews.pending], ["Adjuster overrides", m.reviews.override_rate == null ? "—" : Math.round(m.reviews.override_rate * 100) + "%"],
    ["Avg seconds / claim", m.runs_7d.avg_seconds ?? "—"],
    m.runs_7d.cost_tracked ? ["LLM cost (7d)", usd(m.runs_7d.cost_usd)]
                           : ["LLM tokens (7d)", Number(m.runs_7d.tokens).toLocaleString("en-US")],
  ];
  $("#metrics").innerHTML = cells.map(([k, v]) => `<div class="metric"><div class="v">${esc(v)}</div><div class="k">${esc(k)}</div></div>`).join("");
}

async function loadQueue() {
  const q = await api("/api/reviews");
  $("#qcount").textContent = q.length;
  $("#queue").innerHTML = q.length ? q.map(r => `
    <div class="row ${r.claim_id === selected ? "sel" : ""}" data-id="${esc(r.claim_id)}">
      <div class="top"><span>${esc(r.claim_id)}</span><span class="money">${esc(r.recommended_decision)} ${usd(r.recommended_payout)}</span></div>
      <div class="why">${esc(r.incident_type)} · ${esc(r.reason_for_review)}</div>
    </div>`).join("") : `<div class="empty">Nothing waiting. Process a claim above.</div>`;
  document.querySelectorAll("#queue .row").forEach(el => el.onclick = () => show(el.dataset.id));
}

async function loadRecent() {
  const rows = await api("/api/claims?limit=12");
  $("#recent").innerHTML = rows.map(r => `
    <div class="row" data-id="${esc(r.claim_id)}">
      <div class="top"><span>${esc(r.claim_id)}</span>${statusChip(r.status)}</div>
      <div class="why">${esc(r.incident_type)} · claimed ${usd(r.claimed_amount)}${r.decided_by ? " · by " + esc(r.decided_by) : ""}</div>
    </div>`).join("");
  document.querySelectorAll("#recent .row").forEach(el => el.onclick = () => show(el.dataset.id));
}

async function show(id) {
  selected = id; clearTimeout(pollTimer);
  document.querySelectorAll(".row").forEach(el => el.classList.toggle("sel", el.dataset.id === id));
  let v;
  try { v = await api(`/api/claims/${encodeURIComponent(id)}`); }
  catch (e) { $("#detail").innerHTML = `<div class="err">${esc(e.message)}</div>`; return; }
  const c = v.claim, p = v.policy, veh = v.vehicle, a = v.approval, d = v.decision, job = v.job;
  const busy = job && (job.status === "queued" || job.status === "running");
  const steps = v.steps.filter(s => s.agent_name !== "supervisor").map(s => `
    <div class="step"><span class="name">${esc(s.agent_name.replace("_", " "))}</span>
      <span class="meta">${s.latency_ms ?? 0} ms${s.tool_calls ? " · " + s.tool_calls + " tool calls" : ""}${s.prompt_tokens ? " · " + (s.prompt_tokens + s.completion_tokens) + " tokens" : ""}</span>
      <div class="why">${esc(s.reasoning)}</div></div>`).join("");

  let action = "";
  if (a && a.status === "pending" && v.run && v.run.status === "interrupted") {
    action = `
      <div class="rec"><div class="k chip warn">Needs your decision</div>
        <div class="big gap-6">Recommend ${esc(a.recommended_decision)} · <span class="money">${usd(a.recommended_payout)}</span></div>
        <div class="muted gap-4">Why a human: ${esc(a.reason_for_review)}</div></div>
      <div class="actions">
        <div><label>Action</label><select id="act"><option value="approve">Approve recommendation</option><option value="override">Override</option></select></div>
        <div><label>Decision (override)</label><select id="dec"><option value="approve">approve</option><option value="deny">deny</option></select></div>
        <div><label>Payout (override)</label><input id="pay" type="number" min="0" step="0.01" placeholder="0.00"></div>
        <div class="wide"><label>Notes (required to override)</label><textarea id="notes" rows="2"></textarea></div>
        <div class="wide"><button id="submit">Submit decision</button> <span id="err" class="err"></span></div>
      </div>`;
  }
  const letter = d ? `<h3>Final decision</h3>
      <div>${statusChip(c.status)} <b class="money">${usd(d.payout_amount)}</b> by ${esc(d.decided_by)}${a && a.reviewer_notes ? " · “" + esc(a.reviewer_notes) + "”" : ""}</div>
      <h3>Letter to customer</h3><div class="letter">${esc(d.letter_text)}</div>` : "";

  $("#detail").innerHTML = `
    <div class="title-row">
      <div class="claim-title">${esc(c.claim_id)}</div>${statusChip(c.status)}</div>
    <div class="desc">“${esc(c.description)}”</div>
    <div class="facts">
      <div><span>Incident</span>${esc(c.incident_type)} · ${esc(c.incident_date)}</div>
      <div><span>Reported</span>${esc(c.reported_date)}${c.police_report ? " · police report" : ""}</div>
      <div><span>Claimed</span><span class="money">${usd(c.claimed_amount)}</span></div>
      <div><span>Plan</span>${esc(p.plan_code)} · ${esc(p.status)}</div>
      <div><span>Vehicle</span>${esc(veh.year)} ${esc(veh.make)} ${esc(veh.model)}</div>
      <div><span>Vehicle value</span><span class="money">${usd(veh.market_value)}</span></div>
      <div><span>Deductible</span>${c.incident_type === "collision" ? usd(p.collision_deductible) : usd(p.comprehensive_deductible)}
        <span class="chip">${c.incident_type === "collision" ? "collision" : "comprehensive"}</span></div>
      <div><span>Run</span>${v.run ? esc(v.run.status) + " · " + (v.run.total_tokens || 0) + " tokens" : "not processed"}</div>
    </div>
    ${busy ? `<div class="rec"><span class="chip">${esc(job.status)}</span> The agents are working on this claim…</div>` : ""}
    ${job && job.status === "failed" ? `<div class="err">Processing failed: ${esc(job.error)}</div>` : ""}
    ${steps ? `<h3>What the agents found</h3><div class="steps">${steps}</div>` : ""}
    ${action}${letter}`;

  const btn = $("#submit");
  if (btn) btn.onclick = () => decide(id);
  if (busy) pollTimer = setTimeout(() => { show(id); refresh(); }, 3000);
}

async function decide(id) {
  const reviewer = $("#reviewer").value.trim();
  if (!reviewer) { $("#err").textContent = "Enter your name at the top first."; return; }
  const act = $("#act").value, body = { action: act, reviewer, notes: $("#notes").value };
  if (act === "override") { body.decision = $("#dec").value; body.payout = body.decision === "deny" ? 0 : Number($("#pay").value); }
  $("#submit").disabled = true; $("#err").textContent = "";
  try { await api(`/api/reviews/${encodeURIComponent(id)}`, { method: "POST", body: JSON.stringify(body) }); await refresh(); show(id); }
  catch (e) { $("#err").textContent = e.message; $("#submit").disabled = false; }
}

$("#go").onclick = async () => {
  const id = $("#cid").value.trim().toUpperCase(); if (!id) return;
  try { await api(`/api/claims/${encodeURIComponent(id)}/process`, { method: "POST" }); $("#cid").value = ""; show(id); refresh(); }
  catch (e) { alert(e.message); }
};

async function refresh() {
  try { await Promise.all([loadMetrics(), loadQueue(), loadRecent()]); }
  catch (e) { $("#queue").innerHTML = `<div class="err pad">${esc(e.message)}</div>`; }
}

async function loadInfo() {
  let h;
  try { h = await api("/api/info"); }
  catch (e) { $("#model").textContent = "locked"; $("#apikey").style.display = ""; return; }
  $("#model").textContent = h.model;
  $("#apikey").style.display = h.auth === "on" ? "" : "none";
  if (h.demo_mode) {
    $("#demo").hidden = false;
    $("#demo").innerHTML = `<b>Live demo.</b> Each claim is read by real LLM agents (${esc(h.model)}), so processing takes about a minute.
      Try <b>CLM-000006</b> (staged theft), <b>CLM-000317</b> ("I was following a DoorDash driver": personal use) or
      <b>CLM-000337</b> ("slick tires I run at the circuit": racing use, caught by the second check).
      Enter your name, then approve or override. Anyone with this link can act as the adjuster; all data is synthetic.
      Limit: ${esc(h.demo_daily_claim_limit)} claims per day, ${esc(h.demo_per_client_limit)} per visitor.`;
  }
}

loadInfo();
refresh(); setInterval(refresh, 8000);
