from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from app.ui.qr import render_qr_svg

router = APIRouter(tags=["UI"])

_HTML_PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>I-STEM User Payment Portal &amp; Console</title>
  <style>
    :root {
      --bg: #f3f6f9;
      --card: #ffffff;
      --border: #cfd8e3;
      --text: #212529;
      --muted: #5a6772;
      --navy: #1f4e8c;
      --navy-dark: #163a6b;
      --green: #28a745;
      --green-dark: #218838;
      --red: #c9302c;
      --nav-bg: #e7f0fa;
      --info-bg: #d9edf7;
      --info-border: #bce8f1;
      --info-text: #245269;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      font-family: 'Segoe UI', 'Helvetica Neue', Arial, sans-serif;
      background: var(--bg);
      color: var(--text);
      line-height: 1.45;
    }
    .gov-topbar {
      background: linear-gradient(90deg, #1b4f8c 0%, #3a85c7 100%);
      color: #ffffff;
      padding: 5px 24px;
      font-size: 12px;
      display: flex;
      justify-content: space-between;
      align-items: center;
    }
    header {
      background: #ffffff;
      color: var(--navy);
      border-bottom: 2px solid var(--navy);
      padding: 12px 24px;
      display: flex;
      justify-content: space-between;
      align-items: center;
      flex-wrap: wrap;
      gap: 12px;
    }
    .brand-mark { display: flex; align-items: baseline; gap: 10px; flex-wrap: wrap; }
    .brand-logo {
      font-size: 22px;
      font-weight: 800;
      letter-spacing: -0.02em;
      color: #1557a0;
    }
    .brand-logo .stem-accent { color: #e65100; }
    header h1 { margin: 0; font-size: 17px; font-weight: 600; color: #1a2a3a; }
    .subhead { color: var(--muted); font-size: 12px; }
    .spec-badge {
      font-size: 12px;
      font-weight: 600;
      background: #eef4fb;
      color: var(--navy);
      border: 1px solid #b8cde5;
      padding: 4px 10px;
      border-radius: 4px;
    }
    .nav-strip {
      background: var(--nav-bg);
      border-bottom: 1px solid #c5d9ed;
      padding: 8px 0;
    }
    .mode-bar {
      max-width: 1140px;
      margin: 0 auto;
      padding: 0 16px;
      display: flex;
      justify-content: space-between;
      align-items: center;
      flex-wrap: wrap;
      gap: 10px;
    }
    .tabs { display: flex; gap: 6px; flex-wrap: wrap; }
    .tab-btn {
      background: #ffffff;
      color: var(--navy);
      border: 1px solid #b6cbe2;
      padding: 7px 14px;
      border-radius: 4px;
      font-weight: 600;
      cursor: pointer;
    }
    .tab-btn.active {
      background: var(--navy);
      color: #ffffff;
      border-color: var(--navy);
    }
    .nav-links a {
      color: var(--navy);
      text-decoration: none;
      margin-left: 14px;
      font-size: 13px;
      font-weight: 600;
    }
    .nav-links a:hover { color: #0f3566; text-decoration: underline; }
    .grid {
      max-width: 1140px;
      margin: 14px auto 36px;
      padding: 0 16px;
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(360px, 1fr));
      gap: 14px;
    }
    .hidden { display: none !important; }
    .card {
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 4px;
      padding: 16px;
    }
    .card.wide { grid-column: 1 / -1; }
    h2 {
      margin: -16px -16px 12px;
      padding: 9px 14px;
      font-size: 14px;
      font-weight: 600;
      background: var(--navy);
      color: #ffffff;
      border-radius: 3px 3px 0 0;
    }
    .section-band {
      margin: 14px 0 8px;
      padding: 8px 12px;
      font-size: 14px;
      font-weight: 600;
      background: #263238;
      color: #ffffff;
      border-radius: 3px;
    }
    label { display: block; font-size: 12px; font-weight: 600; color: #343a40; margin-top: 8px; }
    input, select, textarea {
      width: 100%;
      margin-top: 4px;
      padding: 7px 10px;
      border: 1px solid #ced4da;
      border-radius: 4px;
      font: inherit;
      font-size: 13px;
      background: #ffffff;
    }
    textarea { font-family: ui-monospace, Consolas, monospace; min-height: 120px; }
    .row { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; }
    .actions { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 12px; }
    button {
      background: var(--green);
      color: #ffffff;
      border: 1px solid var(--green-dark);
      border-radius: 4px;
      padding: 7px 13px;
      font-size: 13px;
      font-weight: 600;
      cursor: pointer;
    }
    button:hover { opacity: 0.92; }
    button.secondary { background: var(--navy); border-color: var(--navy-dark); }
    button.approve { background: var(--green); border-color: var(--green-dark); }
    button.reject { background: var(--red); border-color: #ac2925; }
    .info-panel {
      background: var(--info-bg);
      border: 1px solid var(--info-border);
      color: var(--info-text);
      border-radius: 4px;
      padding: 10px 12px;
      margin-top: 10px;
      font-size: 12px;
    }
    .info-panel table { margin-top: 6px; font-size: 12px; background: #ffffff; border: 1px solid #bce8f1; }
    .info-panel th, .info-panel td { padding: 5px 8px; border-bottom: 1px solid #d9edf7; }
    .upi-apps { display: flex; justify-content: center; flex-wrap: wrap; gap: 6px; margin: 8px 0 6px; }
    .app-chip {
      font-size: 11px;
      font-weight: 700;
      background: #ffffff;
      color: var(--navy);
      border: 1px solid #b8cde5;
      padding: 2px 8px;
      border-radius: 3px;
    }
    .stepper {
      max-width: 1140px;
      margin: 12px auto 0;
      padding: 0 16px;
      display: grid;
      grid-template-columns: repeat(4, 1fr);
      gap: 4px;
    }
    .step-item {
      background: #e9eef4;
      border: 1px solid #cfd8e3;
      border-radius: 3px;
      padding: 8px 10px;
      font-size: 12px;
      font-weight: 600;
      color: #495057;
    }
    .step-item.active {
      background: var(--navy);
      border-color: var(--navy-dark);
      color: #ffffff;
    }
    .step-item.done {
      background: var(--green);
      border-color: var(--green-dark);
      color: #ffffff;
    }
    .warn-note {
      margin-top: 8px;
      padding: 8px 10px;
      background: #fcf8e3;
      border: 1px solid #faebcc;
      border-radius: 4px;
      font-size: 12px;
      color: #66512c;
    }
    .ack-row {
      display: flex;
      align-items: flex-start;
      gap: 8px;
      margin-top: 10px;
      font-size: 12px;
      color: var(--text);
    }
    .ack-row input { width: auto; margin-top: 3px; }
    .fbr-summary {
      background: #f8fafc;
      border: 1px solid var(--border);
      border-radius: 4px;
      padding: 12px;
      margin-top: 10px;
      font-size: 13px;
    }
    .summary-grid {
      display: grid;
      grid-template-columns: repeat(2, 1fr);
      gap: 6px 12px;
    }
    .total-amount {
      font-size: 18px;
      font-weight: 700;
      color: var(--navy);
      margin-top: 8px;
      padding-top: 6px;
      border-top: 1px solid var(--border);
    }
    .qr-box {
      border: 1px solid var(--border);
      border-radius: 4px;
      padding: 14px;
      text-align: center;
      margin-top: 12px;
      background: #f8fafc;
    }
    .qr-box img {
      display: block;
      margin: 0 auto 10px;
      border: 1px solid #dee2e6;
      border-radius: 3px;
      background: #ffffff;
    }
    .upi-uri {
      font-family: ui-monospace, Consolas, monospace;
      font-size: 11px;
      word-break: break-all;
      color: var(--muted);
      background: #ffffff;
      padding: 6px 8px;
      border: 1px solid var(--border);
      border-radius: 3px;
      margin-top: 8px;
    }
    pre {
      background: #1e293b;
      color: #f1f5f9;
      padding: 10px;
      border-radius: 4px;
      overflow-x: auto;
      font-size: 12px;
      margin: 10px 0 0;
      max-height: 260px;
    }
    table { width: 100%; border-collapse: collapse; margin-top: 10px; font-size: 13px; }
    th, td { text-align: left; padding: 8px; border: 1px solid #dee2e6; vertical-align: top; }
    th { background: #263238; color: #ffffff; font-size: 12px; }
    .pill {
      display: inline-block;
      padding: 2px 8px;
      border-radius: 3px;
      font-size: 11px;
      font-weight: 700;
      background: #e9ecef;
    }
    .pill.SUCCESS { background: #d4edda; color: #155724; border: 1px solid #c3e6cb; }
    .pill.FAILED, .pill.REVERSED { background: #f8d7da; color: #721c24; border: 1px solid #f5c6cb; }
    .pill.PENDING_VERIFICATION, .pill.PENDING_GATEWAY { background: #fff3cd; color: #856404; border: 1px solid #ffeeba; }
    .muted { color: var(--muted); font-size: 12px; }
  </style>
</head>
<body>
  <div class="gov-topbar">
    <span>Indian Science Technology and Engineering facilities Map (I-STEM)</span>
    <span>Office of the Principal Scientific Adviser to the Government of India (Sandbox)</span>
  </div>
  <header>
    <div>
      <div class="brand-mark">
        <span class="brand-logo">I-<span class="stem-accent">S</span>TEM</span>
        <h1>I-STEM Facility Booking Payment Portal</h1>
      </div>
      <div class="subhead">Linking Researchers and Resources | Institutional Facility Checkout, Grant Ledger, &amp; Maker-Checker Verification</div>
    </div>
    <div class="spec-badge">Sandbox API Spec v1.0</div>
  </header>

  <div class="nav-strip">
    <div class="mode-bar">
      <div class="tabs">
        <button type="button" id="tabUserBtn" class="tab-btn active" onclick="switchMode('user')">User Mode (I-STEM Checkout &amp; UPI QR)</button>
        <button type="button" id="tabAdminBtn" class="tab-btn" onclick="switchMode('admin')">Maker-Checker &amp; Admin Console</button>
      </div>
      <div class="nav-links">
        <a href="/ui/simulator" target="_blank">Webhook Simulator</a>
        <a href="/docs" target="_blank">Swagger UI (/docs)</a>
        <a href="/redoc" target="_blank">ReDoc (/redoc)</a>
        <a href="/health/ready" target="_blank">Readiness</a>
      </div>
    </div>
  </div>

  <div id="userStepper" class="stepper">
    <div id="stp1" class="step-item active">1. Equipment &amp; FBR Tariff</div>
    <div id="stp2" class="step-item">2. Requisition, Billing &amp; Consent</div>
    <div id="stp3" class="step-item">3. Payment / QR Settlement</div>
    <div id="stp4" class="step-item">4. Custody &amp; GST Receipt</div>
  </div>

  <!-- USER FRONTEND -->
  <div id="userView" class="grid">
    <section class="card">
      <h2>1. Your Facility Booking Record (FBR)</h2>
      <div class="row">
        <div>
          <label>FBR Number</label>
          <input id="usrFbr" value="9999000123" />
        </div>
        <div>
          <label>Researcher User ID</label>
          <input id="usrActorId" value="researcher.felix" />
        </div>
      </div>
      <div class="actions">
        <button type="button" onclick="loadUserFbr()">Load Booking Details</button>
        <button type="button" class="secondary" onclick="seedAndLoadFbr('INTRASTATE')">External Academic Sample</button>
        <button type="button" class="secondary" onclick="seedAndLoadFbr('INTERSTATE')">Industry Interstate Sample</button>
        <button type="button" class="secondary" onclick="seedAndLoadFbr('ZERO')">Internal Waiver Sample (₹0)</button>
      </div>
      <div id="usrFbrCard" class="fbr-summary">
        Loading booking <code>9999000123</code>...
      </div>

      <div class="section-band">2. Choose Payment Method &amp; Requisition Details</div>
      <div class="row">
        <div>
          <label>Analysis / Facility Type</label>
          <input id="usrAnalysisType" value="Powder X-Ray Diffraction (PXRD)" />
        </div>
        <div>
          <label>Number of Samples</label>
          <input id="usrSampleCount" type="number" min="1" value="4" />
        </div>
      </div>
      <div class="row">
        <div>
          <label>Title of Job / Project</label>
          <input id="usrJobTitle" value="Phase Characterization of Alloy Specimens" />
        </div>
        <div>
          <label>Nature of Samples</label>
          <input id="usrSampleNature" value="Solid Powder / Non-Hazardous" />
        </div>
      </div>
      <label>Billed To</label>
      <select id="usrBillingFor">
        <option value="Logged-in User">Logged-in User</option>
        <option value="Funded Project (PI)">Funded Project (Principal Investigator)</option>
        <option value="Sponsoring Organization">Sponsoring Organization</option>
      </select>
      <label>Payment Option</label>
      <select id="usrMethodSelect" onchange="toggleUserMethodFields()">
        <option value="UPI_QR">Online Payment Gateway (UPI QR / Scan &amp; Pay)</option>
        <option value="GRANT">Institutional Grant / Department Credit Note</option>
        <option value="OFFLINE_BANK">Offline Bank Transfer (NEFT, RTGS, Demand Draft, or Purchase Order)</option>
        <option value="ZERO">Internal Department Waiver (No Fee Payable)</option>
      </select>

      <div id="usrGrantBox" class="hidden">
        <label>Grant / Department Fund Code</label>
        <input id="usrGrantCode" value="DST-MAT-2026" />
      </div>
      <div id="usrBankBox" class="hidden">
        <div class="row">
          <div>
            <label>Payment Instrument Type</label>
            <select id="usrOfflineMethod">
              <option value="NEFT_RTGS">NEFT / RTGS Bank Transfer</option>
              <option value="DEMAND_DRAFT">Demand Draft (DD)</option>
              <option value="PURCHASE_ORDER">Institutional Purchase Order (PO)</option>
            </select>
          </div>
          <div>
            <label>UTR / Demand Draft No. / Receipt Reference</label>
            <input id="usrBankRef" value="SBIN26329123456" />
          </div>
        </div>
        <div class="info-panel">
          <strong>Host Institution Payee Bank Details (Sample Placeholder)</strong>
          <table>
            <tbody>
              <tr><td><strong>Payee Account</strong></td><td>Host Central Research Facility Trust (Sample)</td></tr>
              <tr><td><strong>Account / IFSC</strong></td><td><code>0000001234567890</code> / <code>SBIN0000001</code></td></tr>
              <tr><td><strong>SWIFT / MICR</strong></td><td><code>SBININBBXXX</code> / <code>000000001</code></td></tr>
            </tbody>
          </table>
          <div style="margin-top:6px;">
            <strong>Sample Parcel Instructions:</strong> Write <em>Type of Analysis</em>, <em>Booking Record Number</em>, and <em>Number of Samples</em> clearly on the dispatch envelope before sending samples to the facility office.
          </div>
        </div>
      </div>

      <label class="ack-row">
        <input id="usrAckCheck" type="checkbox" checked />
        <span>I confirm the selected User Category is accurate and agree to acknowledge I-STEM and the host institution in resulting publications or reports.</span>
      </label>

      <div class="actions">
        <button type="button" onclick="submitUserPayment()">Pay Booking Now</button>
      </div>
      <pre id="usrPayLog" class="hidden"></pre>
    </section>

    <section class="card">
      <h2>3. UPI QR Checkout &amp; Live Receipt</h2>
      <div id="usrStatusArea" class="muted">
        Select <strong>Online Gateway (UPI QR Code)</strong> and click <strong>Pay Booking Now</strong> to generate a scannable UPI QR code.
      </div>
      <div id="qrContainer" class="qr-box hidden">
        <img id="qrImage" alt="UPI QR Code" width="215" height="215" />
        <div><strong>Scan with any UPI App</strong></div>
        <div class="upi-apps">
          <span class="app-chip">BHIM</span>
          <span class="app-chip">UPI</span>
          <span class="app-chip">GPay</span>
          <span class="app-chip">PhonePe</span>
          <span class="app-chip">Paytm</span>
        </div>
        <div class="muted" id="qrMeta"></div>
        <div class="upi-uri" id="qrUriText"></div>
        <div class="actions" style="justify-content:center;">
          <button type="button" class="approve" onclick="simulateQrOutcome('CAPTURED')">Simulate QR Scan Paid (Webhook)</button>
          <button type="button" class="reject" onclick="simulateQrOutcome('FAILED')">Simulate Failed Payment</button>
        </div>
      </div>
      <div id="usrReceipt" class="fbr-summary hidden" style="margin-top:12px;"></div>
    </section>
  </div>

  <!-- ADMIN / MAKER-CHECKER VIEW -->
  <div id="adminView" class="grid hidden">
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
      <h2>2. Initiate Payment (API Console)</h2>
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
        <button type="button" class="secondary" onclick="loadAccountingHealth()">Trial Balance &amp; Outbox (ADMIN)</button>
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
          <button type="button" class="secondary" onclick="openReceipt()">Open Receipt</button>
          <button type="button" class="reject" onclick="refundTxn()">Refund (ADMIN)</button>
        </div>
      </div>
      <pre id="auditOut">Select or paste a transaction UUID to inspect audit logs or sandbox state.</pre>
    </section>
  </div>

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

    const SAMPLE_FBR_IGST = {
      ...SAMPLE_FBR,
      fbr_number: "9999000222",
      request_id: 200222,
      user_cat: "INDUSTRY",
      user_gstin: "27AABCS1429B1ZS",
      rate_per_unit: "500.00",
      usage_units: 4,
      usage_amount: "2000.00",
      base_amount: "2000.00",
      gst_type: "INTERSTATE",
      cgst_rate: "0.00",
      cgst_amount: "0.00",
      sgst_rate: "0.00",
      sgst_amount: "0.00",
      igst_rate: "18.00",
      igst_amount: "360.00",
      gst_amount: "360.00",
      total_payable: "2360.00"
    };

    const SAMPLE_FBR_ZERO = {
      ...SAMPLE_FBR,
      fbr_number: "9999000333",
      request_id: 300333,
      user_cat: "INTERNAL_SAME_DEPT",
      rate_per_unit: "0.00",
      usage_units: 4,
      usage_amount: "0.00",
      base_amount: "0.00",
      gst_type: "INTRASTATE",
      cgst_rate: "0.00",
      cgst_amount: "0.00",
      sgst_rate: "0.00",
      sgst_amount: "0.00",
      igst_rate: "0.00",
      igst_amount: "0.00",
      gst_amount: "0.00",
      total_payable: "0.00"
    };

    let activeQrTxn = null;

    const STATUS_LABELS = {
      PENDING_GATEWAY: "Awaiting Online Payment",
      PENDING_VERIFICATION: "Pending Finance Verification",
      SUCCESS: "Paid & Confirmed",
      FAILED: "Payment Failed",
      CANCELLED: "Cancelled",
      REVERSED: "Refunded / Reversed"
    };
    const CATEGORY_LABELS = {
      EXTERNAL_ACADEMIC: "External Academic User",
      INTERNAL_SAME_DEPT: "Internal Department User",
      INTERNAL_DIFF_DEPT: "Internal (Other Department)",
      INDUSTRY: "Industry User",
      NATIONAL_LAB: "National Research Lab",
      STARTUP: "Start-up Enterprise",
      INTERNATIONAL: "International User"
    };
    const STAGE_LABELS = {
      SLOT_ALLOCATED: "Slot Allocated",
      PENDING: "Pending Review",
      EXECUTED: "Analysis Completed"
    };
    const GST_LABELS = {
      INTRASTATE: "Intrastate (CGST + SGST)",
      INTERSTATE: "Interstate (IGST)"
    };
    const MODE_LABELS = {
      GATEWAY: "Online Payment Gateway",
      OFFLINE: "Offline / Institutional Transfer",
      ZERO_PAYMENT: "Internal Fee Waiver (No Fee)"
    };
    function labelOf(map, key) { return map[key] || key || "-"; }

    function setUserStep(stepNum) {
      for (let i = 1; i <= 4; i++) {
        const el = document.getElementById(`stp${i}`);
        if (!el) continue;
        el.classList.toggle("done", i < stepNum);
        el.classList.toggle("active", i === stepNum);
      }
    }

    function switchMode(mode) {
      const isUser = mode === "user";
      document.getElementById("userView").classList.toggle("hidden", !isUser);
      document.getElementById("userStepper").classList.toggle("hidden", !isUser);
      document.getElementById("adminView").classList.toggle("hidden", isUser);
      document.getElementById("tabUserBtn").classList.toggle("active", isUser);
      document.getElementById("tabAdminBtn").classList.toggle("active", !isUser);
      if (!isUser) refreshPending();
    }

    function toggleUserMethodFields() {
      const choice = document.getElementById("usrMethodSelect").value;
      document.getElementById("usrGrantBox").classList.toggle("hidden", choice !== "GRANT");
      document.getElementById("usrBankBox").classList.toggle("hidden", choice !== "OFFLINE_BANK");
    }

    async function apiCall(url, opts = {}) {
      const resp = await fetch(url, opts);
      const text = await resp.text();
      let body = text;
      try { body = JSON.parse(text); } catch (_) {}
      return { status: resp.status, body };
    }

    async function seedAndLoadFbr(preset = "INTRASTATE") {
      const target = preset === "INTERSTATE" ? SAMPLE_FBR_IGST : (preset === "ZERO" ? SAMPLE_FBR_ZERO : SAMPLE_FBR);
      await apiCall("/api/v1/fbr/ingest", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-Actor-Id": document.getElementById("usrActorId").value,
          "X-Actor-Role": "RESEARCHER"
        },
        body: JSON.stringify(target)
      });
      document.getElementById("usrFbr").value = target.fbr_number;
      if (preset === "ZERO") {
        document.getElementById("usrMethodSelect").value = "ZERO";
        toggleUserMethodFields();
      }
      await loadUserFbr();
    }

    async function loadUserFbr() {
      const fbrNo = document.getElementById("usrFbr").value.trim();
      const box = document.getElementById("usrFbrCard");
      const res = await apiCall(`/api/v1/fbr/${encodeURIComponent(fbrNo)}`, {
        headers: {
          "X-Actor-Id": document.getElementById("usrActorId").value,
          "X-Actor-Role": "RESEARCHER"
        }
      });
      if (res.status !== 200) {
        box.innerHTML = `<span style="color:var(--err);">Could not load booking ${fbrNo} (HTTP ${res.status}). Click "External Academic Sample".</span>`;
        return;
      }
      const f = res.body.fbr;
      let rp = {};
      try {
        rp = typeof f.raw_payload === "string" ? JSON.parse(f.raw_payload || "{}") : (f.raw_payload || {});
      } catch (_) {}
      const rateUnit = rp.rate_per_unit || "-";
      const usageUnits = rp.usage_units ?? "-";
      const addlAmt = rp.additional_amount || "0.00";
      const discAmt = rp.discount_amount || "0.00";
      const catLabel = labelOf(CATEGORY_LABELS, f.user_cat);
      const stageLabel = labelOf(STAGE_LABELS, f.fbr_stage);
      const gstLabel = labelOf(GST_LABELS, f.gst_type);
      const latestTxn = (res.body.transactions && res.body.transactions[0]) || null;
      box.innerHTML = `
        <div class="summary-grid">
          <div><strong>Booking / Equipment:</strong> ${f.fbr_number} (#${f.equip_id})</div>
          <div><strong>Booking Stage:</strong> ${stageLabel}</div>
          <div><strong>Request ID:</strong> ${f.request_id}</div>
          <div><strong>User Category:</strong> ${catLabel}</div>
          <div><strong>Usage Rate:</strong> ₹${rateUnit} x ${usageUnits} units</div>
          <div><strong>Additional / Discount:</strong> ₹${addlAmt} / ₹${discAmt}</div>
          <div><strong>Base Charge:</strong> ₹${f.base_amount}</div>
          <div><strong>Tax (${gstLabel}):</strong> ₹${f.gst_amount}</div>
          <div><strong>Billing GSTIN:</strong> ${f.user_gstin || "Not Provided"}</div>
          <div><strong>TDS Credit:</strong> ₹${f.tds_amount || "0.00"}</div>
        </div>
        <div class="total-amount">Total Payable (Including GST): ₹${f.total_payable}</div>
        <div class="warn-note">Category Accuracy Check: Please ensure <strong>${catLabel}</strong> matches your registered I-STEM user profile to prevent requisition rejection.</div>
        ${latestTxn ? `<div class="muted" style="margin-top:6px;">Latest Attempt: <code>${latestTxn.trans_ref_id}</code> <span class="pill ${latestTxn.status}">${labelOf(STATUS_LABELS, latestTxn.status)}</span></div>` : ""}
      `;
      if (latestTxn && latestTxn.status === "SUCCESS") setUserStep(4);
      else if (latestTxn) setUserStep(3);
      else setUserStep(2);
    }

    async function submitUserPayment() {
      const ack = document.getElementById("usrAckCheck");
      if (ack && !ack.checked) {
        document.getElementById("usrStatusArea").innerHTML = `<span class="pill FAILED">Confirm the I-STEM &amp; Host Facility acknowledgement checkbox before paying.</span>`;
        return;
      }
      const fbrNo = document.getElementById("usrFbr").value.trim();
      const actorId = document.getElementById("usrActorId").value.trim() || "researcher.felix";
      const choice = document.getElementById("usrMethodSelect").value;
      const idemKey = "user-ui-" + Date.now();
      let payload = {
        fbr_number: fbrNo,
        idempotency_key: idemKey,
        metadata: {
          analysis_type: document.getElementById("usrAnalysisType").value.trim() || "Analytical Facility Usage",
          sample_count: Number(document.getElementById("usrSampleCount").value || 1),
          job_title: document.getElementById("usrJobTitle").value.trim() || "Research Specimen Analysis",
          sample_nature: document.getElementById("usrSampleNature").value.trim() || "Solid",
          billing_for: document.getElementById("usrBillingFor").value
        }
      };
      if (choice === "UPI_QR") {
        payload.payment_mode = "GATEWAY";
        payload.adapter_name = "online_gateway";
        payload.payment_method = null;
      } else if (choice === "GRANT") {
        payload.payment_mode = "OFFLINE";
        payload.adapter_name = "grant_ledger";
        payload.payment_method = "CREDIT_NOTE";
        payload.metadata.grant_code = document.getElementById("usrGrantCode").value.trim() || "DST-MAT-2026";
      } else if (choice === "OFFLINE_BANK") {
        payload.payment_mode = "OFFLINE";
        payload.adapter_name = "offline_bank";
        payload.payment_method = document.getElementById("usrOfflineMethod").value;
        payload.metadata.fund_ref_no = document.getElementById("usrBankRef").value.trim() || "UTR-USER-001";
      } else {
        payload.payment_mode = "ZERO_PAYMENT";
        payload.adapter_name = "zero_payment";
        payload.payment_method = null;
      }

      const res = await apiCall("/api/v1/payments/initiate", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-Actor-Id": actorId,
          "X-Actor-Role": "RESEARCHER"
        },
        body: JSON.stringify(payload)
      });

      const logEl = document.getElementById("usrPayLog");
      logEl.classList.remove("hidden");
      logEl.textContent = JSON.stringify(res, null, 2);

      const qrBox = document.getElementById("qrContainer");
      const receiptEl = document.getElementById("usrReceipt");
      if (res.status !== 200) {
        qrBox.classList.add("hidden");
        receiptEl.classList.add("hidden");
        document.getElementById("usrStatusArea").innerHTML = `<span class="pill FAILED">ERROR ${res.status}</span>`;
        return;
      }

      const txn = res.body;
      activeQrTxn = txn;
      document.getElementById("lookupTxnId").value = txn.transaction_id;

      if (choice === "UPI_QR" && txn.sdk_payload && txn.sdk_payload.upi_intent) {
        const upi = txn.sdk_payload.upi_intent;
        document.getElementById("usrStatusArea").innerHTML =
          `Order <code>${txn.gateway_order_id}</code> created. Status: <span class="pill ${txn.status}">${txn.status}</span>`;
        document.getElementById("qrImage").src = `/ui/qr.svg?data=${encodeURIComponent(upi)}`;
        document.getElementById("qrMeta").textContent =
          `VPA: ${txn.sdk_payload.upi_vpa || "istem.sandbox@sbi"} | Amount: ₹${txn.amount_paid} | Ref: ${txn.trans_ref_id}`;
        document.getElementById("qrUriText").textContent = upi;
        qrBox.classList.remove("hidden");
        receiptEl.classList.add("hidden");
        setUserStep(3);
      } else {
        qrBox.classList.add("hidden");
        showUserReceipt(txn, null);
        setUserStep(txn.status === "SUCCESS" ? 4 : 3);
      }
      await loadUserFbr();
    }

    async function simulateQrOutcome(outcome) {
      if (!activeQrTxn) return;
      const res = await apiCall("/sandbox/simulate-qr", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          transaction_id: activeQrTxn.transaction_id,
          trans_ref_id: activeQrTxn.trans_ref_id,
          gateway_order_id: activeQrTxn.gateway_order_id,
          status: outcome
        })
      });
      if (res.status === 200 && res.body && res.body.webhook_response) {
        const settled = res.body.webhook_response;
        document.getElementById("usrStatusArea").innerHTML =
          `Order <code>${settled.gateway_order_id || activeQrTxn.gateway_order_id}</code> updated: <span class="pill ${settled.status}">${settled.status}</span>`;
        showUserReceipt(settled, res.body.latest_istem_callback);
        await loadUserFbr();
        setUserStep(settled.status === "SUCCESS" ? 4 : 3);
      } else {
        document.getElementById("usrReceipt").classList.remove("hidden");
        document.getElementById("usrReceipt").textContent = JSON.stringify(res, null, 2);
      }
    }

    function showUserReceipt(txn, cb) {
      const receiptEl = document.getElementById("usrReceipt");
      receiptEl.classList.remove("hidden");
      receiptEl.innerHTML = `
        <div><strong>Transaction Receipt</strong> <span class="pill ${txn.status}">${labelOf(STATUS_LABELS, txn.status)}</span></div>
        <div class="summary-grid" style="margin-top:8px;">
          <div><strong>Transaction Reference:</strong> ${txn.trans_ref_id}</div>
          <div><strong>Amount Paid:</strong> ₹${txn.amount_paid}</div>
          <div><strong>Payment Method:</strong> ${labelOf(MODE_LABELS, txn.payment_mode)}</div>
          <div><strong>Bank / Grant Ref:</strong> ${txn.fund_ref_no || "-"}</div>
          <div><strong>I-STEM Portal Sync:</strong> ${txn.istem_synced ? "Confirmed" : "Pending Confirmation"}</div>
          <div><strong>Sync Attempts:</strong> ${txn.istem_sync_attempts}</div>
        </div>
        ${cb ? `<div class="muted" style="margin-top:8px;">I-STEM Notification: <code>${labelOf(STATUS_LABELS, cb.stat_pmt)}</code> | Booking <code>${cb.booking_ref}</code> | ${cb.callback_time}</div>` : ""}
        <div class="actions">
          <a href="/ui/receipts/${txn.transaction_id}" target="_blank" style="text-decoration:none;"><button type="button" class="secondary">Open Printable FBR Receipt</button></a>
        </div>
      `;
    }

    function loadSampleFbr() {
      document.getElementById("fbrJson").value = JSON.stringify(SAMPLE_FBR, null, 2);
    }

    function newIdemKey() {
      document.getElementById("payIdem").value = "ui-" + Date.now();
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
            <a href="/ui/receipts/${t.transaction_id}" target="_blank" style="text-decoration:none;"><button type="button" class="secondary">Receipt</button></a>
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

    async function loadAccountingHealth() {
      const headers = { "X-Actor-Id": "admin.ui", "X-Actor-Role": "ADMIN" };
      const [trial, outbox] = await Promise.all([
        apiCall("/api/v1/ledger/trial-balance", { headers }),
        apiCall("/api/v1/outbox/stats", { headers })
      ]);
      document.getElementById("actionOut").textContent = JSON.stringify({ trial_balance: trial, outbox }, null, 2);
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

    function openReceipt() {
      const id = document.getElementById("lookupTxnId").value.trim();
      if (!id) return;
      window.open(`/ui/receipts/${encodeURIComponent(id)}`, "_blank");
    }

    loadSampleFbr();
    newIdemKey();
    loadUserFbr();
  </script>
</body>
</html>
"""


@router.get("/", include_in_schema=False)
async def root_redirect() -> RedirectResponse:
    """Redirect bare root requests to the I-STEM user payment portal."""
    return RedirectResponse(url="/ui")


@router.get("/user", include_in_schema=False)
async def user_redirect() -> RedirectResponse:
    """Redirect /user requests to the I-STEM user payment portal."""
    return RedirectResponse(url="/ui")


@router.get("/ui", response_class=HTMLResponse)
async def payment_console_ui() -> HTMLResponse:
    """Serve the built-in HTML I-STEM user payment portal and Maker-Checker console."""
    return HTMLResponse(content=_HTML_PAGE)


@router.get("/ui/qr.svg", include_in_schema=False)
async def render_upi_qr_svg(data: str = Query(..., min_length=1, max_length=271)) -> Response:
    """Render an inline SVG QR code for a UPI payment URI."""
    try:
        svg = render_qr_svg(data)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return Response(content=svg, media_type="image/svg+xml")
