"use strict";
/* ============================================================
   TNCSC ID Card Studio — front end
   The ID card is drawn as SVG in a 350 × 555 design space
   (CR-80 portrait). Positions were measured from the reference
   front/back screenshots; texts with a fixed width use SVG
   textLength so they land on the same pixels on every machine.
   ============================================================ */

const FIELDS = ["name","designation","ecpf_no","address_line1","address_line2","address_taluk","address_district","address_pincode","contact_no1","contact_no2","blood_group","dob","aadhaar_no","photo_path","signature_path"];
const LABELS = {name:"Employee full name",designation:"Designation",ecpf_no:"ECPF number",address_line1:"Door / street",address_line2:"Area / village",address_taluk:"Taluk",address_district:"District",address_pincode:"Pincode",contact_no1:"Primary mobile",contact_no2:"Alternate mobile",blood_group:"Blood group",dob:"Date of birth",aadhaar_no:"Aadhaar number",photo_path:"Photo path",signature_path:"Signature path"};
let REGIONS = {name:[.415,.142,.565,.047],designation:[.415,.208,.565,.047],ecpf_no:[.373,.276,.311,.049],address_line1:[.414,.357,.566,.054],address_line2:[.414,.395,.566,.04],address_taluk:[.414,.423,.566,.041],address_district:[.414,.451,.566,.042],address_pincode:[.518,.469,.38,.041],contact_no1:[.415,.499,.34,.042],contact_no2:[.415,.531,.34,.041],blood_group:[.33,.559,.34,.048],dob:[.415,.615,.34,.054],aadhaar_no:[.36,.676,.57,.08],photo_path:[.004,.013,.16,.15],signature_path:[.53,.86,.31,.07]};

/* ---------- card artwork constants ---------- */
const ASSET = "/assets/card/";
const CARD = {
  w: 350, h: 555,
  // [text, centre-x, baseline-y, measured width]  (white bold, 11.2px)
  issuer: [
    ["TAMIL NADU CIVIL",               180,   34.5, 100],
    ["SUPPLIES CORPORATION",           179.5, 48,   144],
    ["CHENNAI - NORTH",                180,   61.5, 101],
    ["9, Conron Smith Road,",          174.2, 75,   119],
    ["Gopalapuram, Chennai - 600 086.",174.5, 88.5, 175],
    ["Ph : 2835 1504 / 14 / 65",       175.5, 102,  122]
  ],
  authority: "DRO / Senior Regional Manager",
  backNote: ["The responsibility of a preservation of the I.D.", "Card is on the Card Holder It is not Transferable"]
};
// Shown until a form is imported or any field is typed, so the layout can be judged straight away.
const DEMO_RECORD = {name:"A. Sample Name",designation:"Packer",ecpf_no:"000000",address_line1:"No. 1, Sample Street,",address_line2:"Sample Nagar (po),",address_taluk:"Sample Taluk",address_district:"Sample District",address_pincode:"600000",contact_no1:"9000000000",contact_no2:"",blood_group:"O +ve",dob:"01/01/1990",aadhaar_no:"000000000000",photo_path:"",signature_path:""};
const BACK_FIELDS = new Set(["address_line1","address_line2","address_taluk","address_district","address_pincode","contact_no1","contact_no2","blood_group","dob","aadhaar_no"]);

/* ---------- state ---------- */
let current = Object.fromEntries(FIELDS.map(k=>[k,""]));
let cardColor = "blue", previousPacker = false;
let hasScan = false, saveTimer, previewTimer, cropTimer, dirty = false, editVersion = 0, previewVersion = 0, saving = Promise.resolve();
let mediaTag = Date.now(), view = "flip", isDemo = false, lastValues = {};
const overrides = {photo:null, signature:null};
// Measured on 16 real forms: below 0.96 recognizer confidence, two in three values were wrong; above it, 1 in 33.
const CHECK_BELOW = 0.96;
let toCheck = new Set();
function flagLowConfidence(extraction){
  const conf = (extraction && extraction.confidence) || {};
  toCheck = new Set(Object.keys(conf).filter(k => conf[k] < CHECK_BELOW && el(k) && el(k).value.trim()));
  validate();
}
const el = id => document.getElementById(id);
const reduceMotion = matchMedia("(prefers-reduced-motion: reduce)").matches;
const esc = s => String(s).replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;").replace(/"/g,"&quot;");

