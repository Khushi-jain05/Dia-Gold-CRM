"""Go-live guide (2 Dec 2026): the new version on the client's server, the O2D
Google Sheet sync set up there, and the full move from the old software to the
CRM (cut-over) - every step, for whoever does it on the server.

    python docs/build-golive-guide-pdf.py [out.pdf]

Rendered with Qt WebEngine like the meeting documents. Default output: the
repo root, next to the other PDFs (not committed).
"""
from __future__ import annotations

import html
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else \
    ROOT / "DiaGold_Server_O2D_Cutover_Guide_2Dec2026.pdf"
VERSION = "v0.14.3"
ZIP = (f"https://github.com/Khushi-jain05/Dia-Gold-CRM/releases/download/{VERSION}/"
       "DiaGoldCRM-Windows-x64.zip")
ROBOT = "o2d-sync@diagold-o2d.iam.gserviceaccount.com"
BAK = r"C:\Program Files\Microsoft SQL Server\MSSQL15.ERP\MSSQL\Backup"


def esc(s: str) -> str:
    return html.escape(s, quote=False)


def table(head: list[str], rows: list[list[str]], widths: list[int] | None = None) -> str:
    cols = "".join(f"<col style='width:{w}%'/>" for w in widths) if widths else ""
    th = "".join(f"<th>{h}</th>" for h in head)
    body = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows)
    return f"<table><colgroup>{cols}</colgroup><thead><tr>{th}</tr></thead><tbody>{body}</tbody></table>"


def steps(items: list[str]) -> str:
    return "<ol class='steps'>" + "".join(f"<li>{i}</li>" for i in items) + "</ol>"


def ticks(items: list[str]) -> str:
    return "<ul class='ticks'>" + "".join(f"<li>{i}</li>" for i in items) + "</ul>"


def code(text: str) -> str:
    return f"<pre class='code'>{esc(text.strip())}</pre>"


def box(title: str, body: str, kind: str = "") -> str:
    return f"<div class='box {kind}'><b class='h'>{title}</b>{body}</div>"


CSS = """
@page { size: A4; margin: 16mm 14mm 18mm 14mm; }
body { font-family: 'Helvetica Neue', Arial, sans-serif; font-size: 10.2pt; color: #1d2330;
       line-height: 1.45; }
h1 { font-size: 25pt; margin: 4px 0 14px; line-height: 1.12; }
h2 { font-size: 15pt; border-bottom: 2px solid #C9A227; padding-bottom: 3px; margin: 22px 0 10px;
     page-break-after: avoid; }
h3 { font-size: 11.5pt; margin: 16px 0 6px; page-break-after: avoid; }
h3 .n { background: #1d2330; color: #fff; padding: 1px 6px; border-radius: 3px; margin-right: 6px;
        font-size: 10pt; }
.kicker { letter-spacing: 3px; font-size: 9pt; color: #7A5B00; font-weight: 700; }
table { width: 100%; border-collapse: collapse; margin: 6px 0 12px; }
tr { page-break-inside: avoid; }
th, td { border: 1px solid #d9dde5; padding: 5px 7px; vertical-align: top; text-align: left; }
thead th { background: #f3efe2; font-size: 8.8pt; text-transform: uppercase; letter-spacing: .4px; }
.cover th { width: 22%; background: none; border: none; border-bottom: 1px solid #eee;
            letter-spacing: 2px; font-size: 8.5pt; color: #6b7280; }
.cover td { border: none; border-bottom: 1px solid #eee; }
.box { border: 1.5px solid #C9A227; background: #fffbea; padding: 9px 12px; margin: 10px 0;
       border-radius: 4px; page-break-inside: avoid; }
.box.red { border-color: #B3261E; background: #fff4f2; }
.box.green { border-color: #0E6B54; background: #f0faf6; }
.box b.h { display: block; letter-spacing: 1.5px; font-size: 8.8pt; margin-bottom: 4px; }
pre.code { white-space: pre-wrap; font-family: Menlo, Consolas, monospace; font-size: 8.6pt;
           background: #f4f5f8; border: 1px solid #d9dde5; padding: 7px 9px; margin: 6px 0 10px;
           page-break-inside: avoid; }
code { font-family: Menlo, Consolas, monospace; font-size: 8.8pt; background: #f4f5f8;
       padding: 0 3px; border-radius: 2px; }
ol.steps { padding-left: 20px; margin: 4px 0 10px; }
ol.steps li { margin: 3px 0; }
ul.ticks { list-style: none; padding-left: 4px; margin: 4px 0 10px; }
ul.ticks li { margin: 2px 0; }
ul.ticks li:before { content: '☐  '; }
.muted { color: #6b7280; }
.pb { page-break-before: always; }
.ok { color: #0E6B54; font-weight: 700; }
.no { color: #B3261E; font-weight: 700; }
.wip { color: #7A5B00; font-weight: 700; }
"""


