from fastapi import APIRouter
from fastapi.responses import HTMLResponse, RedirectResponse

router = APIRouter(tags=["UI"])

_HTML_PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>I-STEM Payment Integration Console</title>
  <style>
    :root {
      --bg: #f6f7f9;
      --card: #ffffff;
      --border: #d8dee6;
      --text: #111827;
      --muted: #4b5563;
      --accent: #0f4c81;
      --ok: #15803d;
      --warn: #b45309;
      --err: #b91c1c;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif;
      background: var(--bg);
      color: var(--text);
      line-height: 1.45;
    }
    header {
      background: #0b2545;
      color: #ffffff;
      padding: 16px 24px;
      display: flex;
      justify-content: space-between;
      align-items: center;
      flex-wrap: wrap;
      gap: 12px;
    }
    header h1 { margin: 0; font-size: 18px; }
    header nav a {
      color: #dbeafe;
      text-decoration: none;
      margin-left: 14px;
      font-size: 14px;
    }
    main {
      max-width: 1180px;
      margin: 20px auto;
      padding: 0 16px 40px;
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(340px, 1fr));
      gap: 16px;
    }
    .card {
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 16px;
    }
    .card.wide { grid-column: 1 / -1; }
    h2 { margin: 0 0 10px; font-size: 16px; color: var(--accent); }
    label { display: block; font-size: 12px; font-weight: 600; color: var(--muted); margin-top: 8px; }
    input, select, textarea {
      width: 100%;
      margin-top: 4px;
      padding: 8px;
      border: 1px solid var(--border);
      border-radius: 6px;
      font: inherit;
      font-size: 13px;
    }
    textarea { font-family: ui-monospace, Consolas, monospace; min-height: 120px; }
    .row { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; }
    .actions { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 12px; }
    button {
      background: var(--accent);
      color: #ffffff;
      border: 0;
      border-radius: 6px;
      padding: 8px 12px;
      font-size: 13px;
      font-weight: 600;
      cursor: pointer;
    }
    button.secondary { background: #374151; }
    button.approve { background: var(--ok); }
    button.reject { background: var(--err); }
    pre {
      background: #0f172a;
      color: #e2e8f0;
      padding: 12px;
      border-radius: 6px;
      overflow-x: auto;
      font-size: 12px;
      margin: 10px 0 0;
      max-height: 260px;
    }
    table { width: 100%; border-collapse: collapse; margin-top: 10px; font-size: 13px; }
    th, td { text-align: left; padding: 8px; border-bottom: 1px solid var(--border); vertical-align: top; }
    th { color: var(--muted); font-size: 12px; }
    .pill {
      display: inline-block;
      padding: 2px 8px;
      border-radius: 999px;
      font-size: 11px;
      font-weight: 600;
      background: #e5e7eb;
    }
    .pill.SUCCESS { background: #dcfce7; color: var(--ok); }
    .pill.FAILED, .pill.REVERSED { background: #fee2e2; color: var(--err); }
    .pill.PENDING_VERIFICATION, .pill.PENDING_GATEWAY { background: #fef3c7; color: var(--warn); }
    .muted { color: var(--muted); font-size: 12px; }
  </style>
</head>
<body>
  <header>
    <div>
      <h1>I-STEM Payment Integration Console</h1>
      <div class="muted" style="color:#cbd5e1;">FBR v1.0 Ingestion, Gateway/Grant/Offline Initiation, Maker-Checker &amp; Reconciliation</div>
    </div>
    <nav>
      <a href="/docs" target="_blank">Swagger UI (/docs)</a>
      <a href="/redoc" target="_blank">ReDoc (/redoc)</a>
      <a href="/health" target="_blank">Health (/health)</a>
    </nav>
  </header>

  <main>
    <section class="card">
      <h2>1. Ingest FBR v1.0</h2>
      <div class="row">
        <div>
          <label>Actor ID</label>
          <input id="fbrActorId" value="researcher.sandbox" />
        </div>
        <div>
          <label>Actor Role</label>
          <select id="fbrActorRole">
            <option value="RESEARCHER">RESEARCHER</option>
            <option value="MAKER">MAKER</option>
            <option value="ADMIN">ADMIN</option>
          </select>
        </div>
      </div>
      <label>FBR JSON Payload</label>
      <textarea id="fbrJson"></textarea>
      <div class="actions">
        <button type="button" class="secondary" onclick="loadSampleFbr()">Load Sample FBR</button>
        <button type="button" onclick="ingestFbr()">Ingest FBR</button>
      </div>
      <pre id="fbrOut">Ready.</pre>
    </section>

    <section class="card">
      <h2>2. Initiate Payment</h2>
      <div class="row">
        <div>
          <label>FBR Number</label>
          <input id="payFbr" value="9999000123" />
        </div>
        <div>
          <label>Idempotency Key</label>
          <input id="payIdem" />
        </div>
      </div>
      <div class="row">
        <div>
          <label>Payment Mode</label>
          <select id="payMode">
            <option value="OFFLINE">OFFLINE</option>
            <option value="GATEWAY">GATEWAY</option>
            <option value="ZERO_PAYMENT">ZERO_PAYMENT</option>
          </select>
        </div>
        <div>
          <label>Adapter Name</label>
          <select id="payAdapter">
            <option value="offline_bank">offline_bank</option>
            <option value="grant_ledger">grant_ledger</option>
            <option value="online_gateway">online_gateway</option>
          </select>
        </div>
      </div>
      <div class="row">
        <div>
          <label>Offline Method</label>
          <select id="payMethod">
            <option value="NEFT_RTGS">NEFT_RTGS</option>
            <option value="DEMAND_DRAFT">DEMAND_DRAFT</option>
            <option value="PURCHASE_ORDER">PURCHASE_ORDER</option>
            <option value="CREDIT_NOTE">CREDIT_NOTE</option>
            <option value="">None (GATEWAY / ZERO)</option>
          </select>
        </div>
        <div>
          <label>UTR / Fund Ref or Grant Code</label>
          <input id="payRef" value="SBIN26329123456" />
        </div>
      </div>
      <div class="row">
        <div>
          <label>Maker / Researcher ID</label>
          <input id="payActorId" value="maker.042" />
        </div>
        <div>
          <label>Actor Role</label>
          <select id="payActorRole">
            <option value="MAKER">MAKER</option>
            <option value="RESEARCHER">RESEARCHER</option>
            <option value="ADMIN">ADMIN</option>
          </select>
        </div>
      </div>
      <div class="actions">
        <button type="button" onclick="initiatePayment()">Initiate Payment</button>
        <button type="button" class="secondary" onclick="newIdemKey()">New Key</button>
      </div>
      <pre id="payOut">Ready.</pre>
    </section>

    <section class="card wide">
      <h2>3. Maker-Checker Pending Queue &amp; Actions</h2>
      <div class="row" style="max-width:520px;">
        <div>
          <label>Checker ID (must differ from maker_id)</label>
          <input id="chkActorId" value="checker.finance" />
        </div>
        <div>
          <label>Checker Role</label>
          <select id="chkActorRole">
            <option value="CHECKER">CHECKER</option>
            <option value="ADMIN">ADMIN</option>
          </select>
        </div>
      </div>
      <div class="actions">
        <button type="button" onclick="refreshPending()">Refresh Pending Queue</button>
        <button type="button" class="secondary" onclick="runReconcile()">Run Reconciliation (ADMIN)</button>
        <button type="button" class="secondary" onclick="loadExceptions()">View Exceptions</button>
        <button type="button" class="secondary" onclick="loadSandboxStatus()">Refresh Sandbox Balances &amp; Callbacks</button>
      </div>
      <table>
        <thead>
          <tr>
            <th>Transaction</th>
            <th>FBR / Mode</th>
            <th>Amount</th>
            <th>Fund Ref / Grant</th>
            <th>Maker</th>
            <th>Status</th>
            <th>Checker Actions</th>
          </tr>
        </thead>
        <tbody id="pendingBody">
          <tr><td colspan="7" class="muted">Click "Refresh Pending Queue" to load transactions.</td></tr>
        </tbody>
      </table>
      <pre id="actionOut">Action responses will appear here.</pre>
    </section>

    <section class="card wide">
      <h2>4. Transaction Lookup, Audit Trail, &amp; Sandbox State</h2>
      <div class="row" style="max-width:640px;">
        <div>
          <label>Transaction UUID</label>
          <input id="lookupTxnId" placeholder="Paste transaction_id UUID" />
        </div>
        <div style="display:flex;align-items:flex-end;gap:8px;">
          <button type="button" onclick="lookupAudit()">Inspect Audit Trail</button>
          <button type="button" class="reject" onclick="refundTxn()">Refund (ADMIN)</button>
        </div>
      </div>
      <pre id="auditOut">Select or paste a transaction UUID to inspect audit logs or sandbox state.</pre>
    </section>
  </main>

  <script>
    const SAMPLE_FBR = {
      fbr_number: "9999000123",
      request_id: 100123,
      bkg_confirmation_id: 200456,
      cust_inst_id: 42,
      equip_id: 1001,
      res_usr_id: 7781,
      user_cat: "EXTERNAL_ACADEMIC",
      fbr_stage: "SLOT_ALLOCATED",
      invoice_info: "REGULAR",
      user_gstin: "",
      rate_per_unit: "250.00",
      usage_units: 4,
      usage_amount: "1000.00",
      additional_amount: "0.00",
      other_amount: "0.00",
      discount_amount: "0.00",
      base_amount: "1000.00",
      gst_type: "INTRASTATE",
      cgst_rate: "9.00",
      cgst_amount: "90.00",
      sgst_rate: "9.00",
      sgst_amount: "90.00",
      igst_rate: "18.00",
      igst_amount: "0.00",
      gst_amount: "180.00",
      tds_rate: "0.00",
      tds_amount: "0.00",
      total_payable: "1180.00"
    };

    function loadSampleFbr() {
      document.getElementById("fbrJson").value = JSON.stringify(SAMPLE_FBR, null, 2);
    }

    function newIdemKey() {
      document.getElementById("payIdem").value = "ui-" + Date.now();
    }

    async function apiCall(url, opts = {}) {
      const resp = await fetch(url, opts);
      const text = await resp.text();
      let body = text;
      try { body = JSON.parse(text); } catch (_) {}
      return { status: resp.status, body };
    }

    async function ingestFbr() {
      let payload;
      try {
        payload = JSON.parse(document.getElementById("fbrJson").value);
      } catch (e) {
        document.getElementById("fbrOut").textContent = "Invalid JSON: " + e;
        return;
      }
      const res = await apiCall("/api/v1/fbr/ingest", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-Actor-Id": document.getElementById("fbrActorId").value,
          "X-Actor-Role": document.getElementById("fbrActorRole").value
        },
        body: JSON.stringify(payload)
      });
      document.getElementById("fbrOut").textContent = JSON.stringify(res, null, 2);
    }

    async function initiatePayment() {
      const mode = document.getElementById("payMode").value;
      const adapter = document.getElementById("payAdapter").value;
      const method = document.getElementById("payMethod").value || null;
      const refVal = document.getElementById("payRef").value.trim();
      const metadata = {};
      if (adapter === "grant_ledger") metadata.grant_code = refVal || "DST-MAT-2026";
      else if (mode === "OFFLINE") metadata.fund_ref_no = refVal || "UTR-UI-001";

      const res = await apiCall("/api/v1/payments/initiate", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-Actor-Id": document.getElementById("payActorId").value,
          "X-Actor-Role": document.getElementById("payActorRole").value
        },
        body: JSON.stringify({
          fbr_number: document.getElementById("payFbr").value.trim(),
          adapter_name: adapter,
          payment_mode: mode,
          payment_method: mode === "OFFLINE" ? method : null,
          idempotency_key: document.getElementById("payIdem").value.trim(),
          metadata
        })
      });
      document.getElementById("payOut").textContent = JSON.stringify(res, null, 2);
      if (res.body && res.body.transaction_id) {
        document.getElementById("lookupTxnId").value = res.body.transaction_id;
      }
      newIdemKey();
      await refreshPending();
    }

    async function refreshPending() {
      const res = await apiCall("/api/v1/offline/pending", {
        headers: {
          "X-Actor-Id": document.getElementById("chkActorId").value,
          "X-Actor-Role": document.getElementById("chkActorRole").value
        }
      });
      const tbody = document.getElementById("pendingBody");
      if (res.status !== 200 || !Array.isArray(res.body)) {
        tbody.innerHTML = '<tr><td colspan="7">' + JSON.stringify(res) + '</td></tr>';
        return;
      }
      if (res.body.length === 0) {
        tbody.innerHTML = '<tr><td colspan="7" class="muted">No transactions awaiting Checker verification.</td></tr>';
        return;
      }
      tbody.innerHTML = res.body.map(t => `
        <tr>
          <td><code>${t.transaction_id}</code><br/><span class="muted">${t.trans_ref_id}</span></td>
          <td>${t.fbr_number}<br/><span class="muted">${t.payment_mode} / ${t.adapter_name}</span></td>
          <td>₹${t.amount_paid}</td>
          <td>${t.fund_ref_no || "-"}<br/><span class="muted">${t.grant_code || ""}</span></td>
          <td>${t.maker_id || "-"}</td>
          <td><span class="pill ${t.status}">${t.status}</span></td>
          <td class="actions">
            <button type="button" class="approve" onclick="verifyTxn('${t.transaction_id}', true)">Approve</button>
            <button type="button" class="reject" onclick="verifyTxn('${t.transaction_id}', false)">Reject</button>
            <button type="button" class="secondary" onclick="selectTxn('${t.transaction_id}')">Inspect</button>
          </td>
        </tr>
      `).join("");
    }

    function selectTxn(id) {
      document.getElementById("lookupTxnId").value = id;
      lookupAudit();
    }

    async function verifyTxn(id, approved) {
      const res = await apiCall(`/api/v1/offline/${id}/verify`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-Actor-Id": document.getElementById("chkActorId").value,
          "X-Actor-Role": document.getElementById("chkActorRole").value
        },
        body: JSON.stringify({
          approved,
          remarks: approved ? "Verified in localhost UI" : "Rejected in localhost UI"
        })
      });
      document.getElementById("actionOut").textContent = JSON.stringify(res, null, 2);
      document.getElementById("lookupTxnId").value = id;
      await refreshPending();
    }

    async function runReconcile() {
      const res = await apiCall("/api/v1/reconcile", {
        method: "POST",
        headers: { "X-Actor-Id": "admin.ui", "X-Actor-Role": "ADMIN" }
      });
      document.getElementById("actionOut").textContent = JSON.stringify(res, null, 2);
    }

    async function loadExceptions() {
      const res = await apiCall("/api/v1/reconcile/exceptions", {
        headers: { "X-Actor-Id": "admin.ui", "X-Actor-Role": "ADMIN" }
      });
      document.getElementById("actionOut").textContent = JSON.stringify(res, null, 2);
    }

    async function loadSandboxStatus() {
      const res = await apiCall("/sandbox/state");
      document.getElementById("auditOut").textContent = JSON.stringify(res, null, 2);
    }

    async function lookupAudit() {
      const id = document.getElementById("lookupTxnId").value.trim();
      if (!id) return;
      const txn = await apiCall(`/api/v1/transactions/${id}`);
      const audit = await apiCall(`/api/v1/transactions/${id}/audit`, {
        headers: { "X-Actor-Role": "CHECKER" }
      });
      document.getElementById("auditOut").textContent = JSON.stringify({ transaction: txn, audit }, null, 2);
    }

    async function refundTxn() {
      const id = document.getElementById("lookupTxnId").value.trim();
      if (!id) return;
      const res = await apiCall(`/api/v1/transactions/${id}/refund`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-Actor-Id": "admin.ui",
          "X-Actor-Role": "ADMIN"
        },
        body: JSON.stringify({ reason: "Refund triggered from localhost UI" })
      });
      document.getElementById("auditOut").textContent = JSON.stringify(res, null, 2);
    }

    loadSampleFbr();
    newIdemKey();
    refreshPending();
  </script>
</body>
</html>
"""


@router.get("/", include_in_schema=False)
async def root_redirect() -> RedirectResponse:
    """Redirect bare root requests to the payment console UI."""
    return RedirectResponse(url="/ui")


@router.get("/ui", response_class=HTMLResponse)
async def payment_console_ui() -> HTMLResponse:
    """Serve the built-in HTML Maker-Checker and payment testing console."""
    return HTMLResponse(content=_HTML_PAGE)