/* ---------- api + feedback ---------- */
async function api(path, data, raw=false){
  const options = {method:"POST", headers:{"X-App-Token":window.APP_TOKEN}};
  if(raw){options.body = data.bytes; options.headers["X-Filename"] = data.filename;}
  else{options.headers["Content-Type"] = "application/json"; options.body = JSON.stringify(data);}
  const response = await fetch(path, options);
  if(!response.ok){let message; try{message = (await response.json()).error;}catch{message = response.statusText;} throw new Error(message || "Request failed");}
  return response;
}
function status(text){
  const s = el("status"); s.textContent = text;
  s.dataset.tone = /(…|\.\.\.)$/.test(text) ? "busy" : /fail|lost|error|correct|unable|denied/i.test(text) ? "warn" : "ok";
}
function note(text){el("extraction-note").textContent = text;}
let toastTimer;
function toast(text){const t = el("toast"); t.textContent = text; t.classList.add("show"); clearTimeout(toastTimer); toastTimer = setTimeout(()=>t.classList.remove("show"), 2600);}
async function withState(button, job){
  if(button.dataset.state) return;
  button.dataset.state = "loading";
  let ok = false;
  try{ok = await job();}finally{
    if(ok !== false){button.dataset.state = "done"; setTimeout(()=>{delete button.dataset.state;}, 1100);}
    else delete button.dataset.state;
  }
}

/* ============================================================
   CARD RENDERING
   ============================================================ */
function frontSVG(){
  const issuer = CARD.issuer.map(([t,cx,y,w]) =>
    `<text x="${(cx-w/2).toFixed(1)}" y="${y}" font-size="11.2" font-weight="700" fill="#fff" textLength="${w}" lengthAdjust="spacingAndGlyphs">${esc(t)}</text>`).join("");
  return `<svg class="idcard" data-side="front" data-color="green" viewBox="0 0 ${CARD.w} ${CARD.h}" xmlns="http://www.w3.org/2000/svg" role="img" aria-label="Front of the employee ID card">
  <defs><clipPath id="photo-clip"><rect x="112" y="136" width="126" height="169" rx="7.4"/></clipPath></defs>
  <rect width="${CARD.w}" height="${CARD.h}" fill="#fff"/>
  <rect class="c-fill" width="${CARD.w}" height="121"/>
  <image href="${ASSET}emblem_left.png" x="16" y="25" width="63" height="71"/>
  <image href="${ASSET}emblem_right.png" x="267" y="29" width="58" height="65"/>
  ${issuer}
  <rect class="c-stroke" x="111" y="135" width="128" height="171" rx="8.5" fill="#cfe8f2" stroke-width="2.2"/>
  <image data-media="photo" data-default="${ASSET}default_photo.jpg" href="${ASSET}default_photo.jpg" x="112" y="136" width="126" height="169" preserveAspectRatio="xMidYMid slice" clip-path="url(#photo-clip)"/>
  <text data-bind="name" class="c-fill" x="170.5" y="339" text-anchor="middle" font-size="21" font-weight="700"></text>
  <text data-bind="designation" class="c-fill" x="170.5" y="373" text-anchor="middle" font-size="21" font-weight="700"></text>
  <text data-bind="ecpf" class="c-fill" x="170.5" y="408" text-anchor="middle" font-size="21" font-weight="700"></text>
  <image href="${ASSET}default_signature.png" x="212" y="449" width="100" height="40" preserveAspectRatio="xMidYMid meet" style="mix-blend-mode:multiply"/>
  <rect class="c-fill" y="491" width="${CARD.w}" height="21"/>
  <text x="196" y="504.5" font-size="12.5" font-weight="700" fill="#fff" textLength="103" lengthAdjust="spacingAndGlyphs">Issuing Authority</text>
  <text class="c-fill" x="136" y="524.2" font-size="13.4" textLength="194" lengthAdjust="spacingAndGlyphs">${esc(CARD.authority)}</text>
  <rect x=".5" y=".5" width="${CARD.w-1}" height="${CARD.h-1}" fill="none" stroke="#1d2420" stroke-width="1"/>
  <g class="hits">
    <rect class="hit" data-f="name" x="20" y="319" width="301" height="28" rx="4"/>
    <rect class="hit" data-f="designation" x="20" y="353" width="301" height="28" rx="4"/>
    <rect class="hit" data-f="ecpf_no" x="20" y="388" width="301" height="28" rx="4"/>
    <rect class="hit" data-f="photo_path" data-drop="photo" x="107" y="131" width="136" height="180" rx="9"/>
  </g>
</svg>`;
}
function backSVG(){
  const labels = [["Address",97,62],["Contact No.",230,89],["Blood Group",287,95],["Date of Birth",325,93],["Aadhar No.",363,85]];
  const rows = labels.map(([t,y,w]) => `<text x="28" y="${y}" font-size="16.8" fill="#333233" stroke="#333233" stroke-width=".25" textLength="${w}" lengthAdjust="spacingAndGlyphs">${t}</text><text x="146" y="${y}" font-size="16.8" fill="#414041">:</text>`).join("");
  const note = CARD.backNote.map((t,i) => `<text x="40" y="${[502,519][i]}" font-size="11.6" font-weight="700" fill="#fff" textLength="266" lengthAdjust="spacingAndGlyphs">${esc(t)}</text>`).join("");
  return `<svg class="idcard" data-side="back" data-color="green" viewBox="0 0 ${CARD.w} ${CARD.h}" xmlns="http://www.w3.org/2000/svg" role="img" aria-label="Back of the employee ID card">
  <rect width="${CARD.w}" height="${CARD.h}" fill="#fff"/>
  <rect class="c-fill" width="${CARD.w}" height="57"/>
  ${rows}
  <g id="addr-lines" transform="matrix(.955 0 0 1 7.155 0)"></g>
  <text data-bind="contact" x="159" y="230" font-size="16.8" class="c-fill val" transform="matrix(.955 0 0 1 7.155 0)"></text>
  <text data-bind="blood" x="159" y="287" font-size="16.8" class="c-fill val" transform="matrix(.955 0 0 1 7.155 0)"></text>
  <text data-bind="dob" x="159" y="325" font-size="16.8" class="c-fill val" transform="matrix(.955 0 0 1 7.155 0)"></text>
  <text data-bind="aadhaar" x="159" y="363" font-size="16.8" class="c-fill val" transform="matrix(.955 0 0 1 7.155 0)"></text>
  <text id="probe" x="0" y="0" font-size="16.8" visibility="hidden"> </text>
  <image data-media="signature" data-default="${ASSET}default_signature_back.png" href="${ASSET}default_signature_back.png" x="162" y="429" width="159" height="40" preserveAspectRatio="xMidYMid meet" style="mix-blend-mode:multiply"/>
  <text class="c-fill" x="199" y="482" font-size="12.5" font-weight="700" textLength="122" lengthAdjust="spacingAndGlyphs">Holder’s Signature</text>
  <rect class="c-fill" y="489" width="${CARD.w}" height="66"/>
  ${note}
  <rect x=".5" y=".5" width="${CARD.w-1}" height="${CARD.h-1}" fill="none" stroke="#1d2420" stroke-width="1"/>
  <g class="hits">
    <rect class="hit" data-f="address_line1 address_line2 address_taluk address_district address_pincode" x="20" y="80" width="324" height="130" rx="4"/>
    <rect class="hit" data-f="contact_no1 contact_no2" x="20" y="211" width="324" height="25" rx="4"/>
    <rect class="hit" data-f="blood_group" x="20" y="268" width="324" height="25" rx="4"/>
    <rect class="hit" data-f="dob" x="20" y="306" width="324" height="25" rx="4"/>
    <rect class="hit" data-f="aadhaar_no" x="20" y="344" width="324" height="25" rx="4"/>
    <rect class="hit" data-f="signature_path" data-drop="signature" x="158" y="425" width="168" height="48" rx="4"/>
  </g>
</svg>`;
}