def cover() -> str:
    return f"""
<div class='kicker'>DIA GOLD — JEWELLERY ERP · GO-LIVE GUIDE</div>
<h1>Server Update, O2D Google Sheet<br>aur Poori Tarah CRM Pe Shift</h1>
<table class='cover'>
<tr><th>KYA HAI</th><td>Client ke server (SERVER2) pe naya version lagana, O2D Google Sheet ko CRM
se jodna, aur purana software band karke poora kaam CRM pe laana — har step, kram se.</td></tr>
<tr><th>VERSION</th><td><b>{VERSION}</b> (isme: O2D Google Sheet sync, Raw Material Flow report,
Polki Avg Weight Chart, Parties to Tally, Software Update (cloud se update), negative stock block,
DiaGold25 import fix, WhatsApp ka chhota dispatch message)</td></tr>
<tr><th>KAUN KAREGA</th><td>Hum (TeamViewer se server pe) — jahan client ka kaam hai, wahan
<b>CLIENT</b> likha hai</td></tr>
<tr><th>TAIYAR KIYA</th><td>2 December 2026</td></tr>
</table>
<h3>Teen hisse, isi kram me</h3>
{table(["Hissa", "Kya", "Kab"], [
    ["<b>A</b>", "Naya version server aur office ke PCs pe", "Abhi (release ke baad) — safe, purana kaam chalta rahega"],
    ["<b>B</b>", "O2D Google Sheet ka setup server pe", "Setup abhi; <b>sync cut-over ke din se</b>"],
    ["<b>C</b>", "Purana software band, sab CRM pe (cut-over)", "Client ki di hui tarikh pe; usse pehle trial"],
], [9, 56, 35])}
{box("SABSE ZAROORI 3 BAATEIN", ticks([
    "Server pe kuch bhi badalne se pehle <b>backup</b> (A2). Bina backup aage nahi.",
    "Asli O2D sheet pe sync <b>sirf cut-over ke din</b> chalu karna — usse pehle CRM me adhoora data hai.",
    "Mac (test) wale CRM me <b>asli sheet ka link kabhi mat daalna</b> — test data asli sheet me chala jaayega.",
]), "red")}
"""


