/* Dalila — carte des zones industrielles + assistante (aucune dépendance hors Leaflet). */
(() => {
  "use strict";

  const MAX_CHARS = 500;
  const MAX_HISTORY = 20;
  const $ = (sel) => document.querySelector(sel);
  const el = (tag, attrs = {}, ...children) => {
    const node = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) {
      if (k === "class") node.className = v;
      else if (k === "text") node.textContent = v;
      else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
      else if (v !== undefined && v !== null && v !== false) node.setAttribute(k, v);
    }
    for (const c of children) if (c != null) node.append(c);
    return node;
  };
  const fmt = (n, lang) => (n == null ? "—" : Math.round(n).toLocaleString("fr-FR").replace(/[  ,]/g, " "));
  const STATUT = { disponible: "Disponible", reserve: "Réservé", enchere: "Enchère" };

  const sessionId = sessionStorage.getItem("dalila_session") || (crypto.randomUUID ? crypto.randomUUID() :
    String(Date.now()) + Math.random().toString(16).slice(2));
  sessionStorage.setItem("dalila_session", sessionId);

  const state = { history: [], zoneId: null, zones: new Map(), lotLayer: null, lotMarkers: new Map(), tts: false,
                  micAllowed: localStorage.getItem("dalila_mic") === "yes", busy: false };

  // ---------------------------------------------------------------------------------------------------
  // Carte
  // ---------------------------------------------------------------------------------------------------
  let map = null;
  const zoneMarkers = new Map();

  function zoneColor(p) {
    if (p.lots_disponibles > 0) return "#008F39";
    if (p.lots_enchere > 0) return "#E8501E";
    return "#8a96a3";
  }

  function zonePopup(p) {
    const box = el("div", { class: "popup" },
      el("h4", { text: p.nom }),
      el("div", { class: "muted", text: `${p.gouvernorat}${p.groupe_zdr ? " — développement régional, groupe " + p.groupe_zdr : ""}` }),
      el("div", { class: "row", text: `Lots disponibles : ${p.lots_disponibles} · aux enchères : ${p.lots_enchere}` }),
      el("div", { class: "row", text: `Prix à partir de : ${p.prix_m2_min != null ? fmt(p.prix_m2_min) + " DT/m²" : "—"}` }),
      p.secteurs_autorises.length ? el("div", { class: "row muted", text: "Activités : " + p.secteurs_autorises.slice(0, 5).join(", ") }) : null,
      el("div", { class: "actions" },
        el("button", { type: "button", text: "Voir les lots", onclick: () => showLots(p.id) }),
        el("button", { type: "button", class: "secondary", text: "Demander à Dalila",
                       onclick: () => { setZoneContext(p.id); openChat(); ask(`Quels avantages pour ${p.nom} ?`); } }),
      ),
    );
    if (p.demo) box.append(el("div", { class: "muted", text: "Données de démonstration" }));
    return box;
  }

  function lotPopup(p, zoneName) {
    return el("div", { class: "popup" },
      el("h4", { text: p.reference }),
      el("div", { class: "muted", text: zoneName }),
      el("div", { class: "row" }, el("span", { class: `badge ${p.statut}`, text: STATUT[p.statut] || p.statut })),
      el("div", { class: "row", text: `Surface : ${fmt(p.superficie_m2)} m²` }),
      el("div", { class: "row", text: `Prix : ${p.prix_m2 != null ? fmt(p.prix_m2) + " DT/m²" : "non communiqué"}` }),
      el("div", { class: "row", text: `Total : ${p.prix_total != null ? fmt(p.prix_total) + " DT" : "—"}` }),
      p.statut === "enchere" ? el("div", { class: "row", text: `Mise à prix : ${fmt(p.mise_a_prix)} DT — dépôt avant le ${p.date_limite_depot || "—"}` }) : null,
      el("div", { class: "muted", text: "Position indicative sur la carte" }),
      el("div", { class: "actions" },
        el("button", { type: "button", class: "secondary", text: "Pourquoi ce lot ? / Procédure",
                       onclick: () => { openChat(); ask(`Comment acquérir le lot ${p.reference} ?`); } }),
      ),
    );
  }

  async function loadZones() {
    const res = await fetch("/api/dalila/zones");
    const data = await res.json();
    const list = $("#zone-list");
    for (const f of data.features) {
      const p = f.properties;
      state.zones.set(p.id, { ...p, lat: f.geometry.coordinates[1], lon: f.geometry.coordinates[0] });
      if (p.demo) $("#demo-banner").hidden = false;
      list.append(el("li", {}, el("button", { type: "button", text: `${p.nom} (${p.gouvernorat})`,
        onclick: () => { setZoneContext(p.id); openChat(); } })));
      if (!map) continue;
      const m = L.circleMarker([f.geometry.coordinates[1], f.geometry.coordinates[0]], {
        radius: 9, color: "#fff", weight: 2, fillColor: zoneColor(p), fillOpacity: .95,
      }).addTo(map);
      m.bindTooltip(p.nom);
      m.bindPopup(() => zonePopup(p));
      m.on("click", () => setZoneContext(p.id));
      zoneMarkers.set(p.id, m);
    }
  }

  async function showLots(zoneId, highlightLotId = null) {
    const zone = state.zones.get(zoneId);
    if (!zone) return;
    setZoneContext(zoneId);
    if (!map) return;
    const res = await fetch(`/api/dalila/zones/${zoneId}/lots`);
    const data = await res.json();
    if (state.lotLayer) state.lotLayer.remove();
    state.lotMarkers.clear();
    state.lotLayer = L.layerGroup().addTo(map);
    for (const f of data.features) {
      const p = f.properties;
      const color = p.statut === "disponible" ? "#008F39" : p.statut === "enchere" ? "#E8501E" : "#8a96a3";
      const m = L.circleMarker([f.geometry.coordinates[1], f.geometry.coordinates[0]], {
        radius: 6, color: "#12406a", weight: 1, fillColor: color, fillOpacity: .9,
      }).addTo(state.lotLayer);
      m.bindTooltip(p.reference);
      m.bindPopup(() => lotPopup(p, zone.nom));
      state.lotMarkers.set(p.id, m);
    }
    map.flyTo([zone.lat, zone.lon], 15, { duration: .8 });
    if (highlightLotId && state.lotMarkers.has(highlightLotId)) {
      setTimeout(() => state.lotMarkers.get(highlightLotId).openPopup(), 900);
    }
  }

  function focusZone(zoneId) {
    const zone = state.zones.get(zoneId);
    if (!zone) return;
    setZoneContext(zoneId);
    if (map) {
      map.flyTo([zone.lat, zone.lon], 12, { duration: .8 });
      setTimeout(() => zoneMarkers.get(zoneId)?.openPopup(), 900);
    }
    closeChatOnMobile();
  }

  async function focusLot(lotId) {
    const res = await fetch(`/api/dalila/lots/${lotId}`);
    if (!res.ok) return;
    const data = await res.json();
    await showLots(data.zone_id, lotId);
    closeChatOnMobile();
  }

  function setZoneContext(zoneId) {
    state.zoneId = zoneId;
    const zone = state.zones.get(zoneId);
    const box = $("#context");
    box.replaceChildren();
    if (!zone) { box.hidden = true; return; }
    box.append(el("span", { text: `Zone sélectionnée : ${zone.nom}` }),
               el("button", { type: "button", text: "Retirer", onclick: () => setZoneContext(null) }));
    box.hidden = false;
  }

  function initMap() {
    if (typeof L === "undefined") {
      $("#map").hidden = true;
      $("#map-fallback").hidden = false;
      return;
    }
    map = L.map("map", { zoomControl: true }).setView([34.3, 9.7], 7);
    L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
      maxZoom: 18, attribution: "&copy; contributeurs OpenStreetMap",
    }).addTo(map);
  }

  // ---------------------------------------------------------------------------------------------------
  // Rendu des réponses (balises [[ZONE]], [[LOT]], [[CHOIX]], [[PDF]]) — jamais d'innerHTML
  // ---------------------------------------------------------------------------------------------------
  const TAG = /\[\[(ZONE|LOT):(\d+):([^\]]+)\]\]|\[\[CHOIX:([^\]]+)\]\]|\[\[PDF:([^:\]]+):([^\]]+)\]\]/g;
  const CHOICE = /[ \t]*\[\[CHOIX:([^\]]+)\]\][ \t]*/g;

  function renderMessage(text) {
    const body = el("div");
    const choices = el("div", { class: "choices" });
    // Les choix deviennent des boutons sous la réponse ; le texte restant est resserré
    for (const m of text.matchAll(CHOICE)) {
      const label = m[1];
      choices.append(el("button", { type: "button", class: "choice", text: label, onclick: () => ask(label) }));
    }
    text = text.replace(CHOICE, "").replace(/\n{3,}/g, "\n\n").trim();
    let last = 0;
    for (const m of text.matchAll(TAG)) {
      if (m.index > last) body.append(document.createTextNode(text.slice(last, m.index)));
      if (m[1] === "ZONE") {
        const id = Number(m[2]);
        body.append(el("button", { type: "button", class: "tag zone", text: m[3], title: "Voir sur la carte",
                                   onclick: () => focusZone(id) }));
      } else if (m[1] === "LOT") {
        const id = Number(m[2]);
        body.append(el("button", { type: "button", class: "tag lot", text: m[3], title: "Voir le lot sur la carte",
                                   onclick: () => focusLot(id) }));
      } else if (m[5]) {
        const url = m[5].startsWith("/") ? m[5] : "#";
        body.append(el("a", { class: "pdf-link", href: url, target: "_blank", rel: "noopener", text: "📄 " + m[6] }));
      }
      last = m.index + m[0].length;
    }
    if (last < text.length) body.append(document.createTextNode(text.slice(last)));
    // Nettoyage des espaces et lignes vides laissés par les boutons de choix extraits du texte
    while (body.lastChild && body.lastChild.nodeType === Node.TEXT_NODE && !body.lastChild.textContent.trim()) {
      body.lastChild.remove();
    }
    if (body.lastChild && body.lastChild.nodeType === Node.TEXT_NODE) {
      body.lastChild.textContent = body.lastChild.textContent.replace(/\s+$/, "");
    }
    return { body, choices: choices.childElementCount ? choices : null };
  }

  function speakable(text) {
    return text.replace(/\[\[(ZONE|LOT):\d+:([^\]]+)\]\]/g, "$2").replace(/\[\[(CHOIX|PDF):[^\]]*\]\]/g, "")
               .replace(/[•ℹ️✅⛔⚠️📄]/gu, "").replace(/\s+/g, " ").trim();
  }

  function speak(tts) {
    if (!state.tts || !("speechSynthesis" in window) || !tts?.text) return;
    window.speechSynthesis.cancel();
    const u = new SpeechSynthesisUtterance(speakable(tts.text));
    u.lang = tts.lang || "fr-FR";
    const voice = speechSynthesis.getVoices().find((v) => v.lang && v.lang.toLowerCase().startsWith(u.lang.slice(0, 2).toLowerCase()));
    if (voice) u.voice = voice;
    speechSynthesis.speak(u);
  }

  function addUserMessage(text) {
    $("#messages").append(el("div", { class: "msg user", dir: "auto", text }));
    scrollDown();
  }

  function addBotMessage(data) {
    const { body, choices } = renderMessage(data.message);
    const msg = el("div", { class: "msg bot", dir: data.direction || "auto", lang: data.lang === "tn" || data.lang === "dz" || data.lang === "ly" ? "ar" : data.lang }, body);
    if (choices) msg.append(choices);
    const meta = el("div", { class: "meta", dir: "ltr" });
    if (data.source) meta.append(el("span", { text: "Source : " + data.source }));
    if (state.tts && data.tts?.notice) meta.append(el("span", { class: "notice", text: "🔊 " + data.tts.notice }));
    const up = el("button", { type: "button", class: "fb", "aria-pressed": "false", title: "Réponse utile", text: "👍" });
    const down = el("button", { type: "button", class: "fb", "aria-pressed": "false", title: "Réponse pas utile", text: "👎" });
    const vote = (avis, btn, other) => {
      fetch("/api/dalila/avis", { method: "POST", headers: { "Content-Type": "application/json" },
                                  body: JSON.stringify({ log_id: data.log_id, avis }) });
      btn.setAttribute("aria-pressed", "true"); other.setAttribute("aria-pressed", "false");
    };
    up.addEventListener("click", () => vote("utile", up, down));
    down.addEventListener("click", () => vote("pas_utile", down, up));
    meta.append(up, down);
    msg.append(meta);
    $("#messages").append(msg);
    scrollDown();
    speak(data.tts);
  }

  function scrollDown() { const box = $("#messages"); box.scrollTop = box.scrollHeight; }

  // ---------------------------------------------------------------------------------------------------
  // Dialogue
  // ---------------------------------------------------------------------------------------------------
  async function ask(text) {
    text = (text || "").trim();
    if (!text || state.busy) return;
    if (text.length > MAX_CHARS) text = text.slice(0, MAX_CHARS);
    state.busy = true;
    $("#send").disabled = true;
    addUserMessage(text);
    const typing = el("div", { class: "typing", text: "Dalila écrit…" });
    $("#messages").append(typing);
    scrollDown();
    try {
      const res = await fetch("/carte/chatbot", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          message: text, history: state.history.slice(-MAX_HISTORY), lang: $("#lang").value || null,
          contexte: { session_id: sessionId, zone_id: state.zoneId },
        }),
      });
      if (!res.ok) throw new Error(String(res.status));
      const data = await res.json();
      typing.remove();
      addBotMessage(data);
      state.history.push({ role: "user", content: text }, { role: "assistant", content: data.message });
      state.history = state.history.slice(-MAX_HISTORY);
    } catch (err) {
      typing.remove();
      $("#messages").append(el("div", { class: "msg bot", text: "Service momentanément indisponible. Réessayez dans un instant ou contactez l'AFI : https://www.afi.nat.tn" }));
    } finally {
      state.busy = false;
      $("#send").disabled = false;
    }
  }

  function initComposer() {
    const input = $("#input");
    const counter = $("#counter");
    const resize = () => { input.style.height = "auto"; input.style.height = Math.min(input.scrollHeight, 120) + "px"; };
    input.addEventListener("input", () => { counter.textContent = `${input.value.length} / ${MAX_CHARS}`; resize(); });
    input.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); $("#composer").requestSubmit(); }
    });
    $("#composer").addEventListener("submit", (e) => {
      e.preventDefault();
      const text = input.value;
      input.value = ""; counter.textContent = `0 / ${MAX_CHARS}`; resize();
      ask(text);
    });
    $("#tts-toggle").addEventListener("click", (e) => {
      state.tts = !state.tts;
      e.currentTarget.setAttribute("aria-pressed", String(state.tts));
      e.currentTarget.textContent = state.tts ? "🔊" : "🔈";
      if (!state.tts && "speechSynthesis" in window) speechSynthesis.cancel();
    });
    $("#privacy-link").addEventListener("click", (e) => { e.preventDefault(); $("#privacy").showModal(); });
    document.querySelectorAll("dialog [data-close]").forEach((b) =>
      b.addEventListener("click", () => b.closest("dialog").close(b.dataset.close)));
  }

  // Dictée : API Web Speech du navigateur, après consentement explicite ; aucun audio n'est envoyé à l'AFI.
  function initMic() {
    const Rec = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!Rec) return;
    const btn = $("#mic");
    btn.hidden = false;
    const LANGS = { fr: "fr-FR", en: "en-US", ar: "ar-TN", tn: "ar-TN", dz: "ar-DZ", ly: "ar-LY", de: "de-DE", tr: "tr-TR" };
    let rec = null;
    const start = () => {
      rec = new Rec();
      rec.lang = LANGS[$("#lang").value] || document.documentElement.lang || "fr-FR";
      rec.interimResults = true;
      rec.onresult = (e) => {
        $("#input").value = Array.from(e.results).map((r) => r[0].transcript).join(" ").slice(0, MAX_CHARS);
        $("#input").dispatchEvent(new Event("input"));
      };
      rec.onend = () => btn.classList.remove("listening");
      rec.onerror = () => btn.classList.remove("listening");
      btn.classList.add("listening");
      rec.start();
    };
    btn.addEventListener("click", () => {
      if (btn.classList.contains("listening")) { rec?.stop(); return; }
      if (state.micAllowed) { start(); return; }
      const dlg = $("#mic-consent");
      dlg.addEventListener("close", function onClose() {
        dlg.removeEventListener("close", onClose);
        if (dlg.returnValue === "yes") { state.micAllowed = true; localStorage.setItem("dalila_mic", "yes"); start(); }
      });
      dlg.showModal();
    });
  }

  // Mobile : panneau de chat
  function openChat() { $("#chat").classList.add("open"); }
  function closeChatOnMobile() { if (window.matchMedia("(max-width: 720px)").matches) $("#chat").classList.remove("open"); }
  $("#chat-open").addEventListener("click", openChat);
  $("#chat-close").addEventListener("click", () => $("#chat").classList.remove("open"));

  async function greet() {
    const res = await fetch("/carte/chatbot", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message: "Bonjour", history: [], lang: null, contexte: { session_id: sessionId } }),
    });
    if (res.ok) addBotMessage(await res.json());
  }

  initMap();
  initComposer();
  initMic();
  loadZones().catch(() => { $("#map-fallback").hidden = false; });
  greet().catch(() => {});
})();