/* text helpers */
const fmtDob = v => v.replace(/\//g, ".");
const fmtBlood = v => { const m = /^([A-Za-z0-9]+)\s*([+-])\s*ve$/i.exec(v.trim()); return m ? `‘${m[1].toUpperCase()}’ ${m[2]}ve` : v; };
const fmtAadhaar = v => { const d = v.replace(/\s+/g,""); return /^\d{12}$/.test(d) ? d.replace(/(\d{4})(?=\d)/g,"$1 ") : v; };
const withComma = s => s.replace(/[,.\s]+$/,"") + ",";
const withTag = (s, tag) => new RegExp(`\\(\\s*${tag}\\s*\\)`, "i").test(s) ? s : `${s} (${tag})`;

function setText(svg, bind, value, placeholder, maxWidth){
  const node = svg.querySelector(`[data-bind="${bind}"]`); if(!node) return;
  const has = !!value;
  node.textContent = has ? value : placeholder;
  node.classList.toggle("ph", !has);
  node.removeAttribute("textLength"); node.removeAttribute("lengthAdjust");
  if(maxWidth){
    const w = node.getComputedTextLength ? node.getComputedTextLength() : 0;
    if(w > maxWidth){node.setAttribute("textLength", maxWidth); node.setAttribute("lengthAdjust", "spacingAndGlyphs");}
  }
}
function wrapText(probe, text, max){
  const width = t => { probe.textContent = t; const w = probe.getComputedTextLength(); return w || t.length * 8.6; };
  const lines = []; let line = "";
  for(const word of text.split(/\s+/).filter(Boolean)){
    const test = line ? `${line} ${word}` : word;
    if(line && width(test) > max){lines.push(line); line = word;} else line = test;
  }
  if(line) lines.push(line);
  return lines;
}
function displayRecord(){
  const r = formRecord();
  const empty = FIELDS.filter(k => !k.endsWith("_path")).every(k => !r[k].trim());
  isDemo = empty && !hasScan;
  el("demo-chip").hidden = !isDemo;
  return isDemo ? DEMO_RECORD : r;
}
function renderCards(changedKey){
  const r = displayRecord();
  const front = el("front-mount").querySelector("svg"), back = el("back-mount").querySelector("svg");
  if(!front || !back) return;
  front.dataset.color = back.dataset.color = cardColor;
  const v = k => (r[k] || "").trim();

  setText(front, "name", v("name").toUpperCase(), "EMPLOYEE NAME", 300);
  setText(front, "designation", v("designation").toUpperCase(), "DESIGNATION", 300);
  setText(front, "ecpf", v("ecpf_no") ? `ECPF No. : ${v("ecpf_no")}` : "", "ECPF No. : 000000", 300);

  const contact = [v("contact_no1"), v("contact_no2")].filter(Boolean).join(", ");
  setText(back, "contact", contact, "Mobile number", 190);
  setText(back, "blood", v("blood_group") ? fmtBlood(v("blood_group")) : "", "Blood group", 180);
  setText(back, "dob", v("dob") ? fmtDob(v("dob")) : "", "DD.MM.YYYY", 180);
  setText(back, "aadhaar", v("aadhaar_no") ? fmtAadhaar(v("aadhaar_no")) : "", "0000 0000 0000", 180);

  // address block: wrapped lines, 19.4px pitch, same baselines as the reference card
  const probe = back.querySelector("#probe"), group = back.querySelector("#addr-lines");
  const parts = [];
  if(v("address_line1")) parts.push(withComma(v("address_line1")));
  if(v("address_line2")) parts.push(withComma(v("address_line2")));
  if(v("address_taluk")) parts.push(withComma(withTag(v("address_taluk"), "tk")));
  if(v("address_district")) parts.push(withComma(withTag(v("address_district"), "dt")));
  let lines = parts.flatMap(p => wrapText(probe, p, 190));
  if(v("address_pincode")) lines.push(`Pincode : ${v("address_pincode")}.`);
  const empty = !lines.length;
  if(empty) lines = ["Address"];
  lines = lines.slice(0, 7);
  const pitch = lines.length > 6 ? 18.1 : 19.4;
  group.innerHTML = lines.map((l, i) => `<text x="159" y="${(97 + i * pitch).toFixed(1)}" font-size="16.8" class="${empty ? "ph" : "c-fill val"}">${esc(l)}</text>`).join("");

  if(changedKey && !isDemo) flashField(changedKey);
}
function flashField(key){
  document.querySelectorAll(`.hit[data-f~="${key}"]`).forEach(h => {h.classList.remove("flash"); void h.getBoundingClientRect(); h.classList.add("flash");});
}
function setActive(key){
  document.querySelectorAll(".hit.on").forEach(h => h.classList.remove("on"));
  if(key) document.querySelectorAll(`.hit[data-f~="${key}"]`).forEach(h => h.classList.add("on"));
}

/* ---------- stage: flip / views / tilt ---------- */
function setSide(side){
  const stage = el("stage"); stage.dataset.side = side;
  el("tab-front").setAttribute("aria-selected", side === "front");
  el("tab-back").setAttribute("aria-selected", side === "back");
}
function setView(next){
  view = next; const stage = el("stage"); stage.dataset.view = next;
  el("proof").hidden = next !== "proof";
  if(next === "proof") preview(); else requestAnimationFrame(() => renderCards());
}
function initStage(){
  el("front-mount").innerHTML = frontSVG();
  el("back-mount").innerHTML = backSVG();
  document.querySelectorAll('input[name="view"]').forEach(r => r.addEventListener("change", () => r.checked && setView(r.value)));
  el("tab-front").onclick = () => setSide("front");
  el("tab-back").onclick = () => setSide("back");
  el("flip").onclick = () => setSide(el("stage").dataset.side === "front" ? "back" : "front");
  const scene = el("card-scene"), flipper = el("flipper");
  flipper.addEventListener("click", e => { if(view === "flip" && !e.target.closest("[data-drop]")) el("flip").click(); });
  if(!reduceMotion){
    scene.addEventListener("pointermove", e => {
      if(view !== "flip" || e.pointerType === "touch") return;
      const b = flipper.getBoundingClientRect();
      const x = Math.min(1, Math.max(0, (e.clientX - b.left) / b.width)), y = Math.min(1, Math.max(0, (e.clientY - b.top) / b.height));
      flipper.classList.add("tracking");
      flipper.style.setProperty("--ry", `${((x - .5) * 14).toFixed(2)}deg`);
      flipper.style.setProperty("--rx", `${(-(y - .5) * 10).toFixed(2)}deg`);
      const sx = el("stage").dataset.side === "back" ? 100 - x * 100 : x * 100;
      document.querySelectorAll(".card-mount").forEach(m => {m.style.setProperty("--mx", `${sx}%`); m.style.setProperty("--my", `${y * 100}%`);});
    });
    scene.addEventListener("pointerleave", () => {flipper.classList.remove("tracking"); flipper.style.setProperty("--ry", "0deg"); flipper.style.setProperty("--rx", "0deg");});
  }
  // drag an image straight onto the photo or signature area
  const stage = el("stage");
  stage.addEventListener("dragover", e => {
    const t = e.target.closest && e.target.closest("[data-drop]");
    if(t && [...(e.dataTransfer?.types || [])].includes("Files")){e.preventDefault(); document.querySelectorAll(".hit.drop").forEach(h => h.classList.remove("drop")); document.querySelectorAll(`.hit[data-drop="${t.dataset.drop}"]`).forEach(h => h.classList.add("drop"));}
  });
  stage.addEventListener("dragleave", e => { if(!stage.contains(e.relatedTarget)) document.querySelectorAll(".hit.drop").forEach(h => h.classList.remove("drop")); });
  stage.addEventListener("drop", e => {
    const t = e.target.closest && e.target.closest("[data-drop]");
    document.querySelectorAll(".hit.drop").forEach(h => h.classList.remove("drop"));
    if(t && e.dataTransfer.files[0]){e.preventDefault(); setOverride(t.dataset.drop, e.dataTransfer.files[0]);}
  });
}

/* ============================================================
   PHOTO / SIGNATURE SOURCES
   priority: replacement  >  scan crop from the backend  >  bundled default
   ============================================================ */
function pickFirst(urls){
  return new Promise(resolve => {
    let i = 0;
    const next = () => {
      if(i >= urls.length) return resolve(urls[urls.length - 1]);
      const img = new Image(); img.onload = () => resolve(urls[i]); img.onerror = () => {i++; next();}; img.src = urls[i];
    };
    next();
  });
}
async function applyMedia(){
  const tag = mediaTag;
  const sourcesFor = (kind, fallback) => overrides[kind] ? [overrides[kind]] : [...(hasScan ? [`/api/media/${kind}?t=${tag}`] : []), fallback];
  for(const node of document.querySelectorAll("[data-media]")){
    const kind = node.dataset.media;
    pickFirst(sourcesFor(kind, node.dataset.default)).then(url => {if(tag === mediaTag) node.setAttribute("href", url);});
  }
  for(const kind of ["photo","signature"]){
    const fallback = kind === "photo" ? `${ASSET}default_photo.jpg` : `${ASSET}default_signature.png`;
    pickFirst(sourcesFor(kind, fallback)).then(url => {if(tag === mediaTag) el(`${kind}-preview`).src = url;});
  }
}
async function setOverride(kind, file){
  if(!file || !file.type.startsWith("image/")){status("Choose an image file"); toast("That file is not an image."); return;}
  if(file.size > 12 * 1024 * 1024){status("Image is too large (12 MB max)"); return;}
  status(`Uploading ${kind}…`);
  try{
    const bytes = await file.arrayBuffer();
    const response = await fetch("/api/media/replace", {method:"POST", headers:{"X-App-Token":window.APP_TOKEN, "X-Kind":kind}, body:bytes});
    if(!response.ok){let msg; try{msg = (await response.json()).error;}catch{msg = response.statusText;} throw new Error(msg || "Upload failed");}
    const result = await response.json();
    current = result.record;
    el("photo_path").value = current.photo_path; el("signature_path").value = current.signature_path;
    if(overrides[kind]) URL.revokeObjectURL(overrides[kind]);
    overrides[kind] = URL.createObjectURL(file);
    mediaTag++; applyMedia(); syncOverrideUI(); validate(); schedulePreview();
    setSide(kind === "signature" ? "back" : "front");
    status(`${kind === "photo" ? "Photo" : "Signature"} replaced`);
    toast(`${kind === "photo" ? "Photo" : "Signature"} saved for preview & export.`);
  }catch(error){status(error.message); toast(error.message);}
}
function clearOverride(kind){
  if(overrides[kind]) URL.revokeObjectURL(overrides[kind]);
  overrides[kind] = null; syncOverrideUI();
  if(hasScan) saveCrops(); else{mediaTag++; applyMedia();}
}
function syncOverrideUI(){
  for(const kind of ["photo","signature"]){
    const b = el(`${kind}-replace`), on = !!overrides[kind];
    b.textContent = on ? `Use scan ${kind}` : `Replace ${kind}`;
  }
  el("override-note").hidden = !(overrides.photo || overrides.signature);
}

/* ============================================================
   FORM, VALIDATION, SAVE  (behaviour unchanged)
   ============================================================ */
function formRecord(){return Object.fromEntries(FIELDS.map(key => [key, el(key).value]));}
function setRecord(record){current = record; for(const key of FIELDS) el(key).value = record[key] ?? ""; updateColorControl(); validate(); renderCards(); schedulePreview();}
function validField(key, value){
  if(value.includes("\uFFFD")) return "Review OCR";
  if(!value) return key === "contact_no2" ? "optional" : "required";
  if(["ecpf_no","address_pincode","contact_no1","contact_no2","aadhaar_no"].includes(key)){
    const size = {ecpf_no:6,address_pincode:6,contact_no1:10,contact_no2:10,aadhaar_no:12}[key];
    return new RegExp(`^\\d{${size}}$`).test(value) ? "valid" : `${size} digits`;
  }
  if(key === "dob"){
    const m = /^(\d{2})\/(\d{2})\/(\d{4})$/.exec(value); if(!m) return "DD/MM/YYYY";
    const date = new Date(+m[3], +m[2]-1, +m[1]);
    return date.getFullYear() == +m[3] && date.getMonth() == +m[2]-1 && date.getDate() == +m[1] && date <= new Date() ? "valid" : "DD/MM/YYYY";
  }
  if(key === "blood_group") return /^(A1|A1B|AB|A|B|O) [+-]ve$/.test(value) ? "valid" : "A/B/AB/O ±ve";
  return "valid";
}
function validate(){
  const r = formRecord(), errors = [];
  for(const key of FIELDS){
    const badge = el(`badge-${key}`); if(!badge) continue;
    const result = validField(key, r[key].trim());
    const check = result === "valid" && toCheck.has(key);
    const text = check ? "Check" : result === "valid" ? "✓ OK" : result === "optional" ? "Optional" : result === "required" ? "Required" : result;
    badge.className = "badge " + (check ? "check" : result === "valid" || result === "optional" ? "valid" : "invalid");
    badge.title = check ? "The reader was unsure. Compare with the form, then click to confirm." : "";
    badge.tabIndex = check ? 0 : -1;
    if(badge.textContent !== text){badge.textContent = text; badge.classList.remove("pop"); void badge.offsetWidth; badge.classList.add("pop");}
    if(result !== "valid" && result !== "optional") errors.push(LABELS[key]);
  }
  const checks = [...toCheck].filter(k => el(`badge-${k}`) && el(`badge-${k}`).classList.contains("check")).length;
  el("check-count").textContent = errors.length ? `${errors.length} to fix` : checks ? `${checks} to check` : "All reviewed";
  el("check-count").dataset.tone = errors.length ? "fix" : checks ? "check" : "ok";
  const panel = el("issue-panel");
  panel.className = "issue-panel " + (errors.length ? "" : "ok");
  panel.innerHTML = errors.length ? `<strong>${errors.length} fields need review</strong><p>${errors.slice(0,5).join(", ")}${errors.length > 5 ? "…" : ""}</p>` : "<strong>Ready to export</strong><p>Confirm the values against the source form before printing.</p>";
  return errors.length === 0;
}
function drawForm(){
  const form = el("employee-form");
  for(const key of FIELDS){
    const group = document.createElement("div"); group.className = "field-group";
    const label = document.createElement("label"); label.className = "section-label"; label.htmlFor = key; label.textContent = LABELS[key];
    const row = document.createElement("div"); row.className = "field-row";
    const input = document.createElement("input"); input.id = key; input.name = key;
    input.placeholder = key.endsWith("_path") ? "Generated crop path" : `Enter ${LABELS[key].toLowerCase()}`;
    input.readOnly = key.endsWith("_path");
    input.addEventListener("focus", () => {
      focusRegion(key); setActive(key);
      if(view === "flip" && !key.endsWith("_path")) setSide(BACK_FIELDS.has(key) ? "back" : "front");
      if(view === "flip" && key === "signature_path") setSide("back");
      if(view === "flip" && key === "photo_path") setSide("front");
    });
    input.addEventListener("blur", () => setActive(null));
    input.addEventListener("input", () => {dirty = true; editVersion++; toCheck.delete(key); validate(); renderCards(key); schedulePreview(); scheduleSave();});
    const badge = document.createElement("span"); badge.id = `badge-${key}`; badge.className = "badge";
    const confirm = () => {if(badge.classList.contains("check")){toCheck.delete(key); validate();}};
    badge.addEventListener("click", confirm);
    badge.addEventListener("keydown", e => {if(e.key === "Enter" || e.key === " "){e.preventDefault(); confirm();}});
    row.append(input, badge); group.append(label, row); form.append(group);
  }
}
function focusRegion(key){
  if(!hasScan) return;
  const [x, y, w, h] = REGIONS[key];
  const box = el("focus-box"), wrap = el("scan-wrap"), viewer = el("viewer");
  box.style.display = "block"; box.style.left = `${x*100}%`; box.style.top = `${y*100}%`; box.style.width = `${w*100}%`; box.style.height = `${h*100}%`;
  viewer.scrollTo({left:Math.max(0, (x+w/2) * wrap.clientWidth - viewer.clientWidth/2), top:Math.max(0, (y+h/2) * wrap.clientHeight - viewer.clientHeight/2), behavior:"smooth"});
}
function refreshMedia(){
  mediaTag = Date.now();
  if(hasScan){el("scan-wrap").style.display = "block"; el("empty-view").style.display = "none"; el("scan-image").src = `/api/media/scan?t=${mediaTag}`;}
  applyMedia();
}
function scheduleSave(){clearTimeout(saveTimer); saveTimer = setTimeout(() => save().catch(() => {}), 800);}
function save(force=false){
  const snapshot = formRecord(), version = editVersion;
  if(!dirty && !force) return saving;
  const job = saving.catch(() => {}).then(async () => {
    try{
      const result = await (await api("/api/save", snapshot)).json();
      current = result.record; if(version === editVersion) dirty = false;
      el("save-state").textContent = "Saved locally"; status("Saved");
    }catch(error){status("Save failed"); el("save-state").textContent = error.message; throw error;}
  });
  saving = job; return job;
}
// The backend render is only needed for the "Print proof" view.
function schedulePreview(){if(view !== "proof") return; clearTimeout(previewTimer); previewTimer = setTimeout(preview, 220);}
async function preview(){
  const version = ++previewVersion;
  try{
    const result = await (await api("/api/preview", {record:formRecord(), card_color:cardColor})).json();
    if(version !== previewVersion) return;
    el("front-card").src = result.front; el("back-card").src = result.back;
  }catch(error){status(`Preview: ${error.message}`);}
}
function updateColorControl(){
  const isPacker = /\bpacker\b/i.test(el("designation").value);
  if(isPacker) cardColor = "green"; else if(previousPacker) cardColor = "blue";
  previousPacker = isPacker;
  el("card-color").value = cardColor; el("card-color").disabled = isPacker;
  el("color-dot").dataset.c = cardColor;
}
async function setColor(value){
  cardColor = value; updateColorControl(); renderCards();
  try{
    const result = await (await api("/api/color", {card_color:cardColor, designation:el("designation").value})).json();
    cardColor = result.card_color; updateColorControl(); renderCards(); schedulePreview();
  }catch(error){status(error.message);}
}
function syncOnline(on){
  el("online-state").textContent = on ? "On" : "Off"; el("online-state").toggleAttribute("data-on", on);
  el("privacy-line").textContent = on ? "Online double-check on · unsure text fields are sent to Groq" : "Works offline · forms never leave this computer";
  el("groq-remove").hidden = !on; el("groq-save").querySelector(".btn-label").textContent = on ? "Replace key" : "Turn on";
}
async function setGroqKey(key){
  try{
    const result = await (await api("/api/groq-key", {key})).json();
    el("groq-key").value = ""; syncOnline(result.groq);
    toast(result.groq ? "Online double-check is on. It runs the next time a form is read." : "Online double-check is off.");
    return true;
  }catch(error){status(error.message); toast(error.message); return false;}
}
function onlineSummary(extraction){
  const o = extraction && extraction.online_check; if(!o) return "";
  if(o.error) return " Online double-check failed, so only the computer's reading is shown.";
  if(!o.checked.length) return "";
  return ` Online double-check: ${o.agreed.length} confirmed, ${o.changed.length} corrected.`;
}
async function loadState(){
  const response = await fetch("/api/state"); const data = await response.json();
  REGIONS = data.regions; hasScan = data.has_scan; cardColor = data.card_color || "blue"; syncOnline(data.groq);
  setRecord(data.record); updateColorControl(); setCrops(data); refreshMedia();
  el("sample").disabled = !data.has_sample;
  flagLowConfidence(data.extraction);
  if(data.extraction.warning) note(data.extraction.warning);
}
async function importFile(file){
  status("Importing scan…");
  try{
    const bytes = await file.arrayBuffer();
    const result = await (await api("/api/import", {bytes, filename:file.name}, true)).json();
    for(const k of ["photo","signature"]){if(overrides[k]) URL.revokeObjectURL(overrides[k]); overrides[k] = null;}
    syncOverrideUI();
    REGIONS = result.regions || REGIONS; hasScan = true; dirty = false; cardColor = result.card_color || "blue";
    setRecord(result.record); setCrops(result); refreshMedia(); toCheck = new Set();
    status("Scan ready");
    return await extract();
  }catch(error){status(error.message); return false;}
}
function drawCrops(){
  const container = el("crop-controls");
  for(const kind of ["photo","signature"]){
    const block = document.createElement("div"); block.className = "crop-controls-block";
    const title = document.createElement("strong"); title.textContent = kind === "photo" ? "Photo position" : "Signature position"; block.append(title);
    for(const [index, name] of ["X","Y","Width","Height"].entries()){
      const row = document.createElement("label"); row.className = "crop-control";
      const word = document.createElement("span"); word.textContent = name;
      const slider = document.createElement("input"); slider.type = "range"; slider.min = "0"; slider.max = "1000"; slider.step = "1"; slider.id = `${kind}-${index}`;
      const number = document.createElement("output"); number.id = `${kind}-${index}-value`;
      slider.addEventListener("input", () => {number.textContent = (slider.value/10).toFixed(1) + "%"; clearTimeout(cropTimer); cropTimer = setTimeout(saveCrops, 450);});
      row.append(word, slider, number); block.append(row);
    }
    container.append(block);
  }
}
function setCrops(data){
  for(const kind of ["photo","signature"]){
    const values = data[`${kind}_crop`]; if(!values) continue;
    for(let i = 0; i < 4; i++){const slider = el(`${kind}-${i}`); slider.value = Math.round(values[i]*1000); el(`${kind}-${i}-value`).textContent = (values[i]*100).toFixed(1) + "%";}
  }
}
async function saveCrops(){
  try{
    const data = {};
    for(const kind of ["photo","signature"]) data[`${kind}_crop`] = [0,1,2,3].map(i => +el(`${kind}-${i}`).value / 1000);
    const result = await (await api("/api/crops", data)).json();
    current = result.record; el("photo_path").value = current.photo_path; el("signature_path").value = current.signature_path;
    refreshMedia(); schedulePreview(); status("Crops updated");
  }catch(error){status(error.message);}
}
async function extract(){
  if(!hasScan){status("Import a form first"); return false;}
  clearTimeout(saveTimer); el("employee-form").inert = true;
  status("Reading handwriting…");
  try{
    await saving.catch(() => {});
    const result = await (await api("/api/extract", {})).json();
    dirty = false; REGIONS = result.regions || REGIONS; cardColor = result.card_color || cardColor;
    setRecord(result.record); setCrops(result); refreshMedia(); flagLowConfidence(result.extraction);
    const n = toCheck.size;
    note(`Read in ${result.extraction.seconds}s.${onlineSummary(result.extraction)} ${n ? `${n} field${n > 1 ? "s" : ""} marked Check: compare them with the form.` : "Compare every field with the form before printing."}`);
    status("Ready for review");
    return true;
  }catch(error){status(error.message); toast(error.message); return false;}
  finally{el("employee-form").inert = false;}
}
async function exportFile(kind){
  if(!validate()){status("Correct fields before export"); toast("Fix the highlighted fields before exporting."); return false;}
  try{
    clearTimeout(saveTimer); await save(true);
    const response = await api("/api/export", {kind}); const blob = await response.blob();
    const header = response.headers.get("Content-Disposition") || "";
    const filename = /filename="([^"]+)"/.exec(header)?.[1] || "TNCSC_ID_Card";
    const url = URL.createObjectURL(blob); const anchor = document.createElement("a"); anchor.href = url; anchor.download = filename; anchor.click();
    setTimeout(() => URL.revokeObjectURL(url), 15000);
    status("Exported to output folder"); toast(`Exported ${filename}`);
    return true;
  }catch(error){status(error.message); return false;}
}