def part_a() -> str:
    return f"""
<h2 class='pb'>A. Naya version ({VERSION}) server pe lagana</h2>
<p>Ye update safe hai: data SQL Server me hai, app ke folder me nahi. Naye columns app pehli baar
khulte hi khud jod deti hai. O2D sync ki setting band rehti hai, to sheet me kuch nahi jaata.</p>

<h3><span class='n'>A1</span>Shuru karne se pehle</h3>
{ticks([
    "TeamViewer se SERVER2 khula hai.",
    "Server aur <b>office ke har PC</b> pe Dia Gold CRM <b>band</b> hai (kisi ki entry chal rahi na ho).",
    "Server pe internet chal raha hai (zip download ke liye).",
])}

<h3><span class='n'>A2</span>Backup (zaroori)</h3>
{steps([
    r"<code>C:\DiaGoldCRM\backup.bat</code> pe double-click — ek kaali window khul ke band hogi.",
    f"<code>{BAK}</code> kholo.",
    "Aaj ki date-time wali nayi file <code>DiaGoldCRM_YYYYMMDD.bak</code> dikhni chahiye. "
    "<b>Na dikhe to aage mat badho.</b>",
])}

<h3><span class='n'>A3</span>Naya version download</h3>
{steps([
    f"Server ke browser me ye link kholo (seedha download hoga):<br><code>{ZIP}</code>",
    "Sirf ye <b>ek zip</b> chahiye — release page pe \"Source code\" wali files <b>nahi</b>.",
    "Zip pe right-click → <b>Properties</b> → neeche <b>Unblock</b> tick → OK.",
])}

<h3><span class='n'>A4</span>Purane ke upar naya daalna</h3>
{steps([
    "Zip pe right-click → WinRAR <b>Extract files…</b> (ya Windows <b>Extract All…</b>).",
    r"Destination path me likho: <code>C:\DiaGoldCRM</code> → OK.",
    "\"Confirm file replace\" aaye to <b>Yes to All</b>.",
    "<b>server.ini</b> aur <b>backup.bat</b> zip me nahi hain — wo jaise the waise rahenge. "
    "<code>server.ini.example</code> ko server.ini mat samajhna.",
])}
{box("CHECK", ticks([
    r"<code>C:\DiaGoldCRM</code> ke andar seedha <code>DiaGoldCRM.exe</code> hai (kisi aur folder ke andar nahi).",
    "DiaGoldCRM.exe ki <b>Date modified</b> nayi (release ki) date hai. Folder ki date nahi badalti — wo normal hai.",
    "<code>server.ini</code> aur <code>backup.bat</code> wahin hain.",
]))}

<h3><span class='n'>A5</span>Pehli baar server pe hi chalao</h3>
{steps([
    "DiaGoldCRM.exe chalao. Pehli baar thoda time lagega (naye columns judte hain) — beech me band mat karna.",
    "\"Windows protected your PC\" → <b>More info → Run anyway</b>.",
    f"Login screen pe neeche <b>{VERSION}</b> likha ho.",
    "Dashboard pe asli numbers dikhein (Accounts ~552, Product SKUs ~11,675). Sample/khaali data "
    "dikhe = server.ini galat jagah hai → app band, A4 dobara dekho.",
])}

<h3><span class='n'>A6</span>2 minute ka check (kuch save nahi karna)</h3>
{table(["Screen", "Kya dekhna"], [
    ["Inventory ▸ Metal ▸ Adjustment", "Screen khule"],
    ["Inventory ▸ Metal ▸ Receipt → New", "Weight 40, Wastage % 0.800 → Wastage Wt 0.320"],
    ["Purchase ▸ Ready Items Purchase → New", "Supplier me 2-3 akshar → side me List of Supplier"],
    ["Manufacturing ▸ Issue → F5", "Add Row; Receive pe F5 Metal Return"],
    ["Tools ▸ O2D Google Sheet", "Screen khule (abhi kuch mat bharo — Hissa B)"],
    ["Inventory ▸ Reports ▸ Raw Material Flow", "Location wise Opening / Purchase / Uses / Closing"],
    ["Inventory ▸ Stone reports ▸ Polki Avg Weight Chart", "Har Polki size: chart vs asli average"],
    ["Tools ▸ Software Update", f"\"{VERSION} - up to date\""],
    ["Tools ▸ Option ▸ Inventory", "\"When a location would go below zero\" = <b>Block the save</b>"],
], [45, 55])}

{box("AAGE SE UPDATE — BINA ZIP KE", steps([
    f"{VERSION} ek baar is tarah haath se lagana hai. Uske baad naya version aane pe admin ko login ke "
    "thodi der baad message aata hai.",
    "Server pe (baaki PCs pe app band): <b>Tools ▸ Software Update ▸ Backup and Update Now</b> → Yes. "
    "CRM backup leta hai, naya version laata hai, band hoke files badalta hai (server.ini / backup.bat "
    "nahi chhoota) aur khud dobara khulta hai.",
    "Phir har PC pe wahi button. Internet chahiye.",
    "Pehli baar ye button chalaate waqt hum TeamViewer pe saath rahenge.",
]), "green")}

<h3><span class='n'>A7</span>Office ke baaki PCs</h3>
{steps([
    "Har PC pe app band → wahi zip (A3) → us PC ke DiaGoldCRM folder me <b>Yes to All</b> se extract.",
    "Us PC ka apna <code>server.ini</code> wahin rahe. Backup sirf server pe.",
    "App kholke dashboard ke wahi numbers dikhein.",
])}

<h3><span class='n'>A8</span>Kuch gadbad ho to</h3>
{ticks([
    "Error aaye: screenshot le lo, app band karo, humein bhejo.",
    "Purane version pe wapas: GitHub se pichhla zip (v0.14.2) le ke usi tarah Yes to All — data wahi rahega.",
    "Database restore (A2 wala .bak) <b>sirf hamare saath</b>, jab data me sach me problem ho.",
])}

<h3><span class='n'>A9</span>(Jab chahe) Purane software ke naye masters laana</h3>
<p>Client abhi purane software me nayi party / SKU bana raha hai. Unhe CRM me laane ke liye (jo pehle
se hai wo dobara nahi banta, kuch badalta nahi):</p>
{steps([
    "Tools ▸ Advance Options ▸ <b>Masters Excel</b> tab → <b>Import from Legacy DIAGOLD…</b>",
    "Legacy database: <code>Diagold26</code>. Login apne aap bhara hota hai.",
    "<b>\"Also load the opening stock\" tick MAT lagana</b> (wo sirf cut-over ke din — Hissa C).",
    "<b>Check (nothing saved)</b> → report padho → theek ho to <b>Import</b> → Yes.",
    r"<b>Save Report…</b> → <code>C:\DiaGoldCRM\legacy_import_&lt;date&gt;.txt</code>",
])}
"""


