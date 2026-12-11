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
  const STATUT = { disponible: "Disponible", reserve: "Réservé", enchere: "Enchère", vendu: "Vendu", indisponible: "Indisponible" };
  // Couleur + libellé (badge, infobulle) : le statut n'est jamais porté par la seule couleur.
  const STATUT_COULEUR = { disponible: "#008F39", enchere: "#E8501E", reserve: "#195A8D", vendu: "#5b6875", indisponible: "#b8c2cc" };
  const PROPOSE = new Set(["disponible", "enchere", "reserve"]);
  const RESEAU = { electricite: "Électricité", eau: "Eau", gaz: "Gaz", telecom: "Téléphone" };

  const sessionId = sessionStorage.getItem("dalila_session") || (crypto.randomUUID ? crypto.randomUUID() :
    String(Date.now()) + Math.random().toString(16).slice(2));
  sessionStorage.setItem("dalila_session", sessionId);

  const state = { history: [], zoneId: null, zones: new Map(), lotLayer: null, lotMarkers: new Map(), tts: false,
                  lotProps: new Map(), lotZoneId: null, filtre: null, secteurs: new Map(),
                  micAllowed: false, busy: false,
                  // Voix : "navigateur" (Web Speech) ou "heberge" (dictée et lecture sur les serveurs de l'AFI)
                  voice: { mode: "navigateur", dictee: false, lecture: [], duree_max_s: 30 }, audio: null, speakSeq: 0 };

  // ---------------------------------------------------------------------------------------------------
  // Carte
  // ---------------------------------------------------------------------------------------------------
  let map = null;
  const zoneMarkers = new Map();
  const zoneContours = new Map();

  function zoneColor(p) {
    if (p.lots_disponibles > 0) return "#008F39";
    if (p.lots_enchere > 0) return "#E8501E";
    return "#8a96a3";
  }

  function zonePopup(p) {
    const box = el("div", { class: "popup" },
      el("h4", { text: p.nom }),
      el("div", { class: "muted", text: p.gouvernorat + (p.dev_regional ? " — zone de développement régional"
        : p.groupe_zdr ? " — développement régional, groupe " + p.groupe_zdr : "") }),
      el("div", { class: "row", text: `Lots disponibles : ${p.lots_disponibles} · aux enchères : ${p.lots_enchere}` }),
      el("div", { class: "row", text: `Prix à partir de : ${p.prix_m2_min != null ? fmt(p.prix_m2_min) + " DT/m²" : "—"}` }),
      p.surface_min != null ? el("div", { class: "row", text: `Surfaces proposées : ${fmt(p.surface_min)} à ${fmt(p.surface_max)} m²` }) : null,
      p.secteurs_autorises.length ? el("div", { class: "row muted", text: "Activités : " + p.secteurs_autorises.slice(0, 5).join(", ") })
        : p.secteurs_connus === false ? el("div", { class: "row muted", text: "Activités autorisées : à confirmer auprès de l'AFI" }) : null,
      filtreLigne(p.id),
      Object.keys(p.capacites || {}).length ? el("div", { class: "row muted",
        text: "Réseaux : " + Object.entries(p.capacites).map(([k, v]) => `${RESEAU[k] || k} ${v}`).join(" · ") }) : null,
      el("div", { class: "actions" },
        el("button", { type: "button", text: "Voir les lots", onclick: () => showLots(p.id) }),
        el("button", { type: "button", class: "secondary", text: "Demander à Dalila",
                       onclick: () => { setZoneContext(p.id); openChat(); ask(`Quels avantages pour ${p.nom} ?`); } }),
      ),
    );
    return box;
  }

  function lotPopup(p, zoneName) {
    const propose = PROPOSE.has(p.statut);
    return el("div", { class: "popup" },
      el("h4", { text: p.reference }),
      el("div", { class: "muted", text: zoneName }),
      el("div", { class: "row" }, el("span", { class: `badge ${p.statut}`, text: STATUT[p.statut] || p.statut })),
      el("div", { class: "row", text: `Surface : ${fmt(p.superficie_m2)} m²` }),
      propose ? el("div", { class: "row", text: `Prix : ${p.prix_m2 != null ? fmt(p.prix_m2) + " DT/m²" : "non communiqué"}` }) : null,
      propose ? el("div", { class: "row", text: `Total : ${p.prix_total != null ? fmt(p.prix_total) + " DT" : "—"}` }) : null,
      p.statut === "enchere" ? el("div", { class: "row", text: `Mise à prix : ${fmt(p.mise_a_prix)} DT — dépôt avant le ${p.date_limite_depot || "—"}` }) : null,
      el("div", { class: "muted", text: p.position_indicative ? "Position indicative sur la carte" : "Contour du plan de lotissement AFI" }),
      propose ? el("div", { class: "actions" },
        el("button", { type: "button", class: "secondary", text: "Pourquoi ce lot ? / Procédure",
                       onclick: () => { openChat(); ask(`Comment acquérir le lot ${p.reference} ?`); } }),
      ) : null,
    );
  }

  async function loadZones() {
    const res = await fetch("/api/dalila/zones");
    const data = await res.json();
    const list = $("#zone-list");
    const select = $("#filters").elements.secteur;
    for (const s of data.secteurs || []) {
      state.secteurs.set(s.code, s.libelle);
      select.append(el("option", { value: s.code, text: s.libelle }));
    }
    for (const f of data.features) {
      const p = f.properties;
      state.zones.set(p.id, { ...p, lat: f.geometry.coordinates[1], lon: f.geometry.coordinates[0] });
      list.append(el("li", {}, el("button", { type: "button", text: `${p.nom} (${p.gouvernorat})`,
        onclick: () => { setZoneContext(p.id); openChat(); } })));
      if (!map) continue;
      if (p.contour) {  // contour officiel de la zone (plan AFI), sous le marqueur
        zoneContours.set(p.id, L.geoJSON(p.contour, { interactive: false,
          style: { color: "#12406a", weight: 2, opacity: .8, fillColor: zoneColor(p), fillOpacity: .08 } }).addTo(map));
      }
      const m = L.circleMarker([f.geometry.coordinates[1], f.geometry.coordinates[0]], {
        radius: 9, color: "#fff", weight: 2, fillColor: zoneColor(p), fillOpacity: .95,
      }).addTo(map);
      m.bindTooltip(p.nom);
      m.bindPopup(() => zonePopup(p));
      m.on("click", () => setZoneContext(p.id));
      zoneMarkers.set(p.id, m);
    }
    appliquerFiltre();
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
    state.lotProps.clear();
    state.lotZoneId = zoneId;
    state.lotLayer = L.featureGroup().addTo(map);
    if (data.zone && data.zone.contour) {
      L.geoJSON(data.zone.contour, { interactive: false,
        style: { color: "#12406a", weight: 2, dashArray: "6 4", fill: false } }).addTo(state.lotLayer);
    }
    let contours = 0;
    for (const f of data.features) {
      const p = f.properties;
      const layer = L.geoJSON(f, {
        // Lot avec contour réel : polygone fin, liseré blanc ; sinon pastille à position indicative
        style: () => styleLot(p, false, false),
        pointToLayer: (_f, latlng) => L.circleMarker(latlng, styleLot(p, true, false)),
      }).addTo(state.lotLayer);
      if (!p.position_indicative) contours += 1;
      layer.bindTooltip(`${p.reference} — ${STATUT[p.statut] || p.statut}`);
      layer.bindPopup(() => lotPopup(p, zone.nom));
      state.lotMarkers.set(p.id, layer);
      state.lotProps.set(p.id, p);
    }
    styliserLots();
    const bounds = state.lotLayer.getBounds();
    if (contours && bounds.isValid()) map.flyToBounds(bounds, { padding: [24, 24], maxZoom: 18, duration: .8 });
    else map.flyTo([zone.lat, zone.lon], 15, { duration: .8 });
    if (highlightLotId && state.lotMarkers.has(highlightLotId)) {
      setTimeout(() => state.lotMarkers.get(highlightLotId).openPopup(), 900);
    }
  }

  // ---------------------------------------------------------------------------------------------------
  // Filtres de la carte : mêmes règles que la recherche de Dalila (GET /api/dalila/zones/filtre).
  // Un lot sans prix ne passe pas un critère de prix ; une zone dont le cahier des charges interdit
  // l'activité est écartée ; sans cahier des charges dans la base, l'activité reste « à confirmer ».
  // ---------------------------------------------------------------------------------------------------
  const STATUTS_FILTRE = ["disponible", "enchere", "reserve"];
  const CHAMPS_NOMBRE = ["surface_min", "surface_max", "prix_m2_max", "budget_max"];
  let filtreTimer = null;
  let filtreCtrl = null;
  const nb = (n, un, plusieurs) => `${fmt(n)} ${n > 1 ? plusieurs : un}`;

  function lireFiltres() {
    const form = $("#filters");
    const f = { secteur: form.elements.secteur.value || null,
                statuts: [...form.querySelectorAll('input[name="statut"]:checked')].map((c) => c.value) };
    for (const k of CHAMPS_NOMBRE) {
      const input = form.elements[k];
      const v = input.value.trim();
      f[k] = input.validity.badInput ? NaN : v === "" ? null : Number(v);
      if (f[k] != null && !(f[k] >= 0)) f[k] = NaN;
    }
    f.actif = Boolean(f.secteur) || CHAMPS_NOMBRE.some((k) => f[k] != null) || f.statuts.length < STATUTS_FILTRE.length;
    return f;
  }

  function filtreInvalide(f) {
    if (CHAMPS_NOMBRE.some((k) => Number.isNaN(f[k]))) return "Saisissez des nombres positifs.";
    if (!f.statuts.length) return "Cochez au moins un statut.";
    if (f.surface_min != null && f.surface_max != null && f.surface_min > f.surface_max) {
      return "La surface minimale dépasse la surface maximale.";
    }
    return null;
  }

  function planifierFiltre() { clearTimeout(filtreTimer); filtreTimer = setTimeout(appliquerFiltre, 300); }

  function afficherResultat(texte, alerte = false) {
    const out = $("#filters-result");
    out.textContent = texte;
    out.classList.toggle("warn", alerte);
  }

  async function appliquerFiltre() {
    const f = lireFiltres();
    const erreur = filtreInvalide(f);
    if (erreur) { afficherResultat(erreur, true); return; }
    const q = new URLSearchParams({ statuts: f.statuts.join(",") });
    for (const k of ["secteur", ...CHAMPS_NOMBRE]) if (f[k] != null) q.set(k, f[k]);
    filtreCtrl?.abort();
    filtreCtrl = new AbortController();
    let data;
    try {
      const res = await fetch(`/api/dalila/zones/filtre?${q}`, { signal: filtreCtrl.signal });
      data = await res.json();
      if (!res.ok) { afficherResultat(typeof data.detail === "string" ? data.detail : "Filtres invalides.", true); return; }
    } catch (err) {
      if (err.name !== "AbortError") afficherResultat("Filtres momentanément indisponibles.", true);
      return;
    }
    state.filtre = f.actif ? { criteres: f, zones: new Map(data.zones.map((z) => [z.id, { lots: new Set(z.lots), activite: z.activite }])) } : null;
    afficherResultat(resumeFiltre(data, f), f.actif && !data.total_lots);
    $("#filters").classList.toggle("actif", f.actif);
    styliserZones();
    styliserLots();
  }

  function resumeFiltre(d, f) {
    // Les lots réservés sont montrés sur la carte, mais Dalila ne les propose pas : on les distingue
    const reserves = d.lots_reserves && d.lots_reserves < d.total_lots
      ? `, dont ${nb(d.lots_reserves, "réservé", "réservés")}` : "";
    if (!f.actif) return `${nb(d.total_lots, "lot", "lots")} dans ${nb(d.total_zones, "zone", "zones")}${reserves}.`;
    const parts = [d.total_lots
      ? `${nb(d.total_lots, "lot", "lots")} dans ${nb(d.total_zones, "zone", "zones")} ${d.total_lots > 1 ? "correspondent" : "correspond"} à vos filtres${reserves}.`
      : "Aucun lot ne correspond à vos filtres."];
    if (d.zones_activite_a_confirmer) {
      parts.push(`Activité à confirmer auprès de l'AFI dans ${nb(d.zones_activite_a_confirmer, "zone", "zones")} (cahier des charges non renseigné).`);
    }
    if (d.zones_activite_interdite) {
      parts.push(`${nb(d.zones_activite_interdite, "zone écartée", "zones écartées")} : activité non autorisée.`);
    }
    return parts.join(" ");
  }

  function etatZone(id) {
    if (!state.filtre) return "normal";
    const z = state.filtre.zones.get(id);
    if (!z) return "hors";
    return z.activite === "a_confirmer" ? "a_confirmer" : "retenue";
  }

  function styliserZones() {
    for (const [id, m] of zoneMarkers) {
      const etat = etatZone(id);
      const hors = etat === "hors";
      // Hors filtres : pastille grise plus petite ; « à confirmer » : liseré bleu en pointillé (forme et
      // infobulle, pas seulement la couleur)
      const p = state.zones.get(id);
      m.setStyle({ radius: hors ? 6 : 9, opacity: 1, fillOpacity: hors ? .6 : .95, fillColor: hors ? "#a3adb8" : zoneColor(p),
                   color: etat === "a_confirmer" ? "#12406a" : "#fff", dashArray: etat === "a_confirmer" ? "3 2" : null });
      const n = state.filtre?.zones.get(id)?.lots.size || 0;
      const nom = state.zones.get(id)?.nom || "";
      m.setTooltipContent(etat === "normal" ? nom : hors ? `${nom} — aucun lot ne correspond`
        : `${nom} — ${nb(n, "lot correspond", "lots correspondent")}${etat === "a_confirmer" ? " · activité à confirmer" : ""}`);
      if (!hors) m.bringToFront();
      zoneContours.get(id)?.setStyle({ opacity: hors ? .25 : .8, fillOpacity: hors ? .02 : .08 });
    }
  }

  function styleLot(p, pastille, estompe) {
    const color = STATUT_COULEUR[p.statut] || "#8a96a3";
    if (pastille) return { radius: 6, color: "#12406a", weight: 1, opacity: estompe ? .35 : 1, fillColor: color, fillOpacity: estompe ? .2 : .9 };
    return { color: "#ffffff", weight: 1, opacity: estompe ? .4 : 1, fillColor: color,
             fillOpacity: estompe ? .12 : PROPOSE.has(p.statut) ? .85 : .45 };
  }

  function styliserLots() {
    const retenus = state.filtre?.zones.get(state.lotZoneId)?.lots;
    for (const [id, layer] of state.lotMarkers) {
      const p = state.lotProps.get(id);
      const estompe = Boolean(state.filtre) && !(retenus && retenus.has(id));
      layer.eachLayer((l) => l.setStyle(styleLot(p, l instanceof L.CircleMarker, estompe)));
      layer.setTooltipContent(`${p.reference} — ${STATUT[p.statut] || p.statut}${estompe ? " · hors filtres" : ""}`);
    }
  }

  function filtreLigne(zoneId) {
    if (!state.filtre) return null;
    const z = state.filtre.zones.get(zoneId);
    const texte = !z ? "Vos filtres : aucun lot dans cette zone"
      : `Vos filtres : ${nb(z.lots.size, "lot", "lots")}` + (z.activite === "a_confirmer" ? " · activité à confirmer auprès de l'AFI"
        : z.activite === "autorisee" ? " · activité autorisée" : "");
    return el("div", { class: "row filtre-info", text: texte });
  }

  // Question en clair, avec les tournures que Dalila comprend (« de 1 000 à 5 000 m² », « au maximum »…)
  function questionFiltres() {
    const f = lireFiltres();
    const parts = [];
    if (f.surface_min > 0 && f.surface_max > 0) parts.push(`de ${fmt(f.surface_min)} à ${fmt(f.surface_max)} m²`);
    else if (f.surface_min > 0) parts.push(`d'au moins ${fmt(f.surface_min)} m²`);
    else if (f.surface_max > 0) parts.push(`de ${fmt(f.surface_max)} m² au maximum`);
    if (f.secteur && state.secteurs.has(f.secteur)) parts.push(`pour une activité « ${state.secteurs.get(f.secteur)} »`);
    if (f.prix_m2_max > 0) parts.push(`à ${fmt(f.prix_m2_max)} DT/m² au maximum`);
    if (f.budget_max > 0) parts.push(`pour un budget de ${fmt(f.budget_max)} DT au maximum`);
    if (f.statuts.length === 1 && f.statuts[0] === "enchere") parts.push("aux enchères");
    return parts.length ? `Je cherche un terrain ${parts.join(", ")}.` : "Je cherche un terrain industriel.";
  }

  function initFiltres() {
    const form = $("#filters");
    const body = $("#filters-body");
    const toggle = $("#filters-toggle");
    const plier = (ferme) => {
      body.hidden = ferme;
      toggle.setAttribute("aria-expanded", String(!ferme));
      map?.invalidateSize();
    };
    plier(window.matchMedia("(max-width: 720px)").matches);  // mobile : repliés, la carte d'abord
    toggle.addEventListener("click", () => plier(!body.hidden));
    form.addEventListener("input", planifierFiltre);
    form.addEventListener("change", planifierFiltre);
    form.addEventListener("submit", (e) => { e.preventDefault(); appliquerFiltre(); });
    form.addEventListener("reset", () => setTimeout(appliquerFiltre, 0));  // valeurs remises après l'événement
    $("#filters-ask").addEventListener("click", () => { openChat(); ask(questionFiltres()); });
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
    // Lignes « | … | … | » consécutives : un tableau (première ligne = en-têtes) ; le reste : texte et balises
    let pending = [];
    const flush = () => { if (pending.length) { appendInline(body, pending.join("\n")); pending = []; } };
    const lines = text.split("\n");
    for (let i = 0; i < lines.length; i++) {
      if (!/^\|.*\|\s*$/.test(lines[i])) { pending.push(lines[i]); continue; }
      const rows = [];
      while (i < lines.length && /^\|.*\|\s*$/.test(lines[i])) rows.push(lines[i++]);
      i -= 1;
      if (pending.length && pending[pending.length - 1] === "") pending.pop();
      flush();
      body.append(renderTable(rows));
    }
    flush();
    // Nettoyage des espaces et lignes vides laissés par les boutons de choix extraits du texte
    while (body.lastChild && body.lastChild.nodeType === Node.TEXT_NODE && !body.lastChild.textContent.trim()) {
      body.lastChild.remove();
    }
    if (body.lastChild && body.lastChild.nodeType === Node.TEXT_NODE) {
      body.lastChild.textContent = body.lastChild.textContent.replace(/\s+$/, "");
    }
    return { body, choices: choices.childElementCount ? choices : null };
  }

  // Texte avec balises [[ZONE]], [[LOT]], [[PDF]] : nœuds texte et boutons, jamais d'innerHTML
  function appendInline(container, text) {
    let last = 0;
    for (const m of text.matchAll(TAG)) {
      if (m.index > last) container.append(document.createTextNode(text.slice(last, m.index)));
      if (m[1] === "ZONE") {
        const id = Number(m[2]);
        container.append(el("button", { type: "button", class: "tag zone", text: m[3], title: "Voir sur la carte",
                                        onclick: () => focusZone(id) }));
      } else if (m[1] === "LOT") {
        const id = Number(m[2]);
        container.append(el("button", { type: "button", class: "tag lot", text: m[3], title: "Voir le lot sur la carte",
                                        onclick: () => focusLot(id) }));
      } else if (m[5]) {
        const url = m[5].startsWith("/") ? m[5] : "#";
        container.append(el("a", { class: "pdf-link", href: url, target: "_blank", rel: "noopener", text: "📄 " + m[6] }));
      }
      last = m.index + m[0].length;
    }
    if (last < text.length) container.append(document.createTextNode(text.slice(last)));
  }

  function renderTable(rows) {
    const cells = (row) => row.trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim());
    const wrap = el("div", { class: "chat-table" });
    const table = el("table");
    const head = table.createTHead().insertRow();
    for (const c of cells(rows[0])) {
      const th = el("th", { text: c });
      th.scope = "col";
      head.append(th);
    }
    const tbody = table.createTBody();
    for (const row of rows.slice(1)) {
      if (/^\|[\s:|-]+\|$/.test(row.trim())) continue; // ligne de séparation éventuelle « |---|---| »
      const tr = tbody.insertRow();
      for (const c of cells(row)) appendInline(tr.insertCell(), c);
    }
    wrap.append(table);
    return wrap;
  }

  function speakable(text) {
    return text.replace(/\[\[(ZONE|LOT):\d+:([^\]]+)\]\]/g, "$2").replace(/\[\[(CHOIX|PDF):[^\]]*\]\]/g, "")
               .replace(/[•ℹ️✅⛔⚠️📄]/gu, "").replace(/[^\S\n]+/g, " ").replace(/ *\n\s*/g, "\n").trim();
  }

  function setVoiceStatus(text) {
    const box = $("#voice-status");
    box.textContent = text || "";
    box.hidden = !text;
    clearTimeout(setVoiceStatus.timer);
    if (text) setVoiceStatus.timer = setTimeout(() => { box.hidden = true; }, 9000);
  }

  function stopSpeaking() {
    state.speakSeq += 1;
    if (state.audio) { state.audio.pause(); state.audio = null; }
    if ("speechSynthesis" in window) speechSynthesis.cancel();
    mascotte?.fin();
    setEtat();
  }

  // ---------------------------------------------------------------------------------------------------
  // Dalila animée (mascotte.js) et ligne d'état sous son nom
  // ---------------------------------------------------------------------------------------------------
  const mascotte = window.DalilaMascotte;
  function setEtat(texte, classe) {
    const box = $("#dalila-etat");
    box.className = "etat" + (classe ? " " + classe : "");
    box.lastElementChild.textContent = texte || (state.missionActive ? "Travaille sur votre projet" : "En ligne");
    if (!texte && state.missionActive) box.classList.add("occupe");
  }
  function initMascotte() {
    const canvas = $("#dalila");
    const chat = $("#chat");
    const btn = $("#stage-toggle");
    const pref = localStorage.getItem("dalila_entete");
    const compact = pref ? pref === "compact" : window.innerHeight < 700;
    const appliquer = (c) => {
      chat.classList.toggle("compact", c);
      btn.setAttribute("aria-pressed", String(c));
      btn.textContent = c ? "▾" : "▴";
      btn.title = c ? "Agrandir l'en-tête" : "Réduire l'en-tête";
      mascotte?.vue(canvas, c ? "visage" : "buste");
    };
    mascotte?.attacher(canvas, compact ? "visage" : "buste");
    appliquer(compact);
    btn.addEventListener("click", () => {
      const c = !chat.classList.contains("compact");
      localStorage.setItem("dalila_entete", c ? "compact" : "grand");
      appliquer(c);
    });
  }

  // Lecture par une voix installée sur le serveur de l'AFI (aucun service tiers).
  // La réponse est lue par morceaux de quelques phrases : le premier, court, est prêt en une à deux
  // secondes et le serveur prépare le suivant pendant la lecture (au lieu de synthétiser tout d'un bloc).
  function speechChunks(text) {
    // Phrases et lignes (les éléments de liste n'ont souvent pas de point final)
    const pieces = [];
    for (const sentence of text.match(/[^.!?؟…\n]+(?:[.!?؟…]+["»)]*)?\s*/g) || [text]) {
      let rest = sentence;
      while (rest.length > 280) { // très longue phrase : coupée à une virgule, sinon à un espace
        let cut = Math.max(rest.lastIndexOf(", ", 280), rest.lastIndexOf("; ", 280), rest.lastIndexOf("، ", 280));
        if (cut < 100) cut = rest.lastIndexOf(" ", 280);
        if (cut <= 0) cut = 280;
        pieces.push(rest.slice(0, cut + 1));
        rest = rest.slice(cut + 1);
      }
      pieces.push(rest);
    }
    const chunks = [];
    let current = "";
    for (const piece of pieces) {
      const limit = chunks.length ? 280 : 140;
      if (current.trim() && (current + piece).length > limit) { chunks.push(current.trim()); current = ""; }
      current += piece;
    }
    if (current.trim()) chunks.push(current.trim());
    return chunks;
  }

  async function fetchSpeech(text, lang) {
    const res = await fetch("/carte/voix/lecture", { method: "POST", headers: { "Content-Type": "application/json" },
                                                     body: JSON.stringify({ texte: text, langue: lang }) });
    if (!res.ok) throw new Error(String(res.status));
    return URL.createObjectURL(await res.blob());
  }

  function playSpeech(url) {
    return new Promise((resolve, reject) => {
      const audio = new Audio(url);
      state.audio = audio;
      mascotte?.audio(audio);
      audio.addEventListener("ended", resolve, { once: true });
      audio.addEventListener("pause", resolve, { once: true }); // arrêt par stopSpeaking()
      audio.addEventListener("error", () => reject(new Error("audio")), { once: true });
      audio.play().catch(reject);
    });
  }

  async function speakHosted(text, lang) {
    stopSpeaking();
    const seq = state.speakSeq;
    const key = (lang || "fr").slice(0, 2).toLowerCase();
    if (!state.voice.lecture.includes(key)) { setVoiceStatus("Lecture vocale indisponible dans cette langue."); return; }
    const chunks = speechChunks(text);
    const urls = [];
    let next = fetchSpeech(chunks[0], lang);
    try {
      for (let i = 0; i < chunks.length; i += 1) {
        const url = await next;
        urls.push(url);
        next = i + 1 < chunks.length ? fetchSpeech(chunks[i + 1], lang) : null;
        next?.catch(() => {}); // erreur traitée au tour suivant
        if (seq !== state.speakSeq) break; // une réponse plus récente, ou lecture coupée
        await playSpeech(url);
        if (seq !== state.speakSeq) break;
      }
    } catch {
      if (seq === state.speakSeq) setVoiceStatus("Lecture vocale momentanément indisponible.");
    } finally {
      next?.then((url) => URL.revokeObjectURL(url), () => {});
      urls.forEach((url) => URL.revokeObjectURL(url));
      if (seq === state.speakSeq) { mascotte?.fin(); setEtat(); }
    }
  }

  // Voix coupée : Dalila dit quelques mots en silence (lèvres seules) ; voix active : lèvres sur la voix
  function speak(tts) {
    if (!tts?.text) return;
    const texte = speakable(tts.text);
    if (!state.tts) { mascotte?.dire(texte); return; }
    setEtat("Parle", "parle");
    if (state.voice.mode === "heberge") { speakHosted(texte, tts.lang); return; }
    if (!("speechSynthesis" in window)) { mascotte?.dire(texte); setEtat(); return; }
    window.speechSynthesis.cancel();
    const u = new SpeechSynthesisUtterance(texte);
    u.lang = tts.lang || "fr-FR";
    const voice = speechSynthesis.getVoices().find((v) => v.lang && v.lang.toLowerCase().startsWith(u.lang.slice(0, 2).toLowerCase()));
    if (voice) u.voice = voice;
    let parti = false;
    u.onstart = () => { parti = true; mascotte?.debut(texte, u.rate || 1); };
    u.onboundary = (e) => { if (e.name !== "sentence") mascotte?.mot(e.charIndex, e.charLength); };
    u.onend = u.onerror = () => { parti = true; mascotte?.fin(); setEtat(); };
    speechSynthesis.speak(u);
    // Pas de voix installée pour cette langue : la synthèse ne démarre jamais, Dalila articule en silence
    setTimeout(() => { if (!parti) { mascotte?.dire(texte); setEtat(); } }, 1500);
  }

  function addUserMessage(text) {
    $("#messages").append(el("div", { class: "msg user", dir: "auto", text }));
    scrollDown();
  }

  function addBotMessage(data) {
    const { body, choices } = renderMessage(data.message);
    const msg = el("div", { class: "msg bot", dir: data.direction || "auto", lang: data.lang === "tn" || data.lang === "dz" || data.lang === "ly" ? "ar" : data.lang }, body);
    if (choices) msg.append(choices);
    if (data.agent) msg.append(agentTrace(data.agent));
    if (data.mission?.id) msg.append(missionPanel(data.mission.id));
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
  // Agent IA : badge du modèle en service et trace des outils appelés (repliée sous chaque réponse)
  // ---------------------------------------------------------------------------------------------------
  function agentTrace(a) {
    const steps = a.etapes || [];
    const secs = ((a.duree_ms || 0) / 1000).toFixed(1).replace(".", ",");
    const ok = a.ok && steps.some((s) => s.ok);
    const head = ok
      ? `Comment j'ai répondu · ${steps.length} étape${steps.length > 1 ? "s" : ""} · ${secs} s`
      : "Réponse directe";
    const det = document.createElement("details");
    det.className = "agent-trace";
    det.dir = "ltr";
    det.lang = "fr";
    const sum = document.createElement("summary");
    sum.textContent = head;
    det.append(sum);
    const ol = document.createElement("ol");
    steps.forEach((s) => {
      const li = document.createElement("li");
      if (!s.ok) li.className = "ko";
      const args = Object.entries(s.arguments || {})
        .map(([k, v]) => `${k}=${Array.isArray(v) ? v.join(",") : v}`).join(", ");
      const b = document.createElement("b");
      b.textContent = s.libelle || s.outil;
      const code = document.createElement("code");
      code.textContent = `${s.outil}(${args})`;
      const res = document.createElement("span");
      res.textContent = "→ " + (s.resultat || "");
      li.append(b, " ", code, " ", res);
      ol.append(li);
    });
    det.append(ol);
    const notes = [`Modèle ${a.modele || "?"}${a.fournisseur === "ollama" ? " (local)" : ""}.`];
    if (a.synthese_rejetee) notes.push(`Phrase écartée : ${a.synthese_rejetee}.`);
    const p = document.createElement("p");
    p.className = "agent-note";
    p.textContent = notes.join(" ");
    det.append(p);
    return det;
  }

  // ---------------------------------------------------------------------------------------------------
  // Projet confié (mode agent) : Dalila planifie, cherche, vérifie, constitue le dossier, demande un
  // rendez-vous à l'AFI et attend sa réponse. Le visiteur suit chaque étape en direct.
  // ---------------------------------------------------------------------------------------------------
  const MISSION_LIB = {
    en_file: "En attente", planification: "Je prépare le plan", en_cours: "Je travaille sur votre projet",
    en_attente_validation: "Dossier envoyé à l'AFI, en attente de réponse", terminee: "Terminé",
    arretee: "Arrêté", echec: "Interrompu", interrompue: "Interrompu",
  };
  const MISSION_FINIE = ["terminee", "arretee", "echec", "interrompue"];
  const RDV_LIB = { en_attente: "demandé, en attente de l'AFI", approuvee: "confirmé par l'AFI", rejetee: "non retenu par l'AFI" };

  function resumeEtape(e) {
    let o = null;
    try { o = JSON.parse(e.contenu); } catch (_) { return e.contenu.slice(0, 160); }
    if (o.erreur) return "⚠ " + o.erreur;
    if (o.deja_fait) return "déjà fait — étape suivante";
    switch (e.outil) {
      case "rechercher_lots":
        return `${o.synthese || ""}${o.lots?.length ? " : " + o.lots.map((l) => `${l.reference} (${fmt(l.surface_m2)} m², ${fmt(l.prix_total_dt)} DT${l.dans_le_budget === false ? ", hors budget" : ""})`).join(", ") : ""}`;
      case "verifier_compatibilite":
        return (o.zones || []).map((z) => `${z.zone} : ${{ autorisee: "autorisée", interdite: "non autorisée" }[z.statut] || "à confirmer"}`).join(" · ");
      case "avantages":
        return (o.avantages || []).map((a) => `${a.gouvernorat} : ${a.groupe_zdr ? "zone de développement régional, groupe " + a.groupe_zdr : "hors zone de développement régional"}`).join(" · ");
      case "comparer_zones":
        return (o.zones || []).map((z) => `${z.zone} (${z.lots_disponibles} lots, dès ${fmt(z.prix_m2_min)} DT/m²)`).join(" · ");
      case "procedure_acquisition":
        return `${(o.pieces || []).length} pièces à fournir ; dépôt : ${o.lieu_depot || "à confirmer"}`;
      case "constituer_dossier": return `Dossier préparé : ${(o.lots || []).join(", ")}`;
      case "demander_rendez_vous": return "Rendez-vous demandé au service commercial";
      default: return e.contenu.slice(0, 160);
    }
  }

  function missionPanel(id) {
    const box = el("div", { class: "mission", dir: "ltr", lang: "fr", "aria-live": "polite" });
    const head = el("div", { class: "mission-head" });
    const plan = el("ol", { class: "mission-plan" });
    const steps = el("ol", { class: "mission-steps" });
    const extra = el("div", { class: "mission-extra" });
    box.append(head, plan, steps, extra);
    sessionStorage.setItem("dalila_mission", String(id));
    let vus = -1;
    let annonce = "";
    const render = (m) => {
      const fini = MISSION_FINIE.includes(m.statut);
      state.missionActive = !fini && m.statut !== "en_attente_validation";
      if (!mascotte?.parle) setEtat();
      head.replaceChildren(
        el("span", { class: "spin", hidden: fini || m.statut === "en_attente_validation" ? "" : null }),
        el("b", { text: MISSION_LIB[m.statut] || m.statut }),
        el("span", { class: "mission-time", text: m.duree_s != null ? ` · ${String(m.duree_s).replace(".", ",")} s` : "" }));
      if (m.plan?.length && !plan.childElementCount) {
        plan.append(el("li", { class: "plan-title", text: "Mon plan" }));
        m.plan.forEach((p) => plan.append(el("li", { text: p })));
      }
      if (m.etapes.length !== vus) {
        vus = m.etapes.length;
        steps.replaceChildren(...m.etapes.filter((e) => !["plan", "rapport"].includes(e.type)).map((e) => {
          if (e.type === "pensee") return el("li", { class: "pensee" }, el("b", { text: e.libelle || e.outil }), " · " + e.contenu);
          if (e.type === "decision_humaine") return el("li", { class: "humain", text: "Réponse de l'AFI reçue, je reprends." });
          if (e.type === "memoire") return el("li", { class: "memoire", text: "Je me souviens : " + e.contenu });
          if (e.type === "revision") return el("li", { class: "revision" }, el("b", { text: "Plan révisé" }), " · " + e.contenu);
          if (e.type === "erreur") return el("li", { class: "ko", text: e.contenu });
          return el("li", { class: (e.ok ? "obs" : "obs ko") + (e.type === "action" ? " act" : ""), text: "→ " + resumeEtape(e) });
        }));
        scrollDown();
      }
      extra.replaceChildren();
      const dossier = [...m.actions].reverse().find((a) => a.type === "dossier");
      if (dossier) {
        const det = el("details", { class: "mission-dossier" }, el("summary", { text: dossier.titre }));
        det.append(el("pre", { text: dossier.contenu }));
        extra.append(det);
      }
      const rdv = m.actions.find((a) => a.type === "rendez_vous");
      if (rdv) {
        extra.append(el("p", { class: "mission-rdv " + rdv.statut, text: `Rendez-vous ${RDV_LIB[rdv.statut] || rdv.statut}${rdv.commentaire ? " : « " + rdv.commentaire + " »" : ""}` }));
      }
      if (m.rapport) extra.append(el("p", { class: "mission-rapport", text: m.rapport }));
      if (m.erreur && fini) extra.append(el("p", { class: "ko", text: m.erreur }));
      if (m.rapport && m.rapport !== annonce && (fini || m.statut === "en_attente_validation")) {
        annonce = m.rapport; // Dalila annonce le résultat
        speak({ text: m.rapport, lang: { fr: "fr-FR", en: "en-GB", ar: "ar-SA" }[m.langue] || "fr-FR" });
      }
    };
    const poll = async () => {
      try {
        const r = await fetch(`/api/dalila/missions/${id}?session_id=${encodeURIComponent(sessionId)}`);
        if (r.status === 404) { sessionStorage.removeItem("dalila_mission"); box.remove(); return; }
        if (!r.ok) throw new Error(String(r.status));
        const m = await r.json();
        render(m);
        if (MISSION_FINIE.includes(m.statut)) { sessionStorage.removeItem("dalila_mission"); return; }
        setTimeout(poll, m.statut === "en_attente_validation" ? 8000 : 1500);
      } catch (_) { setTimeout(poll, 5000); }
    };
    poll();
    return box;
  }

  // « Confier mon projet » : pré-remplit un exemple que le visiteur adapte, puis Dalila s'en occupe
  async function offreMission() {
    try {
      const s = await (await fetch("/api/dalila/missions/statut")).json();
      if (!s.disponible) return;
      const btn = el("button", { type: "button", class: "choice mission-offre", text: "Confier mon projet à Dalila" });
      btn.addEventListener("click", () => {
        const input = $("#input");
        input.value = s.exemple;
        input.dispatchEvent(new Event("input"));
        input.focus();
        input.setSelectionRange(0, input.value.length);
      });
      const bulle = [...document.querySelectorAll("#messages .msg.bot")].pop();
      const zone = bulle?.querySelector(".choices") || bulle?.insertBefore(el("div", { class: "choices" }), bulle.querySelector(".meta"));
      zone?.prepend(btn);
    } catch (_) { /* mode agent facultatif */ }
  }

  function reprendreMission() {
    const id = sessionStorage.getItem("dalila_mission");
    if (!id) return;
    $("#messages").append(el("div", { class: "msg bot", dir: "ltr" }, "Votre projet :", missionPanel(Number(id))));
  }

  async function initIaBadge() {
    const badge = document.getElementById("ia-badge");
    if (!badge) return;
    try {
      const r = await fetch("/api/ia/statut");
      const s = await r.json();
      badge.textContent = s.agent ? (s.local ? "IA locale" : "IA") : "";
      badge.title = s.agent ? `Modèle ${s.modele}` : "";
      badge.classList.toggle("on", !!s.agent);
      badge.hidden = !s.agent;
    } catch (_) { /* badge facultatif */ }
  }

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
    setEtat("Écrit…", "occupe");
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
      setEtat();
      addBotMessage(data);
      state.history.push({ role: "user", content: text }, { role: "assistant", content: data.message });
      state.history = state.history.slice(-MAX_HISTORY);
    } catch (err) {
      typing.remove();
      setEtat();
      $("#messages").append(el("div", { class: "msg bot", text: "Je n'arrive pas à répondre pour l'instant. Réessayez dans un moment, ou contactez l'AFI : https://www.afi.nat.tn" }));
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
      e.currentTarget.title = state.tts ? "Couper la voix" : "Activer la voix";
      if (!state.tts) stopSpeaking();
    });
    $("#privacy-link").addEventListener("click", (e) => { e.preventDefault(); $("#privacy").showModal(); });
    document.querySelectorAll("dialog [data-close]").forEach((b) =>
      b.addEventListener("click", () => b.closest("dialog").close(b.dataset.close)));
  }

  // Dictée, après consentement explicite. Deux moteurs :
  // - navigateur : API Web Speech (l'audio peut être transcrit par l'éditeur du navigateur) ;
  // - hébergé : enregistrement envoyé au serveur de l'AFI, transcrit en mémoire puis effacé.
  async function loadVoice() {
    try {
      const res = await fetch("/carte/voix");
      if (res.ok) state.voice = await res.json();
    } catch { /* mode navigateur par défaut */ }
  }

  function initMic() {
    let engine = null;
    if (state.voice.mode === "heberge") {
      if (state.voice.dictee && navigator.mediaDevices?.getUserMedia && window.MediaRecorder) engine = hostedRecorder();
      $("#mic-consent-browser").hidden = true;
      $("#mic-consent-hosted").hidden = false;
    } else {
      const Rec = window.SpeechRecognition || window.webkitSpeechRecognition;
      if (Rec) engine = browserRecognizer(Rec);
    }
    if (!engine) return;
    // Consentement propre au mode : accepter la transcription par les serveurs de l'AFI ne vaut pas
    // accord pour celle du navigateur (qui peut passer par un service tiers), et inversement.
    const consentKey = `dalila_mic_${state.voice.mode}`;
    state.micAllowed = localStorage.getItem(consentKey) === "yes";
    const btn = $("#mic");
    btn.hidden = false;
    btn.addEventListener("click", () => {
      if (btn.classList.contains("busy")) return;
      if (btn.classList.contains("listening")) { engine.stop(); return; }
      if (state.micAllowed) { engine.start(btn); return; }
      const dlg = $("#mic-consent");
      dlg.addEventListener("close", function onClose() {
        dlg.removeEventListener("close", onClose);
        if (dlg.returnValue === "yes") { state.micAllowed = true; localStorage.setItem(consentKey, "yes"); engine.start(btn); }
      });
      dlg.showModal();
    });
  }

  function browserRecognizer(Rec) {
    const LANGS = { fr: "fr-FR", en: "en-US", ar: "ar-TN", tn: "ar-TN", dz: "ar-DZ", ly: "ar-LY", de: "de-DE", tr: "tr-TR" };
    let rec = null;
    return {
      start(btn) {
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
      },
      stop() { rec?.stop(); },
    };
  }

  function hostedRecorder() {
    const TYPES = ["audio/webm;codecs=opus", "audio/ogg;codecs=opus", "audio/mp4", "audio/webm"];
    let rec = null;
    let timer = null;
    return {
      async start(btn) {
        let stream;
        try {
          stream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true } });
        } catch {
          setVoiceStatus("Micro inaccessible : autorisez-le dans le navigateur, ou écrivez votre question.");
          return;
        }
        const mimeType = TYPES.find((t) => MediaRecorder.isTypeSupported(t));
        rec = new MediaRecorder(stream, mimeType ? { mimeType, audioBitsPerSecond: 32000 } : undefined);
        const chunks = [];
        rec.ondataavailable = (e) => { if (e.data.size) chunks.push(e.data); };
        rec.onstop = () => {
          clearTimeout(timer);
          stream.getTracks().forEach((t) => t.stop());
          btn.classList.remove("listening");
          const type = (rec.mimeType || mimeType || "audio/webm").split(";")[0];
          transcribeHosted(new Blob(chunks, { type }), btn);
        };
        stopSpeaking();
        rec.start();
        btn.classList.add("listening");
        setVoiceStatus(`Je vous écoute… Touchez 🎤 pour terminer (${state.voice.duree_max_s} s au maximum).`);
        timer = setTimeout(() => { if (rec.state !== "inactive") rec.stop(); }, (state.voice.duree_max_s - 0.5) * 1000);
      },
      stop() { if (rec && rec.state !== "inactive") rec.stop(); },
    };
  }

  async function transcribeHosted(blob, btn) {
    btn.classList.add("busy");
    setVoiceStatus("Transcription en cours…");
    const lang = $("#lang").value;
    try {
      const res = await fetch(`/carte/voix/dictee${lang ? `?lang=${encodeURIComponent(lang)}` : ""}`,
                              { method: "POST", headers: { "Content-Type": blob.type || "audio/webm" }, body: blob });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        setVoiceStatus(typeof data.detail === "string" ? data.detail : "Transcription impossible. Écrivez votre question.");
        return;
      }
      if (!data.texte) { setVoiceStatus("Je n'ai rien entendu. Réessayez, ou écrivez votre question."); return; }
      const input = $("#input");
      input.value = data.texte.slice(0, MAX_CHARS);
      input.dispatchEvent(new Event("input"));
      input.focus();
      setVoiceStatus("Relisez le texte, corrigez-le si besoin, puis envoyez.");
    } catch {
      setVoiceStatus("Service vocal injoignable. Écrivez votre question.");
    } finally {
      btn.classList.remove("busy");
    }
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

  initMascotte();
  initMap();
  initFiltres();
  initComposer();
  initIaBadge();
  loadVoice().finally(initMic);
  loadZones().catch(() => { $("#map-fallback").hidden = false; });
  greet().catch(() => {}).finally(() => { reprendreMission(); offreMission(); });
})();
