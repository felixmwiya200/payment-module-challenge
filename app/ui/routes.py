from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from app.ui.qr import render_qr_svg

router = APIRouter(tags=["UI"])

_HTML_PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>I-STEM Payment Portal</title>
  <style>
    :root {
      --bg: #f5f8fb;
      --card: #ffffff;
      --border: #dce7ef;
      --text: #29445b;
      --muted: #60788b;
      --navy: #1c4073;
      --navy-dark: #142f57;
      --sky: #aadaff;
      --search-tint: #cae8ff;
      --charcoal: #232c34;
      --footer-bg: #232c35;
      --primary-blue: #337ab7;
      --primary-blue-dark: #286090;
      --green: #5cb85c;
      --green-btn: #5cb85c;
      --green-dark: #4cae4c;
      --orange: #f1592a;
      --danger: #c94a38;
      --nav-bg: #ffffff;
      --info-bg: #e8f4fd;
      --info-border: #aadaff;
      --info-text: #1c4073;
      --shadow: 0 5px 20px rgba(20, 60, 90, 0.06);
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      font-family: 'Roboto', 'Helvetica Neue', Helvetica, Arial, sans-serif;
      background: var(--bg);
      color: var(--text);
      line-height: 1.45;
    }
    .gov-topbar {
      background: var(--sky);
      color: var(--navy);
      padding: 6px 24px;
      font-size: 12px;
      font-weight: 600;
      display: flex;
      justify-content: space-between;
      align-items: center;
      border-bottom: 1px solid #96cbff;
    }
    header {
      background: #ffffff;
      color: var(--navy);
      padding: 12px 24px;
      display: flex;
      justify-content: space-between;
      align-items: center;
      flex-wrap: wrap;
      gap: 12px;
      border-bottom: 1px solid #eeeeee;
    }
    .brand-mark { display: flex; align-items: center; gap: 16px; flex-wrap: wrap; }
    .brand-logo { font-size: 24px; font-weight: 800; letter-spacing: -0.02em; color: var(--navy); line-height: 1; }
    .brand-logo .stem-accent { color: var(--orange); }
    .brand-tag { font-size: 10px; color: var(--muted); font-weight: 600; margin-top: 2px; }
    header h1 { margin: 0; font-size: 17px; font-weight: 700; color: var(--navy); }
    .subhead { color: var(--muted); font-size: 12px; }
    .spec-badge {
      font-size: 12px;
      font-weight: 600;
      background: #f8fafc;
      color: var(--navy);
      border: 1px solid var(--border);
      padding: 5px 10px;
      border-radius: 4px;
    }
    .nav-strip {
      background: var(--nav-bg);
      border-bottom: 1px solid #eeeeee;
      padding: 8px 0;
    }
    .mode-bar, .page-wrap {
      max-width: 1180px;
      margin: 0 auto;
      padding: 0 16px;
    }
    .mode-bar {
      display: flex;
      justify-content: space-between;
      align-items: center;
      flex-wrap: wrap;
      gap: 8px;
    }
    .page-wrap { margin: 18px auto 36px; }
    .tabs { display: flex; gap: 8px; flex-wrap: wrap; }
    .tab-btn {
      background: #ffffff;
      color: var(--navy);
      border: 1px solid var(--border);
      padding: 7px 14px;
      border-radius: 4px;
      font-size: 13px;
      font-weight: 600;
      cursor: pointer;
    }
    .tab-btn.active { background: var(--navy); color: #ffffff; border-color: var(--navy); }
    .nav-links { display: flex; gap: 6px; flex-wrap: wrap; }
    .nav-links a {
      background: #ffffff;
      color: #505050;
      border: 1px solid var(--border);
      padding: 6px 11px;
      border-radius: 4px;
      text-decoration: none;
      font-size: 12px;
      font-weight: 500;
    }
    .nav-links a:hover { background: var(--search-tint); color: var(--navy); border-color: var(--sky); }
    .hidden { display: none !important; }

    /* Quick FBR Bar (#cae8ff matching .header_search_form) + Circular Stepwizard */
    .quick-bar {
      background: var(--search-tint);
      border: 1px solid var(--sky);
      border-radius: 6px;
      padding: 12px 16px;
      display: flex;
      flex-wrap: wrap;
      align-items: flex-end;
      justify-content: space-between;
      gap: 12px;
      margin-bottom: 14px;
    }
    .quick-inputs { display: flex; flex-wrap: wrap; gap: 10px; align-items: flex-end; }
    .quick-inputs .field { min-width: 170px; }
    .preset-chips { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }
    .chip-btn {
      background: #ffffff;
      color: var(--navy);
      border: 1px solid var(--sky);
      border-radius: 999px;
      padding: 6px 12px;
      font-size: 12px;
      font-weight: 600;
      cursor: pointer;
    }
    .chip-btn:hover { background: var(--navy); color: #ffffff; border-color: var(--navy); }

    .stepper {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(160px, 1fr));
      gap: 10px;
      background: #ffffff;
      border: 1px solid var(--border);
      border-radius: 6px;
      padding: 10px 14px;
      margin-bottom: 16px;
    }
    .step-item {
      display: flex;
      align-items: center;
      justify-content: center;
      gap: 8px;
      background: #f8fafc;
      color: var(--muted);
      border: 1px solid var(--border);
      border-radius: 15px;
      padding: 6px 12px;
      font-size: 12px;
      font-weight: 700;
      text-align: center;
    }
    .step-item.active { background: var(--primary-blue); color: #ffffff; border-color: var(--primary-blue); }
    .step-item.done { background: var(--green); color: #ffffff; border-color: var(--green-dark); }

    .checkout-grid {
      display: grid;
      grid-template-columns: 1.12fr 1fr;
      gap: 18px;
      align-items: start;
    }
    .card {
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 8px;
      box-shadow: var(--shadow);
      padding: 16px;
      margin-bottom: 16px;
    }
    .card h2 {
      margin: -16px -16px 14px;
      padding: 10px 16px;
      font-size: 14px;
      font-weight: 600;
      background: var(--navy);
      color: #ffffff;
      border-radius: 7px 7px 0 0;
      display: flex;
      justify-content: space-between;
      align-items: center;
    }
    .hero-pay {
      background: var(--bg);
      border: 1px solid var(--sky);
      border-left: 4px solid var(--navy);
      border-radius: 6px;
      padding: 12px 14px;
      display: flex;
      justify-content: space-between;
      align-items: center;
      margin-bottom: 12px;
    }
    .hero-pay .amt { font-size: 24px; font-weight: 800; color: var(--navy); }
    .hero-pay .meta { font-size: 12px; color: var(--muted); }

    .method-pills {
      display: grid;
      grid-template-columns: repeat(2, 1fr);
      gap: 8px;
      margin-bottom: 10px;
    }
    .method-pill {
      background: #ffffff;
      color: var(--text);
      border: 1px solid var(--border);
      border-radius: 5px;
      padding: 10px 12px;
      text-align: left;
      cursor: pointer;
    }
    .method-pill strong { display: block; font-size: 13px; color: var(--navy); }
    .method-pill span { display: block; font-size: 11px; color: var(--muted); font-weight: 400; }
    .method-pill.active {
      background: #edf5ff;
      border: 2px solid var(--navy);
    }

    .kv-list {
      display: grid;
      grid-template-columns: 145px 1fr;
      row-gap: 5px;
      column-gap: 10px;
      font-size: 13px;
      margin-bottom: 12px;
    }
    .kv-label { color: var(--muted); font-weight: 600; }
    .kv-val { color: var(--navy); font-weight: 600; }

    label { display: block; font-size: 12px; font-weight: 600; color: var(--text); margin-top: 8px; }
    .field label { margin-top: 0; }
    input, select, textarea {
      width: 100%;
      margin-top: 4px;
      padding: 7px 10px;
      border: 1px solid var(--sky);
      border-radius: 4px;
      font: inherit;
      font-size: 13px;
      background: #ffffff;
      color: var(--navy);
    }
    textarea { font-family: ui-monospace, Consolas, monospace; min-height: 110px; }
    .row { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; }
    .h-row {
      display: grid;
      grid-template-columns: 155px 1fr;
      gap: 10px;
      align-items: center;
      margin-top: 8px;
    }
    .h-row label { margin: 0; }
    .h-row input, .h-row select { margin-top: 0; }
    .actions { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 12px; }

    button {
      background: var(--green-btn);
      color: #ffffff;
      border: 1px solid var(--green-dark);
      border-radius: 4px;
      padding: 8px 14px;
      font-size: 13px;
      font-weight: 600;
      cursor: pointer;
    }
    button:hover { opacity: 0.93; }
    button.primary-pay { width: 100%; padding: 11px 16px; font-size: 14px; margin-top: 12px; }
    button.secondary { background: var(--primary-blue); border-color: var(--primary-blue-dark); }
    button.ghost { background: #ffffff; color: var(--navy); border-color: var(--border); }
    button.approve { background: var(--green-btn); border-color: var(--green-dark); }
    button.reject { background: var(--danger); border-color: #a93226; }

    .info-panel {
      background: var(--info-bg);
      border: 1px solid var(--info-border);
      color: var(--info-text);
      border-radius: 4px;
      padding: 10px 12px;
      margin-top: 10px;
      font-size: 12px;
    }
    .info-panel table { margin-top: 6px; background: #ffffff; }
    .status-banner {
      margin-top: 12px;
      padding: 10px 12px;
      border-radius: 4px;
      font-size: 13px;
      border: 1px solid var(--border);
      background: #f8fafc;
    }
    .status-banner.ok { background: #eaf7ed; border-color: #b7e1c2; color: #155724; }
    .status-banner.warn { background: #fff8e6; border-color: #f3d997; color: #7c5206; }
    .status-banner.err { background: #fdecec; border-color: #f5c2c7; color: #842029; }

    .ack-row {
      display: flex;
      align-items: center;
      gap: 8px;
      margin-top: 10px;
      font-size: 12px;
      font-weight: 600;
      color: var(--text);
    }
    .ack-row input { width: auto; margin: 0; }
    details {
      margin-top: 12px;
      border: 1px solid var(--border);
      border-radius: 4px;
      padding: 8px 10px;
      background: var(--bg);
    }
    summary { cursor: pointer; font-size: 12px; font-weight: 700; color: var(--navy); }

    table { width: 100%; border-collapse: collapse; font-size: 12.5px; }
    th, td { text-align: left; padding: 8px 10px; border: 1px solid #e4e4e4; vertical-align: middle; }
    th { background: var(--charcoal); color: #ffffff; font-size: 12px; }
    tbody tr:nth-child(even) { background: #f9f9f9; }
    td.num, th.num { text-align: right; font-variant-numeric: tabular-nums; }

    .pill {
      display: inline-block;
      padding: 3px 9px;
      border-radius: 10px;
      font-size: 11px;
      font-weight: 700;
      background: #e2e8f0;
      color: #334155;
    }
    .pill.SUCCESS { background: #d4edda; color: #155724; border: 1px solid #c3e6cb; }
    .pill.FAILED, .pill.REVERSED { background: #f8d7da; color: #721c24; border: 1px solid #f5c6cb; }
    .pill.PENDING_VERIFICATION, .pill.PENDING_GATEWAY { background: #fff3cd; color: #856404; border: 1px solid #ffeeba; }

    .qr-box {
      border: 1px solid var(--border);
      border-radius: 6px;
      padding: 14px;
      text-align: center;
      margin-top: 12px;
      background: #f8fafc;
    }
    .qr-box img { display: block; margin: 0 auto 8px; border: 2px solid var(--navy); background: #ffffff; }
    .upi-apps { display: flex; justify-content: center; flex-wrap: wrap; gap: 5px; margin: 6px 0; }
    .app-chip {
      font-size: 11px;
      font-weight: 700;
      background: #ffffff;
      color: var(--navy);
      border: 1px solid var(--sky);
      padding: 2px 7px;
      border-radius: 3px;
    }
    .upi-uri {
      font-family: ui-monospace, Consolas, monospace;
      font-size: 11px;
      word-break: break-all;
      color: var(--muted);
      background: #ffffff;
      padding: 6px;
      border: 1px solid var(--border);
      border-radius: 4px;
      margin-top: 8px;
    }

    .kpi-grid {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
      gap: 14px;
      margin-bottom: 16px;
    }
    .kpi-card {
      background: #ffffff;
      border: 1px solid var(--border);
      border-top: 3px solid var(--navy);
      border-radius: 8px;
      box-shadow: var(--shadow);
      padding: 14px;
    }
    .kpi-card .k-label { font-size: 11px; font-weight: 700; color: var(--muted); text-transform: uppercase; }
    .kpi-card .k-val { font-size: 22px; font-weight: 800; color: var(--navy); margin-top: 4px; }
    .kpi-card .k-sub { font-size: 12px; color: var(--muted); margin-top: 2px; }

    .fbr-summary {
      background: #f8fafc;
      border: 1px solid var(--border);
      border-radius: 6px;
      padding: 12px;
      margin-top: 12px;
      font-size: 13px;
    }
    .summary-grid { display: grid; grid-template-columns: repeat(2, 1fr); gap: 6px 12px; }
    pre {
      background: var(--charcoal);
      color: #f1f5f9;
      padding: 10px;
      border-radius: 4px;
      overflow-x: auto;
      font-size: 12px;
      margin: 8px 0 0;
      max-height: 240px;
    }
    .istem-footer {
      background: var(--footer-bg);
      color: #ffffff;
      padding: 14px 24px;
      font-size: 12px;
      display: flex;
      justify-content: space-between;
      align-items: center;
      flex-wrap: wrap;
      gap: 8px;
      margin-top: 28px;
    }
    .istem-footer a { color: var(--sky); text-decoration: none; font-weight: 600; }
    .muted { color: var(--muted); font-size: 12px; }
    @media (max-width: 760px) {
      .checkout-grid { grid-template-columns: 1fr; }
      .h-row, .kv-list, .summary-grid { grid-template-columns: 1fr; }
    }
  </style>
</head>
<body>
  <div class="gov-topbar">
    <span>Office of the Principal Scientific Adviser, Govt. of India</span>
    <span>User: <strong id="topActorBadge">researcher.felix</strong></span>
  </div>
  <header>
    <div class="brand-mark">
      <div>
        <div class="brand-logo">I-<span class="stem-accent">S</span>TEM</div>
        <div class="brand-tag">Linking Researchers and Resources</div>
      </div>
      <div>
        <h1>Indian Science Technology and Engineering facilities Map</h1>
        <div class="subhead">I-STEM Facility Booking Payment Portal</div>
      </div>
    </div>
    <div class="spec-badge">Spec v1.0</div>
  </header>

  <div class="nav-strip">
    <div class="mode-bar">
      <div class="tabs">
        <button type="button" id="tabUserBtn" class="tab-btn active" onclick="switchMode('user')">Researcher Pay</button>
        <button type="button" id="tabAdminBtn" class="tab-btn" onclick="switchMode('admin')">Custodian / Finance</button>
      </div>
      <div class="nav-links">
        <a href="/ui/simulator" target="_blank">Simulator</a>
        <a href="/docs" target="_blank">API Docs</a>
        <a href="/redoc" target="_blank">ReDoc</a>
        <a href="/health/ready" target="_blank">Health</a>
      </div>
    </div>
  </div>

  <!-- USER VIEW: FAST SINGLE-SCREEN CHECKOUT -->
  <div id="userView" class="page-wrap">
    <div class="quick-bar">
      <div class="quick-inputs">
        <div class="field">
          <label>FBR Number</label>
          <input id="usrFbr" value="9999000123" />
        </div>
        <div class="field">
          <label>User ID</label>
          <input id="usrActorId" value="researcher.felix" />
        </div>
        <button type="button" class="secondary" onclick="loadUserFbr()">Load FBR</button>
      </div>
      <div class="preset-chips">
        <span class="muted">Sample Bookings:</span>
        <button type="button" class="chip-btn" onclick="seedAndLoadFbr('INTRASTATE')">Academic Sample (₹1,180)</button>
        <button type="button" class="chip-btn" onclick="seedAndLoadFbr('INTERSTATE')">Industry Sample (₹5,900)</button>
        <button type="button" class="chip-btn" onclick="seedAndLoadFbr('ZERO')">Zero-Fee Sample (₹0)</button>
      </div>
    </div>

    <div id="userStepper" class="stepper" aria-label="Payment Progress">
      <div id="stp1" class="step-item active">1. FBR Ready</div>
      <div id="stp2" class="step-item">2. Payment Started</div>
      <div id="stp3" class="step-item">3. Verified / Paid</div>
      <div id="stp4" class="step-item">4. I-STEM Synced</div>
    </div>

    <div class="checkout-grid">
      <!-- LEFT COLUMN: BOOKING, USAGE RATE, OPTIONAL DETAILS & HISTORY -->
      <div>
        <div class="card">
          <h2>Booking &amp; Usage Rate</h2>
          <div id="usrFbrCard">Loading FBR <code>9999000123</code>...</div>

          <details>
            <summary>Job, Billing &amp; Acknowledgement Details (Optional)</summary>
            <div class="h-row">
              <label>Job Title</label>
              <input id="usrJobTitle" value="Phase Characterization of Alloy Specimens" />
            </div>
            <div class="h-row">
              <label>Analysis Type</label>
              <input id="usrAnalysisType" value="Powder X-Ray Diffraction (PXRD)" />
            </div>
            <div class="h-row">
              <label>Sample Count</label>
              <input id="usrSampleCount" type="number" min="1" value="4" />
            </div>
            <div class="h-row">
              <label>Sample Nature</label>
              <input id="usrSampleNature" value="Solid Powder / Non-Hazardous" />
            </div>
            <div class="h-row">
              <label>Billed To</label>
              <select id="usrBillingFor">
                <option value="Logged-in User">Logged-in User</option>
                <option value="Funded Project (PI)">Funded Project (PI)</option>
                <option value="Sponsoring Organization">Sponsoring Organization</option>
              </select>
            </div>
            <div class="h-row">
              <label>User GSTIN</label>
              <input id="billGstinVal" readonly value="Not Provided" />
            </div>
            <div class="h-row">
              <label>GST Type</label>
              <input id="billTaxTypeVal" readonly value="Intrastate (CGST + SGST)" />
            </div>
            <div class="h-row">
              <label>Total Payable</label>
              <input id="billTotalVal" readonly value="₹1180.00" />
            </div>
            <label class="ack-row">
              <input id="usrAckCheck" type="checkbox" checked />
              <span>Acknowledge I-STEM and Host Institute in publications using these results.</span>
            </label>
          </details>
        </div>

        <div class="card">
          <h2>Recent Payments for This FBR</h2>
          <div id="usrTxnHistory">
            <div class="muted">No payment attempts yet.</div>
          </div>
        </div>
      </div>

      <!-- RIGHT COLUMN: 1-CLICK PAYMENT, QR & RECEIPT -->
      <div>
        <div class="card">
          <h2>Pay Booking</h2>
          <div class="hero-pay">
            <div>
              <div class="meta">Total Payable (Incl. GST)</div>
              <div id="payHeroAmount" class="amt">₹1180.00</div>
            </div>
            <div id="payHeroMeta" class="meta" style="text-align:right;">FBR 9999000123<br/>Intrastate GST</div>
          </div>

          <label style="margin-top:0;">Choose Payment Method</label>
          <div class="method-pills">
            <button type="button" id="pillUPI_QR" class="method-pill active" onclick="pickMethod('UPI_QR')">
              <strong>UPI / Online</strong>
              <span>Instant QR / GPay / PhonePe</span>
            </button>
            <button type="button" id="pillGRANT" class="method-pill" onclick="pickMethod('GRANT')">
              <strong>Grant / Credit Note</strong>
              <span>Department or project grant</span>
            </button>
            <button type="button" id="pillOFFLINE_BANK" class="method-pill" onclick="pickMethod('OFFLINE_BANK')">
              <strong>Bank Transfer / DD / PO</strong>
              <span>NEFT, RTGS, DD, or PO</span>
            </button>
            <button type="button" id="pillZERO" class="method-pill" onclick="pickMethod('ZERO')">
              <strong>Zero-Fee Waiver</strong>
              <span>Internal ₹0 booking</span>
            </button>
          </div>

          <div class="h-row">
            <label>Selected Option</label>
            <select id="usrMethodSelect" onchange="toggleUserMethodFields()">
              <option value="UPI_QR">UPI / Online</option>
              <option value="GRANT">Grant / Credit Note</option>
              <option value="OFFLINE_BANK">Bank Transfer / DD / PO</option>
              <option value="ZERO">Zero-Fee Waiver</option>
            </select>
          </div>

          <div id="usrGrantBox" class="hidden">
            <div class="h-row">
              <label>Grant Code</label>
              <input id="usrGrantCode" value="DST-MAT-2026" />
            </div>
          </div>

          <div id="usrBankBox" class="hidden">
            <div class="h-row">
              <label>Method</label>
              <select id="usrOfflineMethod">
                <option value="NEFT_RTGS">NEFT / RTGS</option>
                <option value="DEMAND_DRAFT">Demand Draft (DD)</option>
                <option value="PURCHASE_ORDER">Purchase Order (PO)</option>
              </select>
            </div>
            <div class="h-row">
              <label>UTR / DD / PO Ref</label>
              <input id="usrBankRef" value="SBIN26329123456" />
            </div>
            <div class="info-panel">
              <strong>Host Bank Details (Sample)</strong>
              <table>
                <tbody>
                  <tr><td><strong>Payee</strong></td><td>Host Central Research Facility Trust (Sample)</td></tr>
                  <tr><td><strong>Account / IFSC</strong></td><td><code>0000001234567890</code> / <code>SBIN0000001</code></td></tr>
                </tbody>
              </table>
              <div style="margin-top:6px;">
                <strong>Parcel Note:</strong> Write <em>Analysis Type</em>, <em>FBR Number</em>, and <em>Sample Count</em> on the parcel.
              </div>
            </div>
          </div>

          <button type="button" id="usrPayBtn" class="primary-pay" onclick="submitUserPayment()">Pay ₹1180.00 Now</button>

          <div id="usrStatusArea" class="status-banner hidden"></div>

          <div id="qrContainer" class="qr-box hidden">
            <img id="qrImage" alt="UPI QR Code" width="205" height="205" />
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
              <button type="button" class="approve" onclick="simulateQrOutcome('CAPTURED')">Mark QR Paid</button>
              <button type="button" class="reject" onclick="simulateQrOutcome('FAILED')">Mark Failed</button>
            </div>
          </div>

          <div id="usrReceipt" class="fbr-summary hidden"></div>

          <details id="usrLogWrap" class="hidden">
            <summary>Raw API Response</summary>
            <pre id="usrPayLog"></pre>
          </details>
        </div>
      </div>
    </div>
  </div>

  <!-- ADMIN / CUSTODIAN & FINANCE VIEW -->
  <div id="adminView" class="page-wrap hidden">
    <div class="kpi-grid">
      <div class="kpi-card">
        <div class="k-label">Pending Approvals</div>
        <div id="kpiPendingVal" class="k-val">-</div>
        <div id="kpiPendingSub" class="k-sub">Offline / Grant Queue</div>
      </div>
      <div class="kpi-card">
        <div class="k-label">Trial Balance</div>
        <div id="kpiTrialVal" class="k-val">-</div>
        <div id="kpiTrialSub" class="k-sub">Double-Entry Ledger</div>
      </div>
      <div class="kpi-card">
        <div class="k-label">I-STEM Outbox</div>
        <div id="kpiOutboxVal" class="k-val">-</div>
        <div id="kpiOutboxSub" class="k-sub">Webhook Delivery</div>
      </div>
      <div class="kpi-card">
        <div class="k-label">Exceptions</div>
        <div id="kpiExcVal" class="k-val">-</div>
        <div id="kpiExcSub" class="k-sub">Reconciliation Flags</div>
      </div>
    </div>

    <div class="card">
      <h2>Maker-Checker Approval Queue</h2>
      <div class="quick-inputs" style="margin-bottom:10px;">
        <div class="field">
          <label>Checker ID (must differ from Maker)</label>
          <input id="chkActorId" value="checker.finance" />
        </div>
        <div class="field">
          <label>Checker Role</label>
          <select id="chkActorRole">
            <option value="CHECKER">CHECKER</option>
            <option value="ADMIN">ADMIN</option>
          </select>
        </div>
        <button type="button" onclick="refreshPending()">Refresh Queue</button>
        <button type="button" class="secondary" onclick="loadAccountingHealth()">Refresh Health</button>
        <button type="button" class="secondary" onclick="runReconcile()">Run Reconcile</button>
        <button type="button" class="ghost" onclick="loadExceptions()">Exceptions</button>
      </div>

      <div id="actionBanner" class="status-banner hidden"></div>

      <table>
        <thead>
          <tr>
            <th>Transaction</th>
            <th>FBR / Mode</th>
            <th class="num">Amount</th>
            <th>Ref / Grant</th>
            <th>Maker</th>
            <th>Status</th>
            <th>Actions</th>
          </tr>
        </thead>
        <tbody id="pendingBody">
          <tr><td colspan="7" class="muted">Loading pending queue...</td></tr>
        </tbody>
      </table>

      <details>
        <summary>Admin Action Log (JSON)</summary>
        <pre id="actionOut">Ready.</pre>
      </details>
    </div>

    <div class="card">
      <h2>Transaction Audit &amp; Refund</h2>
      <div class="quick-inputs">
        <div class="field" style="min-width:300px;">
          <label>Transaction UUID</label>
          <input id="lookupTxnId" placeholder="Click Inspect on any row or paste UUID" />
        </div>
        <button type="button" onclick="lookupAudit()">Inspect Audit</button>
        <button type="button" class="secondary" onclick="openReceipt()">Open Receipt</button>
        <button type="button" class="reject" onclick="refundTxn()">Refund (Admin)</button>
        <button type="button" class="ghost" onclick="loadSandboxStatus()">Sandbox State</button>
      </div>
      <div id="auditSummary" class="muted" style="margin-top:10px;">Select any transaction to view its audit trail.</div>
      <details>
        <summary>Raw Audit JSON</summary>
        <pre id="auditOut">Ready.</pre>
      </details>
    </div>

    <details>
      <summary>Developer Tools: Custom FBR Ingest &amp; Manual Payment API</summary>
      <div class="checkout-grid" style="margin-top:10px;">
        <div class="card">
          <h2>Ingest FBR v1.0 JSON</h2>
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
            <button type="button" class="ghost" onclick="loadSampleFbr()">Load Sample</button>
            <button type="button" onclick="ingestFbr()">Ingest FBR</button>
          </div>
          <pre id="fbrOut">Ready.</pre>
        </div>

        <div class="card">
          <h2>Manual API Payment</h2>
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
              <label>UTR / Fund Ref / Grant</label>
              <input id="payRef" value="SBIN26329123456" />
            </div>
          </div>
          <div class="row">
            <div>
              <label>Maker / User ID</label>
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
            <button type="button" onclick="initiatePayment()">Initiate</button>
            <button type="button" class="ghost" onclick="newIdemKey()">New Key</button>
          </div>
          <pre id="payOut">Ready.</pre>
        </div>
      </div>
    </details>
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
      tds_rate: "0.00",
      tds_amount: "0.00",
      gst_amount: "180.00",
      total_payable: "1180.00"
    };
    const SAMPLE_FBR_IGST = {
      fbr_number: "9999000501",
      request_id: 100501,
      bkg_confirmation_id: 200501,
      cust_inst_id: 42,
      equip_id: 2045,
      res_usr_id: 8821,
      user_cat: "INDUSTRY",
      fbr_stage: "SLOT_ALLOCATED",
      invoice_info: "REGULAR",
      user_gstin: "27AAACI1234F1Z5",
      rate_per_unit: "1250.00",
      usage_units: 4,
      usage_amount: "5000.00",
      additional_amount: "0.00",
      other_amount: "0.00",
      discount_amount: "0.00",
      base_amount: "5000.00",
      gst_type: "INTERSTATE",
      cgst_rate: "0.00",
      cgst_amount: "0.00",
      sgst_rate: "0.00",
      sgst_amount: "0.00",
      igst_rate: "18.00",
      igst_amount: "900.00",
      tds_rate: "0.00",
      tds_amount: "0.00",
      gst_amount: "900.00",
      total_payable: "5900.00"
    };
    const SAMPLE_FBR_ZERO = {
      fbr_number: "9999000900",
      request_id: 100900,
      bkg_confirmation_id: 200900,
      cust_inst_id: 42,
      equip_id: 1001,
      res_usr_id: 7781,
      user_cat: "INTERNAL_SAME_DEPT",
      fbr_stage: "SLOT_ALLOCATED",
      invoice_info: "NO_INVOICE",
      user_gstin: "",
      rate_per_unit: "0.00",
      usage_units: 1,
      usage_amount: "0.00",
      additional_amount: "0.00",
      other_amount: "0.00",
      discount_amount: "0.00",
      base_amount: "0.00",
      gst_type: "INTRASTATE",
      cgst_rate: "0.00",
      cgst_amount: "0.00",
      sgst_rate: "0.00",
      sgst_amount: "0.00",
      igst_rate: "0.00",
      igst_amount: "0.00",
      tds_rate: "0.00",
      tds_amount: "0.00",
      gst_amount: "0.00",
      total_payable: "0.00"
    };
    let activeQrTxn = null;
    let lastLoadedFbr = null;

    const STATUS_LABELS = {
      FETCHED: "FBR Ready",
      INITIATED: "Started",
      PENDING_GATEWAY: "Waiting for QR Pay",
      PENDING_VERIFICATION: "Waiting for Finance",
      SUCCESS: "Paid & Confirmed",
      FAILED: "Failed",
      CANCELLED: "Cancelled",
      REVERSED: "Refunded"
    };
    const CATEGORY_LABELS = {
      EXTERNAL_ACADEMIC: "Academic User",
      INTERNAL_SAME_DEPT: "Internal (Same Dept)",
      INTERNAL_DIFF_DEPT: "Internal (Other Dept)",
      INDUSTRY: "Industry User",
      NATIONAL_LAB: "National Lab",
      STARTUP: "Start-up",
      INTERNATIONAL: "International"
    };
    const STAGE_LABELS = {
      SLOT_ALLOCATED: "Slot Allocated",
      PENDING: "Pending",
      EXECUTED: "Completed"
    };
    const GST_LABELS = {
      INTRASTATE: "Intrastate (CGST + SGST)",
      INTERSTATE: "Interstate (IGST)"
    };
    const MODE_LABELS = {
      GATEWAY: "UPI / Online",
      OFFLINE: "Bank / Grant",
      ZERO_PAYMENT: "Zero-Fee Waiver"
    };
    function labelOf(map, key) { return map[key] || key || "-"; }

    function setUserStep(stepNum, allDone = false) {
      for (let i = 1; i <= 4; i++) {
        const el = document.getElementById(`stp${i}`);
        if (!el) continue;
        el.classList.toggle("done", allDone || i < stepNum);
        el.classList.toggle("active", !allDone && i === stepNum);
      }
    }

    function switchMode(mode) {
      const isUser = mode === "user";
      document.getElementById("userView").classList.toggle("hidden", !isUser);
      document.getElementById("adminView").classList.toggle("hidden", isUser);
      document.getElementById("tabUserBtn").classList.toggle("active", isUser);
      document.getElementById("tabAdminBtn").classList.toggle("active", !isUser);
      if (!isUser) {
        refreshPending();
        loadAccountingHealth();
      }
    }

    function pickMethod(method) {
      document.getElementById("usrMethodSelect").value = method;
      toggleUserMethodFields();
    }

    function toggleUserMethodFields() {
      const choice = document.getElementById("usrMethodSelect").value;
      ["UPI_QR", "GRANT", "OFFLINE_BANK", "ZERO"].forEach(m => {
        const btn = document.getElementById(`pill${m}`);
        if (btn) btn.classList.toggle("active", m === choice);
      });
      document.getElementById("usrGrantBox").classList.toggle("hidden", choice !== "GRANT");
      document.getElementById("usrBankBox").classList.toggle("hidden", choice !== "OFFLINE_BANK");
    }

    function setStatusBanner(elId, kind, html) {
      const el = document.getElementById(elId);
      if (!el) return;
      el.className = `status-banner ${kind}`;
      el.innerHTML = html;
      el.classList.remove("hidden");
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
      document.getElementById("qrContainer").classList.add("hidden");
      document.getElementById("usrReceipt").classList.add("hidden");
      document.getElementById("usrStatusArea").classList.add("hidden");
      pickMethod(preset === "ZERO" ? "ZERO" : "UPI_QR");
      await loadUserFbr();
    }

    async function loadUserFbr() {
      const fbrNo = document.getElementById("usrFbr").value.trim();
      const actorBadge = document.getElementById("topActorBadge");
      if (actorBadge) actorBadge.textContent = document.getElementById("usrActorId").value.trim() || "researcher.felix";
      const box = document.getElementById("usrFbrCard");
      const res = await apiCall(`/api/v1/fbr/${encodeURIComponent(fbrNo)}`, {
        headers: {
          "X-Actor-Id": document.getElementById("usrActorId").value,
          "X-Actor-Role": "RESEARCHER"
        }
      });
      if (res.status !== 200) {
        box.innerHTML = `<div class="status-banner warn">FBR ${fbrNo} not loaded. Click <strong>Academic Sample (₹1,180)</strong> above.</div>`;
        return;
      }
      const f = res.body.fbr;
      lastLoadedFbr = f;
      const txns = res.body.transactions || [];
      let rp = {};
      try {
        rp = typeof f.raw_payload === "string" ? JSON.parse(f.raw_payload || "{}") : (f.raw_payload || {});
      } catch (_) {}
      const rateUnit = rp.rate_per_unit || "-";
      const usageUnits = rp.usage_units ?? "-";
      const gstLabel = labelOf(GST_LABELS, f.gst_type);

      document.getElementById("billGstinVal").value = f.user_gstin || "Not Provided";
      document.getElementById("billTaxTypeVal").value = gstLabel;
      document.getElementById("billTotalVal").value = `₹${f.total_payable}`;
      document.getElementById("payHeroAmount").textContent = `₹${f.total_payable}`;
      document.getElementById("payHeroMeta").innerHTML = `FBR ${f.fbr_number}<br/>${gstLabel}`;
      document.getElementById("usrPayBtn").textContent = `Pay ₹${f.total_payable} Now`;

      box.innerHTML = `
        <div class="kv-list">
          <div class="kv-label">FBR / Request ID</div><div class="kv-val">${f.fbr_number} / ${f.request_id}</div>
          <div class="kv-label">Equipment</div><div class="kv-val">#${f.equip_id}</div>
          <div class="kv-label">User Category</div><div class="kv-val">${labelOf(CATEGORY_LABELS, f.user_cat)}</div>
          <div class="kv-label">Stage / GSTIN</div><div class="kv-val">${labelOf(STAGE_LABELS, f.fbr_stage)} | ${f.user_gstin || "None"}</div>
        </div>
        <table>
          <thead><tr><th>Item</th><th>Detail</th><th class="num">Amount</th></tr></thead>
          <tbody>
            <tr><td>Usage Fee</td><td>₹${rateUnit} x ${usageUnits} unit(s)</td><td class="num">₹${f.base_amount}</td></tr>
            <tr><td>GST</td><td>${gstLabel}</td><td class="num">₹${f.gst_amount}</td></tr>
            <tr><td>TDS</td><td>Credit</td><td class="num">₹${f.tds_amount || "0.00"}</td></tr>
            <tr style="background:#f8fafc;font-weight:700;"><td>Total Payable</td><td>Incl. GST</td><td class="num">₹${f.total_payable}</td></tr>
          </tbody>
        </table>
      `;

      const histEl = document.getElementById("usrTxnHistory");
      if (txns.length === 0) {
        histEl.innerHTML = `<div class="muted">No payment attempts yet. Use <strong>Pay Booking</strong> on the right.</div>`;
        setUserStep(1);
      } else {
        const latest = txns[0];
        if (latest.status === "SUCCESS" && latest.istem_synced) setUserStep(4, true);
        else if (latest.status === "SUCCESS") setUserStep(3);
        else setUserStep(2);

        histEl.innerHTML = `
          <table>
            <thead><tr><th>Ref</th><th>Mode</th><th class="num">Amount</th><th>Status</th><th>Action</th></tr></thead>
            <tbody>
              ${txns.map(t => `
                <tr>
                  <td><code>${t.trans_ref_id}</code></td>
                  <td>${labelOf(MODE_LABELS, t.payment_mode)}</td>
                  <td class="num">₹${t.amount_paid}</td>
                  <td><span class="pill ${t.status}">${labelOf(STATUS_LABELS, t.status)}</span></td>
                  <td>
                    <a href="/ui/receipts/${t.transaction_id}" target="_blank" style="text-decoration:none;"><button type="button" class="ghost" style="padding:4px 8px;font-size:11px;">Receipt</button></a>
                    ${t.status === "PENDING_VERIFICATION" ? `<button type="button" class="secondary" style="padding:4px 8px;font-size:11px;" onclick="switchMode('admin')">Approve</button>` : ""}
                  </td>
                </tr>
              `).join("")}
            </tbody>
          </table>
        `;
      }
    }

    async function submitUserPayment() {
      const ack = document.getElementById("usrAckCheck");
      if (ack && !ack.checked) {
        setStatusBanner("usrStatusArea", "err", "Tick the I-STEM acknowledgement checkbox under Job &amp; Billing Details first.");
        return;
      }
      const fbrNo = document.getElementById("usrFbr").value.trim();
      const actorId = document.getElementById("usrActorId").value.trim() || "researcher.felix";
      const choice = document.getElementById("usrMethodSelect").value;
      const payload = {
        fbr_number: fbrNo,
        idempotency_key: "user-ui-" + Date.now(),
        metadata: {
          analysis_type: document.getElementById("usrAnalysisType").value.trim() || "Facility Usage",
          sample_count: Number(document.getElementById("usrSampleCount").value || 1),
          job_title: document.getElementById("usrJobTitle").value.trim() || "Specimen Analysis",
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

      document.getElementById("usrLogWrap").classList.remove("hidden");
      document.getElementById("usrPayLog").textContent = JSON.stringify(res, null, 2);

      const qrBox = document.getElementById("qrContainer");
      const receiptEl = document.getElementById("usrReceipt");
      if (res.status !== 200) {
        qrBox.classList.add("hidden");
        receiptEl.classList.add("hidden");
        const msg = (res.body && res.body.message) || `Payment failed (HTTP ${res.status}).`;
        setStatusBanner("usrStatusArea", "err", `<strong>Error:</strong> ${msg}`);
        return;
      }

      const txn = res.body;
      activeQrTxn = txn;
      document.getElementById("lookupTxnId").value = txn.transaction_id;

      if (choice === "UPI_QR" && txn.sdk_payload && txn.sdk_payload.upi_intent) {
        const upi = txn.sdk_payload.upi_intent;
        setStatusBanner("usrStatusArea", "warn", `QR ready for order <code>${txn.gateway_order_id}</code>. Scan or click <strong>Mark QR Paid</strong> below.`);
        document.getElementById("qrImage").src = `/ui/qr.svg?data=${encodeURIComponent(upi)}`;
        document.getElementById("qrMeta").textContent =
          `VPA: ${txn.sdk_payload.upi_vpa || "istem.sandbox@sbi"} | ₹${txn.amount_paid} | Ref: ${txn.trans_ref_id}`;
        document.getElementById("qrUriText").textContent = upi;
        qrBox.classList.remove("hidden");
        receiptEl.classList.add("hidden");
      } else {
        qrBox.classList.add("hidden");
        if (txn.status === "PENDING_VERIFICATION") {
          setStatusBanner("usrStatusArea", "warn",
            `Submitted (<code>${txn.trans_ref_id}</code>). Waiting for Finance approval. <button type="button" class="secondary" style="margin-left:8px;padding:4px 10px;font-size:12px;" onclick="switchMode('admin')">Open Finance Queue</button>`);
        } else {
          setStatusBanner("usrStatusArea", "ok", `Payment confirmed (<code>${txn.trans_ref_id}</code>).`);
        }
        showUserReceipt(txn, null);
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
        const ok = settled.status === "SUCCESS";
        setStatusBanner("usrStatusArea", ok ? "ok" : "err",
          `Order <code>${settled.gateway_order_id || activeQrTxn.gateway_order_id}</code>: <strong>${labelOf(STATUS_LABELS, settled.status)}</strong>`);
        showUserReceipt(settled, res.body.latest_istem_callback);
        await loadUserFbr();
      } else {
        setStatusBanner("usrStatusArea", "err", "Could not update QR status.");
      }
    }

    function showUserReceipt(txn, cb) {
      const receiptEl = document.getElementById("usrReceipt");
      receiptEl.classList.remove("hidden");
      receiptEl.innerHTML = `
        <div><strong>Payment Summary</strong> <span class="pill ${txn.status}">${labelOf(STATUS_LABELS, txn.status)}</span></div>
        <div class="summary-grid" style="margin-top:8px;">
          <div><strong>Ref:</strong> ${txn.trans_ref_id}</div>
          <div><strong>Amount:</strong> ₹${txn.amount_paid}</div>
          <div><strong>Mode:</strong> ${labelOf(MODE_LABELS, txn.payment_mode)}</div>
          <div><strong>Fund / UTR:</strong> ${txn.fund_ref_no || "-"}</div>
          <div><strong>I-STEM Sync:</strong> ${txn.istem_synced ? "Synced" : "Pending"}</div>
          <div><strong>Attempts:</strong> ${txn.istem_sync_attempts}</div>
        </div>
        ${cb ? `<div class="muted" style="margin-top:6px;">Callback: <code>${cb.stat_pmt}</code> | Booking <code>${cb.booking_ref}</code></div>` : ""}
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
      try { payload = JSON.parse(document.getElementById("fbrJson").value); }
      catch (e) { document.getElementById("fbrOut").textContent = "Invalid JSON: " + e; return; }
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
      if (res.body && res.body.transaction_id) document.getElementById("lookupTxnId").value = res.body.transaction_id;
      newIdemKey();
      await refreshPending();
      await loadAccountingHealth();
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
        tbody.innerHTML = '<tr><td colspan="7" class="muted">Could not load queue.</td></tr>';
        return;
      }
      document.getElementById("kpiPendingVal").textContent = String(res.body.length);
      if (res.body.length === 0) {
        tbody.innerHTML = '<tr><td colspan="7" class="muted">All caught up. No pending items.</td></tr>';
        return;
      }
      tbody.innerHTML = res.body.map(t => `
        <tr>
          <td><code>${t.trans_ref_id}</code><br/><span class="muted">${t.transaction_id.slice(0, 8)}...</span></td>
          <td>${t.fbr_number}<br/><span class="muted">${t.payment_mode}</span></td>
          <td class="num">₹${t.amount_paid}</td>
          <td>${t.fund_ref_no || "-"} ${t.grant_code ? `<br/><span class="muted">${t.grant_code}</span>` : ""}</td>
          <td>${t.maker_id || "-"}</td>
          <td><span class="pill ${t.status}">${labelOf(STATUS_LABELS, t.status)}</span></td>
          <td class="actions" style="margin-top:0;">
            <button type="button" class="approve" style="padding:5px 10px;font-size:12px;" onclick="verifyTxn('${t.transaction_id}', true)">Approve</button>
            <button type="button" class="reject" style="padding:5px 10px;font-size:12px;" onclick="verifyTxn('${t.transaction_id}', false)">Reject</button>
            <button type="button" class="ghost" style="padding:5px 10px;font-size:12px;" onclick="selectTxn('${t.transaction_id}')">Audit</button>
            <a href="/ui/receipts/${t.transaction_id}" target="_blank" style="text-decoration:none;"><button type="button" class="secondary" style="padding:5px 10px;font-size:12px;">Receipt</button></a>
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
          remarks: approved ? "Approved in Finance Console" : "Rejected in Finance Console"
        })
      });
      document.getElementById("actionOut").textContent = JSON.stringify(res, null, 2);
      document.getElementById("lookupTxnId").value = id;
      if (res.status === 200) {
        const s = res.body.status;
        setStatusBanner("actionBanner", approved ? "ok" : "warn",
          `Transaction <code>${res.body.trans_ref_id}</code> marked <strong>${labelOf(STATUS_LABELS, s)}</strong>.`);
      } else {
        const msg = (res.body && (res.body.message || res.body.detail)) || "Verification blocked.";
        setStatusBanner("actionBanner", "err", `<strong>Blocked:</strong> ${msg}`);
      }
      await refreshPending();
      await loadAccountingHealth();
      await lookupAudit();
    }

    async function runReconcile() {
      const res = await apiCall("/api/v1/reconcile", {
        method: "POST",
        headers: { "X-Actor-Id": "admin.ui", "X-Actor-Role": "ADMIN" }
      });
      document.getElementById("actionOut").textContent = JSON.stringify(res, null, 2);
      setStatusBanner("actionBanner", res.status === 200 ? "ok" : "err",
        res.status === 200 ? "Reconciliation cycle completed." : "Reconciliation failed.");
      await loadAccountingHealth();
    }

    async function loadExceptions() {
      const res = await apiCall("/api/v1/reconcile/exceptions", {
        headers: { "X-Actor-Id": "admin.ui", "X-Actor-Role": "ADMIN" }
      });
      document.getElementById("actionOut").textContent = JSON.stringify(res, null, 2);
      const count = Array.isArray(res.body) ? res.body.length : (res.body && res.body.total) || 0;
      document.getElementById("kpiExcVal").textContent = String(count);
      setStatusBanner("actionBanner", count === 0 ? "ok" : "warn", `Reconciliation exceptions: <strong>${count}</strong>.`);
    }

    async function loadAccountingHealth() {
      const headers = { "X-Actor-Id": "admin.ui", "X-Actor-Role": "ADMIN" };
      const [trial, outbox, exc] = await Promise.all([
        apiCall("/api/v1/ledger/trial-balance", { headers }),
        apiCall("/api/v1/outbox/stats", { headers }),
        apiCall("/api/v1/reconcile/exceptions", { headers })
      ]);
      document.getElementById("actionOut").textContent = JSON.stringify({ trial_balance: trial, outbox, exc }, null, 2);
      if (trial.status === 200 && trial.body) {
        document.getElementById("kpiTrialVal").textContent = trial.body.is_balanced ? "Balanced" : "Mismatch";
        document.getElementById("kpiTrialSub").textContent = `Dr ₹${trial.body.total_debits} / Cr ₹${trial.body.total_credits}`;
      }
      if (outbox.status === 200 && outbox.body) {
        const b = outbox.body;
        document.getElementById("kpiOutboxVal").textContent = `${b.delivered ?? 0} Sent`;
        document.getElementById("kpiOutboxSub").textContent = `${b.pending ?? 0} Pending | ${b.dead_letter ?? 0} Failed`;
      }
      if (exc.status === 200) {
        const cnt = Array.isArray(exc.body) ? exc.body.length : 0;
        document.getElementById("kpiExcVal").textContent = String(cnt);
      }
    }

    async function loadSandboxStatus() {
      const res = await apiCall("/sandbox/state");
      document.getElementById("auditOut").textContent = JSON.stringify(res, null, 2);
      document.getElementById("auditSummary").innerHTML = `<div class="status-banner ok">Sandbox state loaded below in Raw Audit JSON.</div>`;
    }

    async function lookupAudit() {
      const id = document.getElementById("lookupTxnId").value.trim();
      if (!id) return;
      const txn = await apiCall(`/api/v1/transactions/${id}`);
      const audit = await apiCall(`/api/v1/transactions/${id}/audit`, {
        headers: { "X-Actor-Role": "CHECKER" }
      });
      document.getElementById("auditOut").textContent = JSON.stringify({ transaction: txn, audit }, null, 2);
      const t = txn.body || {};
      const logs = Array.isArray(audit.body) ? audit.body : [];
      document.getElementById("auditSummary").innerHTML = `
        <div class="kv-list" style="margin-top:8px;">
          <div class="kv-label">Ref / Status</div><div class="kv-val"><code>${t.trans_ref_id || id}</code> <span class="pill ${t.status || ""}">${labelOf(STATUS_LABELS, t.status)}</span></div>
          <div class="kv-label">Amount / Mode</div><div class="kv-val">₹${t.amount_paid || "-"} (${labelOf(MODE_LABELS, t.payment_mode)})</div>
          <div class="kv-label">Audit Events</div><div class="kv-val">${logs.length} recorded</div>
        </div>
        ${logs.length ? `<table><thead><tr><th>Action</th><th>From -> To</th><th>Actor</th></tr></thead><tbody>${logs.map(l => `<tr><td>${l.action || "-"}</td><td>${l.previous_status || "-"} -> ${l.new_status || "-"}</td><td>${l.actor_id || "-"}</td></tr>`).join("")}</tbody></table>` : ""}
      `;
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
        body: JSON.stringify({ reason: "Refund from Finance Console" })
      });
      document.getElementById("auditOut").textContent = JSON.stringify(res, null, 2);
      await lookupAudit();
      await loadAccountingHealth();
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
  <footer class="istem-footer">
    <span>I-STEM · Office of the Principal Scientific Adviser, Government of India</span>
    <span>Open-Source Payment Module (GPL-3.0) · <a href="/docs" target="_blank">Spec v1.0 API</a></span>
  </footer>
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