def part_b() -> str:
    flow = table(["CRM me ye entry hui", "Sheet me kya likha jaata hai", "Column"], [
        ["CAD / Caming / Casting / Ghat (HandMade) / Polish / Color / Setting / Puwai ka <b>Receive</b>",
         "Us step ki Actual date-time + <b>Done</b>", "P/Q, U/V, Z/AA, AE/AF, AO/AP, AT/AU, AY/AZ, BD/BE"],
        ["Job pe <b>Stone Issue</b> (polki / diamond)", "Assortment Polki / Diamond Done",
         "AJ/AK, CI/CJ"],
        ["Piece ka <b>Stock No</b> bana", "Tag No + Tag Done", "J, BH/BI"],
        ["Sale ka <b>Dispatch</b> (Ship Date)", "Parcel Done", "BL/BM"],
        ["Ghat / Setting ka Issue", "Karigar ka naam", "M, CC"],
        ["Har Done step", "Form tab me Done ki line, doer ke naam se (Doer Pending ke liye)",
         "Form tab A:E"],
    ], [38, 40, 22])
    mapping = table(["Step", "Doer naam (Form tab)", "CRM process (default)", "Pakka karna"], [
        ["CAD", "Gaurang Ji", "CAD", ""],
        ["Caming", "Sunil Ji", "CAMMING", ""],
        ["Casting", "Prahalad Ji", "CASTING", ""],
        ["Ghat", "Rajesh Ji", "HANDMADE", "<span class='wip'>Ghat = HandMade?</span>"],
        ["Polish", "Sunil Verma", "PREPOLISH", "<span class='wip'>PrePolish ya Final Polish?</span>"],
        ["Color (Utrai)", "Akash Ji", "COLOUR", ""],
        ["Setting", "Pooran Ji", "SETTING", ""],
        ["Puwai", "Subham Ji Puwai", "PUWAI", ""],
        ["Tag No.", "Chandrabhan Ji", "Stock No (apne aap)", ""],
        ["Parcel", "Subham Ji Parcel", "Dispatch (apne aap)", ""],
        ["Physical Stock Check", "Sharad Ji", "—", "<span class='no'>CRM me koi entry nahi</span>"],
        ["Job Card Scan / Cut &amp; Stone / Daank Polki", "—", "—",
         "<span class='no'>CRM me koi entry nahi</span>"],
    ], [24, 20, 24, 32])
    return f"""
<h2 class='pb'>B. O2D Google Sheet — server pe setup</h2>
<h3>Ye kaise kaam karta hai</h3>
<p>Ab tak har department wala phone app se \"Done\" dabata tha. Ab CRM me <b>Receive</b> (aur baaki
entries) hote hi, server pe khula CRM <b>har 5 minute</b> me sheet me khud likh deta hai. Sheet ke
apne formulas (Planned, Time Delay, Lead, Pending, Partywise) waise hi chalte rahte hain.</p>
{flow}
{box("CRM SHEET ME KYA NAHI KARTA", ticks([
    "<b>Nayi line nahi jodta.</b> Main tab ki lines order wali alag Google Sheet se aati hain "
    "(A–F, H, I formulas se) aur Job No (G) haath se bharta hai. CRM line <b>Job No se dhoondhta</b> hai.",
    "Formula wale columns (A–F, H, I, K, L, saare Lead, Priority, CRM Name, BX, CD) me "
    "<b>kabhi nahi likhta</b> — sync se pehle sheet padh ke khud bachata hai.",
    "Kuch mitata nahi. Internet na ho to agli baar bhejta hai — CRM ki entry kabhi nahi rukti.",
]), "green")}

<h3><span class='n'>B1</span>Google ka project (ho chuka)</h3>
{ticks([
    "Google Cloud project <b>diagold-o2d</b>, Google Sheets API on, robot (service account) bana:"
    f"<br><code>{ROBOT}</code>",
    "JSON key download hui — <b>password jaisi hai</b>: WhatsApp / email / git me kabhi nahi.",
    "<b>CLIENT</b> ka Gmail project me <b>Owner</b> (IAM ▸ Grant access ▸ Basic ▸ Owner) — client "
    "invite mail pe Accept kare. Isse project hamesha client ke control me rahega.",
])}

<h3><span class='n'>B2</span>CLIENT: asli sheet ka access</h3>
{steps([
    f"O2D Google Sheet → <b>Share</b> → <code>{ROBOT}</code> → <b>Editor</b> → \"Notify\" hata ke Send.",
    "<b>Data ▸ Protect sheets and ranges</b> → \"Form responses 3\" aur \"Form\" tab ke <b>har lock</b> "
    "pe → Change permissions → Custom → isi email ko editor me add → Done. (Lock hatana nahi — "
    "unke log waise hi roke rahenge.)",
])}
<p class='muted'>Lock me email na ho to sync ka message batata hai: \"The sheet has Form responses 3!AY3082
locked …\" — usi range me email add karo.</p>

<h3><span class='n'>B3</span>Key file server pe</h3>
{steps([
    r"TeamViewer ▸ <b>Files &amp; Extras ▸ File Transfer</b> se JSON key server ke <code>C:\DiaGoldCRM\</code> me.",
    "Server pe us file ka naam dekh lo (jaise <code>diagold-o2d-xxxxxxxx.json</code>).",
])}

<h3><span class='n'>B4</span>CRM me setting (server pe)</h3>
{table(["Field", "Kya daalna"], [
    ["Keep the O2D sheet up to date", "Abhi <b>khaali</b> — cut-over ke din tick (B6)"],
    ["Sheet link", "Asli O2D sheet ka link (browser address bar se)"],
    ["Google key file", r"Browse… → <code>C:\DiaGoldCRM\diagold-o2d-xxxx.json</code>"],
    ["Main tab / Form tab", "<code>Form responses 3</code> / <code>Form</code> (pehle se bhara)"],
    ["Jobs made from", "<b>Cut-over ki date</b> (dd-mm-yyyy) — usse pehle ke jobs nahi jaate"],
    ["Sync every", "5 min"],
    ["This PC (SERVER2) does the sync", "Abhi <b>khaali</b> — cut-over ke din tick"],
], [38, 62])}
{steps([
    "<b>Save</b> → <b>Test Connection</b>. Aana chahiye: \"Connected to “…O2D FMS…” as o2d-sync@…\".",
    "\"Tabs not found\" aaye = tab ka naam alag hai → Main/Form tab me sahi naam.",
    "Test Connection sheet me <b>kuch nahi likhta</b> — ye abhi chalana safe hai.",
])}

<h3><span class='n'>B5</span>Steps aur doer naam (screen ki table)</h3>
{mapping}
<p class='muted'>Table me \"Doer name\" aur \"CRM processes\" badal sakte ho (process code ya naam, comma se).
Jis step me process daala, wo us process ke Receive se Done hoga.</p>

<h3><span class='n'>B6</span>Cut-over ke din sync chalu karna</h3>
{steps([
    "Tools ▸ O2D Google Sheet: <b>Keep the O2D sheet up to date</b> ✓ aur <b>This PC (SERVER2) does the sync</b> ✓ → Save.",
    "<b>Sync Now</b> ek baar dabao → message padho (neeche ki table).",
    "Ab server pe CRM <b>khula rahe</b> to har 5 minute me khud sync hoga.",
])}
{box("APP BAND HONE PE BHI SYNC (OPTIONAL) — TASK SCHEDULER", steps([
    "Server pe <b>Task Scheduler</b> → Create Task → Name: <code>DiaGoldCRM O2D Sync</code> → "
    "\"Run whether user is logged on or not\" ✓.",
    "Triggers → New → Daily, \"Repeat task every\" <b>5 minutes</b>, for a duration of <b>Indefinitely</b>.",
    r"Actions → New → Program: <code>C:\DiaGoldCRM\DiaGoldCRM.exe</code>, Arguments: "
    r"<code>--o2d-sync</code>, Start in: <code>C:\DiaGoldCRM</code>.",
    "OK → Windows password. (Isse ek baar sync karke app band ho jaati hai — koi window nahi.)",
]))}

<h3><span class='n'>B7</span>Roz ka check — \"Last sync\" box</h3>
{table(["Message", "Matlab / kya karna"], [
    ["\"x job rows updated, y Done lines, z unchanged, 0 not on the sheet yet\"", "<span class='ok'>Sab theek</span>"],
    ["\"N jobs are not on the sheet yet: …\"", "Un jobs ki line sheet me nahi / Job No (G) nahi bhara. "
     "Job No bharte hi agle sync me likh dega."],
    ["\"The sheet has … locked\"", "B2 ka lock wala step us range ke liye karo"],
    ["\"Could not reach Google (internet?)\"", "Server ka internet. Kuch nahi khota — internet aate hi bhejega"],
    ["\"Google key file not found\"", "B3/B4: key ka path galat"],
    ["\"Google said 403\"", "Sheet robot email ke saath Editor share nahi (B2)"],
], [45, 55])}

<h3><span class='n'>B8</span>Kabhi mat karna</h3>
{ticks([
    "Mac / test wale CRM me asli sheet ka link daal ke Sync Now.",
    "Sheet ke A–F, H, I, K, Lead columns me haath se likhna (formula toot ke #REF! — pura column khaali).",
    "<b>Send Everything Again</b> asli sheet pe — sirf tab jab sheet ko purane version pe restore kiya ho "
    "(warna Form tab me Done lines do baar).",
    "Do PCs pe \"This PC does the sync\" — sirf SERVER2.",
])}

<h3><span class='n'>B9</span>CLIENT se pakka karna (sync chalu karne se pehle)</h3>
{steps([
    "Polish = PrePolish ya Final Polish? Ghat = HandMade?",
    "Physical Stock Check (Sharad Ji), Job Card Scan, Cut &amp; Stone (Akash Ji), Daank Polki (Harish Ji) — "
    "CRM me kis entry se Done maane?",
    "Naye order ki line aur Job No sheet me kaise aayenge, jab order CRM me banega? (Line abhi alag order "
    "sheet se aati hai.) Us order sheet me bhi CRM likhe? — to uska access.",
    "Assortment / Color / Setting ki Done date ab tak ek doosri sheet (Completion sheets) se aati thi — "
    "ab CRM likhega; wo sheet band kar sakte hain?",
])}
"""