/* ---------- button ripple ---------- */
document.addEventListener("pointerdown", e => {
  const b = e.target.closest && e.target.closest(".button"); if(!b || b.disabled || reduceMotion) return;
  const rect = b.getBoundingClientRect(), size = Math.max(rect.width, rect.height) * 2.2;
  const r = document.createElement("span"); r.className = "ripple";
  r.style.cssText = `width:${size}px;height:${size}px;left:${e.clientX - rect.left - size/2}px;top:${e.clientY - rect.top - size/2}px`;
  b.append(r); r.addEventListener("animationend", () => r.remove());
});

/* ---------- wire up ---------- */
drawForm(); drawCrops(); initStage(); syncOverrideUI();
renderCards();
if(document.fonts && document.fonts.ready) document.fonts.ready.then(() => renderCards());
loadState().catch(error => status(error.message));

el("designation").addEventListener("input", () => {const old = cardColor; updateColorControl(); if(old !== cardColor) setColor(cardColor); renderCards();});
el("card-color").addEventListener("change", e => setColor(e.target.value));
el("file").addEventListener("change", e => {if(e.target.files[0]) withState(e.target.closest(".button"), () => importFile(e.target.files[0]));});
el("sample").addEventListener("click", e => withState(e.currentTarget, () => importFile({name:"__sample__", arrayBuffer:async () => new ArrayBuffer(0)})));
document.addEventListener("dragover", e => {if([...e.dataTransfer.types].includes("Files")){e.preventDefault(); document.body.classList.add("dropping");}});
document.addEventListener("dragleave", e => {if(!e.relatedTarget) document.body.classList.remove("dropping");});
document.addEventListener("drop", e => {
  e.preventDefault(); document.body.classList.remove("dropping");
  const file = e.dataTransfer.files[0]; if(file) withState(el("file").closest(".button"), () => importFile(file));
});
el("zoom").addEventListener("input", e => {el("scan-wrap").style.width = e.target.value + "%"; el("zoom-value").textContent = e.target.value + "%";});
el("extract-local").onclick = e => withState(e.currentTarget, extract);
el("groq-save").onclick = e => withState(e.currentTarget, () => {const k = el("groq-key").value.trim(); if(!k){status("Paste a Groq API key first"); return false;} return setGroqKey(k);});
el("groq-key").addEventListener("keydown", e => {if(e.key === "Enter") el("groq-save").click();});
el("groq-remove").onclick = () => setGroqKey("");
el("save").onclick = e => withState(e.currentTarget, async () => {dirty = true; try{await save(); return true;}catch{return false;}});
el("export-pdf").onclick = e => withState(e.currentTarget, () => exportFile("pdf"));
el("export-front").onclick = e => withState(e.currentTarget, () => exportFile("front_png"));
el("export-back").onclick = e => withState(e.currentTarget, () => exportFile("back_png"));
for(const kind of ["photo","signature"]){
  el(`${kind}-replace`).onclick = () => overrides[kind] ? clearOverride(kind) : el(`${kind}-upload`).click();
  el(`${kind}-upload`).addEventListener("change", e => {if(e.target.files[0]) setOverride(kind, e.target.files[0]); e.target.value = "";});
}
setInterval(() => api("/api/heartbeat", {}).catch(() => status("Connection lost — reopen the application")), 2000);