def part_c() -> str:
    what = table(["Kya", "Kahan se", "Status"], [
        ["Party, SKU, Stone, Metal, Karigar, Process, Users (masters)", "Diagold26",
         "<span class='ok'>Aa chuka</span> (12 &amp; 26 Nov) — A9 se dobara bhi"],
        ["Ready stock (piece, stone, metal — location wise)", "Diagold26 opening",
         "<span class='wip'>Bana hai</span> — cut-over ke din tick se"],
        ["Pending orders (deliver nahi hue)", "Diagold26", "<span class='no'>Banana hai</span>"],
        ["Chalu jobs (WIP): kis karigar ke paas, kis step pe, kitna wt", "Diagold26",
         "<span class='no'>Banana hai</span>"],
        ["Karigar ka metal balance", "Diagold26", "<span class='no'>Banana hai</span>"],
        ["Party ka baaki (amount + fine)", "Diagold26", "<span class='no'>Banana hai</span>"],
        ["Approval pe gaya / aaya maal", "Diagold26", "<span class='no'>Banana hai</span>"],
    ], [50, 18, 32])
    return f"""
<h2 class='pb'>C. Purana software band — poora kaam CRM pe (cut-over)</h2>
<p>Purani <b>har entry</b> laana zaroori nahi. Cut-over ke din ki <b>halat</b> laani hai: kya pending
hai, kiske paas kya hai, kiska kitna baaki hai, stock kitna hai. Purani history purane software me
<b>dekhne</b> ke liye rahegi (usme nayi entry nahi).</p>
{what}

<h3><span class='n'>C1</span>Taaza backup hamare paas (pehla kaam)</h3>
<p>Mere paas 31 March ka backup hai — usme orders / jobs ke tables khaali hain. Server pe
<b>SSMS</b> → New Query:</p>
{code(f"""BACKUP DATABASE Diagold26
TO DISK = '{BAK}\\Diagold26_live.bak'
WITH COPY_ONLY, INIT;""")}
{steps([
    "<code>COPY_ONLY</code> — purane software ke apne backup pe koi asar nahi.",
    "File (~600 MB) TeamViewer ▸ File Transfer se Mac pe.",
])}

<h3><span class='n'>C2</span>Import banana (hum — 3 se 5 din)</h3>
<p>Backup se pending orders, WIP jobs, karigar metal, party baaki, approval padh ke CRM me laane ka import.
Ye \"Import from Legacy\" window me hi judega (opening stock ki tarah tick + date), \"Check (nothing saved)\"
ke saath. Mac pe poora test.</p>

<h3><span class='n'>C3</span>Trial — server pe alag test database (client ke saath)</h3>
{steps([
    "SSMS me test database:",
])}
{code("""CREATE DATABASE DiaGoldCRM_Trial;
GO
USE DiaGoldCRM_Trial;
CREATE USER diagold_app FOR LOGIN diagold_app;
ALTER ROLE db_owner ADD MEMBER diagold_app;""")}
{steps([
    r"<code>C:\DiaGoldCRM</code> ko copy karke <code>C:\DiaGoldCRM_Trial</code> banao.",
    r"<code>C:\DiaGoldCRM_Trial\server.ini</code> me sirf <code>DatabaseName=DiaGoldCRM_Trial</code> karo. "
    "<b>Asli folder ka server.ini mat chhuna.</b>",
    r"<code>C:\DiaGoldCRM_Trial\DiaGoldCRM.exe</code> chalao → app naye khaali database me tables banayegi.",
    "Tools ▸ Advance Options ▸ Masters Excel ▸ Import from Legacy → masters + opening stock + naye imports "
    "(trial ki date se).",
    "<b>CLIENT</b> purane software ki reports se milaaye (neeche ki list). Farak → hum theek karke dobara.",
])}
{table(["Purane software ki report", "CRM me milaao"], [
    ["Pending order list", "Order ▸ pending orders"],
    ["Karigar wise metal balance", "Worker Balance / Worker Metal Ledger"],
    ["Party outstanding", "Accounts ▸ Outstanding"],
    ["Ready stock (location wise)", "Stock View / Item Search"],
    ["WIP (karigar ke paas jobs)", "WIP Register / Department Pending"],
], [50, 50])}
<p class='muted'>Trial wala folder aur database cut-over ke baad mita sakte hain.</p>

<h3><span class='n'>C4</span>Cut-over ka din — checklist</h3>
<p><b>Shaam (kaam band hone ke baad)</b></p>
{ticks([
    "Purane software me aakhri entry ho gayi — sab users ko bata do, <b>ab purane me entry nahi</b>.",
    "C1 wala backup dobara (aaj ka) — <code>Diagold26_cutover.bak</code>.",
    r"CRM ka backup — <code>C:\DiaGoldCRM\backup.bat</code>.",
])}
<p><b>Raat / usi shaam (hum)</b></p>
{ticks([
    "Tools ▸ Advance Options ▸ Masters Excel ▸ Import from Legacy → <b>Check</b> → report dekho.",
    "\"Also load the opening stock\" ✓ + <b>cut-over ki date</b> + naye imports (orders, WIP, balances) ✓ → <b>Import</b>.",
    r"Save Report → <code>C:\DiaGoldCRM\legacy_import_cutover.txt</code>.",
    "C3 ki report list se milaao (pending orders, karigar balance, party baaki, stock).",
    "O2D: B4 me \"Jobs made from\" = cut-over date; B6 ke dono tick → Sync Now → message theek.",
])}
<p><b>Agli subah</b></p>
{ticks([
    "Sab PCs pe sirf CRM. Purana software sirf dekhne ke liye (ho sake to wahan users ko read-only).",
    "Har user apne login se — <b>Manage Users &amp; Rights</b> me har user ki screens set (client ki list se).",
    "Pehle din hum TeamViewer pe saath: pehla order, issue, receive, sale — aur O2D sheet me date aati dikhe.",
])}

<h3><span class='n'>C5</span>Cut-over ke baad pehla hafta</h3>
{ticks([
    "Roz shaam: O2D \"Last sync\" box theek; koi \"not on the sheet yet\" ho to Job No sheet me.",
    "Roz raat 11 baje ka backup bana (Backup folder me nayi .bak).",
    "Hafte me ek baar .bak <b>pen drive / doosri PC</b> pe copy.",
    "SERVER2 aur office router/switch pe <b>UPS</b>.",
    "Koi galti / farak — screenshot ke saath humein; purane software se milaan ke liye wo chalu rahega.",
])}

<h3><span class='n'>C6</span>CLIENT se chahiye</h3>
{table(["#", "Kya", "Kyun"], [
    ["1", "<b>Cut-over ki tarikh</b> (mahine ki 1 tarikh achhi)", "Us din purane me entry band"],
    ["2", "Trial ke liye 2–3 din pehle ka samay + reports milaane wala insaan", "C3"],
    ["3", "Approval pe gaya / aaya maal abhi hai?", "Import me lena hai ya nahi"],
    ["4", "Purane software me minus (negative) stock — zero karein ya gin ke daalein?", "Opening stock"],
    ["5", "Har user ki list — kaun kaunsi entry karega", "User rights"],
    ["6", "O2D: B2 (share + lock) aur B9 ke jawab", "Sheet sync"],
], [5, 60, 35])}
"""


def appendix() -> str:
    return f"""
<h2 class='pb'>Zaroori jagah aur link</h2>
{table(["Kya", "Kahan"], [
    ["App folder (server + har PC)", r"<code>C:\DiaGoldCRM</code>"],
    ["Database server", r"<code>SERVER2\ERP</code> — CRM: <code>DiaGoldCRM</code>, purana: <code>Diagold26</code>"],
    ["Server backups", f"<code>{BAK}</code> (roz 23:00 — Task Scheduler \"DiaGoldCRM Daily Backup\")"],
    ["Naya version zip", f"<code>{ZIP}</code>"],
    ["O2D robot email", f"<code>{ROBOT}</code>"],
    ["O2D key file (server)", r"<code>C:\DiaGoldCRM\diagold-o2d-xxxx.json</code> — kisi ko mat bhejna"],
    ["O2D setting", "CRM ▸ Tools ▸ O2D Google Sheet"],
    ["Purane se import", "CRM ▸ Tools ▸ Advance Options ▸ Masters Excel ▸ Import from Legacy DIAGOLD"],
    ["Google project", "console.cloud.google.com → project <b>diagold-o2d</b>"],
    ["Parties to Tally", "CRM ▸ Tools ▸ Advance Options ▸ Masters Excel ▸ Parties to Tally… — XML file "
     "(Tally: Import ▸ Masters) ya seedha Tally (port 9000)"],
    ["Software Update", "CRM ▸ Tools ▸ Software Update (sirf admin, Windows app)"],
], [30, 70])}
<h3>Internet chala jaaye to?</h3>
<p>CRM internet use nahi karta — office ke network se SERVER2 ke SQL Server se judta hai. Internet jaane
pe sirf O2D sheet ka sync aur WhatsApp message rukte hain; internet aate hi chal padte hain. Entry pe
koi asar nahi. Office ka network / router band ho to PCs server tak nahi pahunchte — tab entry server
pe hi.</p>
"""


def build_html() -> str:
    return (f"<!doctype html><html><head><meta charset='utf-8'><style>{CSS}</style></head><body>"
            + cover() + part_a() + part_b() + part_c() + appendix() + "</body></html>")


def main() -> None:
    from PySide6.QtCore import QMarginsF, QUrl
    from PySide6.QtGui import QPageLayout, QPageSize
    from PySide6.QtWebEngineCore import QWebEnginePage
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication(sys.argv[:1])
    page = QWebEnginePage()
    done: dict[str, bool] = {}

    def loaded(ok: bool) -> None:
        layout = QPageLayout(QPageSize(QPageSize.PageSizeId.A4), QPageLayout.Orientation.Portrait,
                             QMarginsF(14, 16, 14, 18), QPageLayout.Unit.Millimeter)
        page.printToPdf(str(OUT), layout)

    def printed(path: str, ok: bool) -> None:
        done["ok"] = ok
        app.quit()
    page.loadFinished.connect(loaded)
    page.pdfPrintingFinished.connect(printed)
    tmp = Path(tempfile.mkdtemp()) / "golive.html"
    tmp.write_text(build_html(), encoding="utf-8")
    page.load(QUrl.fromLocalFile(str(tmp)))
    app.exec()
    print(("Wrote " if done.get("ok") else "FAILED ") + str(OUT))


if __name__ == "__main__":
    main()
