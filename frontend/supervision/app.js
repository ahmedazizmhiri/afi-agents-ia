/* Supervision de Dalila — écran interne des agents AFI (vanilla JS, sans build).
 * Les questions des visiteurs et le contenu des sources sont des données non fiables : tout est inséré en texte
 * (textContent), jamais en HTML. Le serveur vérifie chaque habilitation ; l'écran ne fait que masquer. */
(() => {
  "use strict";

  const TOKEN_KEY = "afi-supervision-token";
  const MIN_SESSIONS = 3;
  const LANGS = {
    fr: "Français", en: "Anglais", ar: "Arabe standard", de: "Allemand", tr: "Turc",
    tn: "Tunisien", dz: "Algérien", ly: "Libyen",
    tn_latn: "Tunisien (arabizi)", tn_arab: "Tunisien (arabe)", dz_latn: "Algérien (arabizi)",
    dz_arab: "Algérien (arabe)", ly_latn: "Libyen (arabizi)", ly_arab: "Libyen (arabe)",
  };
  const DIALECTS = new Set(["tn", "dz", "ly"]);
  const STATUTS = {
    candidat: ["wait", "⏳ En attente"], publie: ["ok", "✓ Publié"], rejete: ["ko", "✗ Rejeté"], annule: ["info", "↺ Annulé"],
  };
  const CONTROLES = {
    concept_valide: "Rattaché à un concept existant",
    conversations_distinctes: "Vu dans plusieurs conversations distinctes",
    appui_source: "Appuyé par une source ou les données AFI",
    aucune_donnee_personnelle: "Aucune donnée personnelle",
    pas_un_fait: "Pas un prix, une disponibilité ni une règle",
    sans_conflit: "Pas de conflit avec un autre concept",
    non_regression: "Aucune régression sur le jeu de test multilingue",
  };
  const ORIGINES = { visiteurs: "questions de visiteurs", agent_afi: "rattaché par un agent AFI", suggestion_llm: "suggestion du moteur de langage" };
  const ACTIONS = {
    "apprentissage.proposition": "Rattachement à un concept", "apprentissage.attente": "Contrôles — en attente",
    "apprentissage.publication": "Publication", "apprentissage.rejet": "Rejet (contrôles)",
    "apprentissage.rejet_manuel": "Rejet par un agent", "apprentissage.annulation": "Annulation d'une publication",
    "source.ajout": "Source ajoutée", "source.activation": "Source activée", "source.desactivation": "Source désactivée",
    "source.nouvelle_version": "Nouvelle version de source", "source.lecture_echec": "Échec de lecture (copie conservée)",
  };
  const SPARQL_SAMPLES = [
    ["Synonymes tunisiens en arabizi",
     `PREFIX skos: <http://www.w3.org/2004/02/skos/core#>
SELECT ?concept ?libelle WHERE {
  ?concept skos:altLabel ?libelle .
  FILTER(lang(?libelle) = "aeb-Latn")
} ORDER BY ?concept LIMIT 50`],
    ["Lots disponibles à Sfax",
     `PREFIX afi: <https://w3id.org/afi/dalila#>
PREFIX skos: <http://www.w3.org/2004/02/skos/core#>
SELECT ?lot ?surface ?prix WHERE {
  ?l a afi:Lot ; skos:prefLabel ?lot ; afi:statut "disponible" ;
     afi:superficieM2 ?surface ; afi:prixM2 ?prix ; afi:situeDansZone ?z .
  ?z afi:situeDansGouvernorat afi:gouvernorat_sfax .
} ORDER BY ?prix`],
    ["Zones et secteurs autorisés",
     `PREFIX afi: <https://w3id.org/afi/dalila#>
PREFIX skos: <http://www.w3.org/2004/02/skos/core#>
SELECT ?zone ?secteur WHERE {
  ?z a afi:ZoneIndustrielle ; skos:prefLabel ?zone ; afi:autoriseSecteur ?s .
  ?s skos:prefLabel ?secteur .
} ORDER BY ?zone ?secteur LIMIT 100`],
    ["Libellés appris et provenance",
     `PREFIX prov: <http://www.w3.org/ns/prov#>
PREFIX dcterms: <http://purl.org/dc/terms/>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
PREFIX owl: <http://www.w3.org/2002/07/owl#>
SELECT ?libelle ?concept ?origine ?version WHERE {
  ?n a prov:Entity ; rdfs:label ?libelle ; dcterms:subject ?concept ;
     dcterms:source ?origine ; owl:versionInfo ?version .
} ORDER BY DESC(?version)`],
  ];

  const state = { token: null, mode: null, csrf: null, me: null, tab: null, catalogue: null, candidats: [], selectedCand: null,
                  sources: [], selectedSource: null };

  // ------------------------------------------------------------------------------------------- utilitaires
  const $ = (sel) => document.querySelector(sel);
  const h = (tag, attrs = {}, ...children) => {
    const node = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v === undefined || v === null || v === false) continue;
      if (k === "class") node.className = v;
      else if (k === "text") node.textContent = v;
      else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
      else node.setAttribute(k, v === true ? "" : v);
    }
    for (const c of children.flat()) if (c !== null && c !== undefined && c !== false) node.append(c);
    return node;
  };
  const can = (perm) => !!state.me && state.me.permissions.includes(perm);
  const fmtInt = (n) => (n == null ? "—" : Number(n).toLocaleString("fr-FR").replace(/[\u202f\u00a0]/g, " "));
  const fmtPct = (x) => (x == null ? "—" : `${Math.round(x * 100)} %`);
  const fmtDate = (iso) => {
    if (!iso) return "—";
    const d = new Date(/[zZ]|[+-]\d\d:\d\d$/.test(iso) ? iso : iso + "Z");
    return Number.isNaN(d.getTime()) ? iso : d.toLocaleString("fr-FR", { dateStyle: "short", timeStyle: "short" });
  };
  const langLabel = (code) => LANGS[code] || code || "—";
  const langCell = (code) => h("span", { class: "lang" + (DIALECTS.has(String(code).split("_")[0]) ? " dialecte" : ""), text: langLabel(code) });
  const pill = (cls, label) => h("span", { class: `pill ${cls}`, text: label });
  const statutPill = (s) => pill(...(STATUTS[s] || ["info", s]));

  function notify(message, kind = "info") {
    const box = $("#notice");
    box.className = `notice ${kind}`;
    box.textContent = message;
    box.hidden = false;
    clearTimeout(notify.timer);
    notify.timer = setTimeout(() => { box.hidden = true; }, kind === "error" ? 9000 : 5000);
  }

  async function api(path, { method = "GET", body, query } = {}) {
    const url = new URL(path, location.origin);
    Object.entries(query || {}).forEach(([k, v]) => { if (v !== "" && v != null) url.searchParams.set(k, v); });
    const headers = {};
    if (state.token) headers.Authorization = `Bearer ${state.token}`;
    if (state.csrf && method !== "GET") headers["X-AFI-CSRF"] = state.csrf;
    if (body !== undefined) headers["Content-Type"] = "application/json";
    const res = await fetch(url, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) });
    if (res.status === 401 && state.mode === "oidc" && path !== "/api/me") {
      showLogin("Votre session a expiré. Reconnectez-vous pour continuer.");
    }
    let data = null;
    try { data = await res.json(); } catch { /* réponse non JSON */ }
    if (!res.ok) {
      const detail = data && (typeof data.detail === "string" ? data.detail
        : Array.isArray(data.detail) ? data.detail.map((d) => d.msg).join(" ; ") : null);
      const err = new Error(detail || `Erreur ${res.status}`);
      err.status = res.status;
      throw err;
    }
    return data;
  }
  const fail = (err) => notify(err.status === 403 ? `Accès refusé — ${err.message}` : err.message, "error");

  // ------------------------------------------------------------------------------------------- session
  // Mode démo : comptes fictifs à jeton. Mode SSO : session du compte AFI (cookie HttpOnly + jeton anti-CSRF).
  async function initSession() {
    const me = await api("/api/me").catch(() => null);
    state.mode = me ? me.auth_mode : "demo";
    if (state.mode !== "oidc") return initUsers();
    localStorage.removeItem(TOKEN_KEY);
    $("#user-select").hidden = true;
    if (!me || me.role === "visiteur") { showLogin(); return; }
    state.csrf = me.csrf || null;
    $("#user-name").textContent = me.name;
    $("#user-name").hidden = false;
    $("#logout-btn").hidden = false;
    await applyIdentity(me);
  }

  function showLogin(reason) {
    state.me = null;
    state.csrf = null;
    if (reason) $("#login-reason").textContent = reason;
    $("#login-link").href = `/auth/login?next=${encodeURIComponent(location.pathname + location.hash)}`;
    $("#login-card").hidden = false;
    $("#denied").hidden = true;
    $("#user-name").hidden = true;
    $("#logout-btn").hidden = true;
    $("#user-badge").textContent = "";
    document.querySelectorAll(".tabs button").forEach((b) => { b.hidden = true; });
    document.querySelectorAll(".tab-panel").forEach((p) => { p.hidden = true; });
  }

  async function logout() {
    const res = await api("/auth/logout", { method: "POST" }).catch(fail);
    if (res && res.deconnexion_idp) location.assign(res.deconnexion_idp);
    else location.reload();
  }

  async function initUsers() {
    const users = await api("/api/demo/users").catch(() => []);
    const sel = $("#user-select");
    if (!users.length) {
      sel.append(h("option", { text: "Mode démo désactivé" }));
      return;
    }
    $("#demo-banner").hidden = false;
    const order = (u) => (["agent_afi", "administrateur"].includes(u.role) ? 0 : 1);
    users.sort((a, b) => order(a) - order(b));
    for (const u of users) sel.append(h("option", { value: u.token, text: `${u.name}` }));
    const saved = localStorage.getItem(TOKEN_KEY);
    sel.value = users.some((u) => u.token === saved) ? saved : users[0].token;
    sel.addEventListener("change", () => setUser(sel.value));
    await setUser(sel.value);
  }

  async function setUser(token) {
    state.token = token;
    localStorage.setItem(TOKEN_KEY, token);
    await applyIdentity(await api("/api/me").catch(() => null));
  }

  async function applyIdentity(me) {
    state.me = me;
    $("#login-card").hidden = true;
    $("#user-badge").textContent = state.me ? state.me.role : "";
    state.selectedCand = null;
    state.selectedSource = null;
    const visible = [...document.querySelectorAll(".tabs button")].filter((b) => {
      const ok = can(b.dataset.perm);
      b.hidden = !ok;
      return ok;
    });
    $("#denied").hidden = visible.length > 0;
    if (!visible.length) {
      document.querySelectorAll(".tab-panel").forEach((p) => { p.hidden = true; });
      return;
    }
    const wanted = location.hash.slice(1);
    const target = visible.find((b) => b.dataset.tab === wanted) || visible.find((b) => b.dataset.tab === state.tab) || visible[0];
    if (can("dalila.learning.review")) {
      state.catalogue = await api("/api/dalila/apprentissage/concepts").catch(() => null);
      refreshPendingCount();
      refreshDemandesCount();
    }
    await showTab(target.dataset.tab);
  }

  async function showTab(tab) {
    state.tab = tab;
    history.replaceState(null, "", `#${tab}`);
    document.querySelectorAll(".tabs button").forEach((b) => b.setAttribute("aria-selected", String(b.dataset.tab === tab)));
    document.querySelectorAll(".tab-panel").forEach((p) => { p.hidden = p.id !== `tab-${tab}`; });
    try {
      await ({ tableau: loadDashboard, demandes: loadDemandes, apprentissage: loadCandidats, incomprises: loadIncomprises, sources: loadSources,
               ontologie: loadOntologie, journal: loadJournal }[tab])();
    } catch (err) { fail(err); }
  }

  async function refreshPendingCount() {
    try {
      const pending = await api("/api/dalila/apprentissage", { query: { statut: "candidat" } });
      const badge = $("#count-candidats");
      badge.textContent = String(pending.length);
      badge.hidden = pending.length === 0;
    } catch { /* indicateur facultatif */ }
  }

  // ------------------------------------------------------------------------------------------- demandes (agent)
  const RDV = { en_attente: ["wait", "⏳ À traiter"], approuvee: ["ok", "✓ Rendez-vous accepté"], rejetee: ["ko", "✗ Non retenu"] };
  const MISSION = {
    en_file: "en file", planification: "planification", en_cours: "en cours", en_attente_validation: "attend votre réponse",
    terminee: "terminée", arretee: "arrêtée", echec: "échec", interrompue: "interrompue",
  };

  async function refreshDemandesCount() {
    try {
      const rows = await api("/api/dalila/agent/demandes");
      const n = rows.filter((d) => d.statut === "en_attente").length;
      $("#count-demandes").textContent = String(n);
      $("#count-demandes").hidden = n === 0;
      return rows;
    } catch { return null; }
  }

  function demandeCard(d) {
    const card = h("article", { class: "card demande" });
    card.append(h("header", {},
      pill(...(RDV[d.statut] || ["info", d.statut])),
      h("span", { class: "muted", text: ` Demande n° ${d.id} · ${fmtDate(d.cree_le)}` + (d.mission ? ` · mission n° ${d.mission.id} (${MISSION[d.mission.statut] || d.mission.statut})` : "") })));
    if (d.mission) card.append(h("p", { class: "objectif" }, h("b", { text: "Projet du visiteur : " }), d.mission.objectif));
    card.append(h("p", { class: "motif" }, h("b", { text: "Motif : " }), d.contenu));
    if (d.dossier) {
      card.append(h("details", { class: "dossier" }, h("summary", { text: "📁 " + d.dossier.titre }),
        h("pre", { text: d.dossier.contenu })));
    }
    if (d.statut === "en_attente") {
      const com = h("textarea", { rows: "2", maxlength: "300", placeholder: "Message au visiteur (facultatif) : créneau proposé, pièces à apporter…" });
      const go = (decision) => async () => {
        try {
          await api(`/api/dalila/agent/demandes/${d.id}/reponse`, { method: "POST", body: { decision, commentaire: com.value.trim() || null } });
          notify(decision === "approuver" ? "Rendez-vous accepté : Dalila reprend la mission et informe le visiteur." : "Réponse enregistrée : Dalila informe le visiteur.", "ok");
          loadDemandes();
        } catch (err) { fail(err); }
      };
      card.append(com, h("div", { class: "actions" },
        h("button", { type: "button", onclick: go("approuver"), text: "✓ Accepter le rendez-vous" }),
        h("button", { type: "button", class: "secondary", onclick: go("rejeter"), text: "✗ Ne pas retenir" })));
    } else {
      card.append(h("p", { class: "muted", text: `Réponse de ${d.decide_par || "?"} le ${fmtDate(d.decide_le)}` + (d.commentaire ? ` — « ${d.commentaire} »` : "") }));
      if (d.mission?.rapport) card.append(h("p", { class: "rapport" }, h("b", { text: "Message de Dalila au visiteur : " }), d.mission.rapport));
    }
    return card;
  }

  async function loadDemandes() {
    const rows = (await refreshDemandesCount()) || [];
    $("#demandes-list").replaceChildren(...rows.map(demandeCard));
    $("#empty-demandes").hidden = rows.length > 0;
  }

  // ------------------------------------------------------------------------------------------- tableau de bord
  function kpi(label, value, sub) {
    return h("div", { class: "kpi" }, h("div", { class: "label", text: label }), h("div", { class: "value", text: value }),
             sub ? h("div", { class: "sub", text: sub }) : null);
  }

  async function loadDashboard() {
    const s = await api("/api/dalila/statistiques");
    const utiles = s.avis.utile || 0;
    const avisTotal = utiles + (s.avis.pas_utile || 0);
    const attente = s.apprentissage.candidat || 0;
    $("#kpis").replaceChildren(
      kpi("Échanges", fmtInt(s.echanges), s.donnees_perso_masquees ? `${fmtInt(s.donnees_perso_masquees)} avec données personnelles masquées` : null),
      kpi("Questions comprises", fmtPct(s.taux_compris)),
      kpi("Temps de réponse moyen", s.latence_moyenne_ms == null ? "—" : `${fmtInt(s.latence_moyenne_ms)} ms`,
          s.latence_max_ms == null ? null : `max ${fmtInt(s.latence_max_ms)} ms · limite 35 s`),
      kpi("Avis utiles", avisTotal ? fmtPct(utiles / avisTotal) : "—", avisTotal ? `${utiles} sur ${avisTotal} avis` : "aucun avis"),
      kpi("Termes en attente", fmtInt(attente), `${fmtInt(s.apprentissage.publie || 0)} publiés`),
      kpi("Version de l'ontologie", fmtInt(s.version_ontologie)),
    );

    const rows = Object.entries(s.par_langue).sort((a, b) => b[1].total - a[1].total);
    const box = $("#meter-langues");
    if (!rows.length) {
      box.replaceChildren(h("p", { class: "empty", text: "Aucun échange pour l'instant." }));
    } else {
      const grid = h("div", { class: "meters", role: "table", "aria-label": "Taux de compréhension par langue" },
        h("span", { class: "head", role: "columnheader", text: "Langue" }), h("span", { class: "head", "aria-hidden": "true" }),
        h("span", { class: "head pct", role: "columnheader", text: "Compris" }),
        h("span", { class: "head n", role: "columnheader", text: "Échanges" }));
      for (const [code, v] of rows) {
        const rate = v.total ? v.compris / v.total : 0;
        const tip = `${langLabel(code)} : ${v.compris} comprises sur ${v.total} (${fmtPct(rate)})`;
        grid.append(
          h("span", { role: "cell", title: tip }, langCell(code)),
          h("span", { class: "meter", title: tip, "aria-hidden": "true" }, h("span", { style: `width:${Math.max(rate * 100, 0.5)}%` })),
          h("span", { class: "pct", role: "cell", title: tip, text: fmtPct(rate) }),
          h("span", { class: "n", role: "cell", text: fmtInt(v.total) }),
        );
      }
      box.replaceChildren(grid);
    }

    const items = [];
    const goto = (tab, label) => h("button", { type: "button", class: "small secondary", text: label, onclick: () => showTab(tab) });
    if (attente) items.push(h("li", {}, pill("wait", "⏳"), h("span", { text: `${attente} terme(s) inconnu(s) attendent une revue.` }), goto("apprentissage", "Revoir")));
    if (s.sources.en_echec) items.push(h("li", {}, pill("ko", "✗"), h("span", { text: `${s.sources.en_echec} source(s) en échec de lecture (copie précédente conservée).` }), can("dalila.sources.manage") ? goto("sources", "Voir") : null));
    if (s.sources.injection) items.push(h("li", {}, pill("ko", "⚠"), h("span", { text: `${s.sources.injection} source(s) contenaient des consignes cachées, retirées.` }), can("dalila.sources.manage") ? goto("sources", "Voir") : null));
    if (!s.sources.actives) items.push(h("li", {}, pill("info", "ℹ"), h("span", { text: "Aucune source configurée n'est active." }), can("dalila.sources.manage") ? goto("sources", "Configurer") : null));
    const faibles = rows.filter(([, v]) => v.total >= 5 && v.compris / v.total < 0.7).map(([c]) => langLabel(c));
    if (faibles.length) items.push(h("li", {}, pill("wait", "↘"), h("span", { text: `Compréhension sous 70 % : ${faibles.join(", ")}.` }), goto("incomprises", "Analyser")));
    if (!items.length) items.push(h("li", {}, pill("ok", "✓"), h("span", { text: "Rien à signaler." })));
    $("#attention").replaceChildren(...items);
  }

  // ------------------------------------------------------------------------------------------- apprentissage
  async function loadCandidats() {
    const statut = $("#f-statut").value;
    state.candidats = await api("/api/dalila/apprentissage", { query: { statut } });
    const langSel = $("#f-langue");
    const current = langSel.value;
    const langs = [...new Set(state.candidats.map((c) => c.langue))].sort();
    langSel.replaceChildren(h("option", { value: "", text: "Toutes" }), ...langs.map((l) => h("option", { value: l, text: langLabel(l) })));
    langSel.value = langs.includes(current) ? current : "";
    renderCandidats();
    if (state.selectedCand) {
      const again = state.candidats.find((c) => c.id === state.selectedCand);
      if (again) renderCandidatDetail(again);
    }
  }

  function renderCandidats() {
    const lang = $("#f-langue").value;
    const q = $("#f-terme").value.trim().toLowerCase();
    const list = state.candidats
      .filter((c) => (!lang || c.langue === lang) && (!q || c.terme.toLowerCase().includes(q)))
      .sort((a, b) => b.conversations - a.conversations || a.terme.localeCompare(b.terme));
    const tbody = $("#t-candidats tbody");
    tbody.replaceChildren(...list.map((c) => {
      const tr = h("tr", { class: "clickable" + (c.id === state.selectedCand ? " selected" : ""), tabindex: "0" },
        h("td", {}, h("span", { class: "term", dir: "auto", text: c.terme })),
        h("td", {}, langCell(c.langue)),
        h("td", { class: "num", text: `${c.conversations} / ${MIN_SESSIONS}` }),
        h("td", { text: c.concept_libelle || "—" }),
        h("td", {}, statutPill(c.statut)));
      const open = () => { state.selectedCand = c.id; renderCandidats(); renderCandidatDetail(c); };
      tr.addEventListener("click", open);
      tr.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); open(); } });
      return tr;
    }));
    $("#empty-candidats").hidden = list.length > 0;
  }

  function conceptSelect(selected) {
    const sel = h("select", { name: "concept", required: true }, h("option", { value: "", text: "— choisir un concept —" }));
    for (const group of state.catalogue || []) {
      sel.append(h("optgroup", { label: group.libelle },
        ...group.concepts.map((c) => h("option", { value: c.code, text: c.libelle, selected: c.code === selected }))));
    }
    return sel;
  }

  function controlsList(controles) {
    const checks = controles && controles.controles;
    if (!checks) return h("p", { class: "muted", text: "Contrôles pas encore lancés." });
    return h("ul", { class: "controls" }, ...Object.entries(CONTROLES).map(([key, label]) => {
      const c = checks[key];
      if (!c) return null;
      return h("li", { class: c.ok ? "ok" : "ko" },
        h("span", { class: "icon", "aria-label": c.ok ? "réussi" : "non satisfait", text: c.ok ? "✓" : "✗" }),
        h("span", { text: label }), h("span", { class: "why", text: c.detail }));
    }));
  }

  function renderCandidatDetail(c, outcome) {
    const box = $("#candidat-detail");
    const blocks = [
      h("h2", {}, h("span", { dir: "auto", text: c.terme }), statutPill(c.statut)),
      h("p", { class: "muted" }, langCell(c.langue),
        h("span", { text: ` · vu dans ${c.conversations} conversation(s) distincte(s) · origine : ${ORIGINES[c.origine] || c.origine} · ${fmtDate(c.cree_le)}` })),
      h("h3", { text: "Exemples de questions (anonymisées)" }),
      c.exemples.length ? h("ol", { class: "examples" }, ...c.exemples.map((q) => h("li", { dir: "auto", text: q })))
        : h("p", { class: "muted", text: "Aucun exemple." }),
    ];

    if (c.statut === "candidat") {
      const form = h("form", {},
        h("h3", { text: "Rattacher à un concept" }),
        h("label", {}, "Concept", conceptSelect(c.concept)),
        h("label", {}, "Référence qui atteste ce terme (cahier des charges, page, source…) — facultatif",
          h("input", { name: "source_ref", maxlength: "300", value: c.source_ref || "", placeholder: "ex. Cahier des charges ZI, art. 3" })),
        h("button", { type: "submit", class: "secondary", text: "Enregistrer le rattachement" }));
      form.addEventListener("submit", async (e) => {
        e.preventDefault();
        const fd = new FormData(form);
        try {
          const updated = await api(`/api/dalila/apprentissage/${c.id}/proposer`, { method: "POST",
            body: { concept: fd.get("concept"), source_ref: fd.get("source_ref") || null } });
          notify(`« ${updated.terme} » rattaché à ${updated.concept_libelle}.`, "ok");
          await loadCandidats();
        } catch (err) { fail(err); }
      });
      blocks.push(form);
    } else if (c.concept_libelle) {
      blocks.push(h("p", {}, h("strong", { text: "Concept : " }), h("span", { text: c.concept_libelle })));
      if (c.source_ref) blocks.push(h("p", { class: "muted", text: `Référence : ${c.source_ref}` }));
      if (c.version_ontologie) blocks.push(h("p", { class: "muted", text: `Version de l'ontologie : ${c.version_ontologie}` }));
    }

    blocks.push(h("h3", { text: "Contrôles" }), controlsList(c.controles));
    if (outcome) blocks.push(outcome);

    const actions = h("div", { class: "actions" });
    if (c.statut === "candidat") {
      actions.append(
        h("button", { type: "button", class: "secondary", text: "Lancer les contrôles", onclick: async () => {
          try { const u = await api(`/api/dalila/apprentissage/${c.id}/controler`, { method: "POST" }); renderCandidatDetail(u); upsert(u); }
          catch (err) { fail(err); }
        } }),
        h("button", { type: "button", text: "Publier si tout est conforme", disabled: !c.concept,
                      title: c.concept ? "Contrôle puis publie dans une nouvelle version de l'ontologie" : "Rattachez d'abord le terme à un concept",
                      onclick: () => decide(c) }),
        h("button", { type: "button", class: "danger", text: "Rejeter…", onclick: () => askMotif(actions, "Motif du rejet", async (motif) => {
          await api(`/api/dalila/apprentissage/${c.id}/rejeter`, { method: "POST", body: { motif } });
          notify(`« ${c.terme} » rejeté.`, "ok");
          state.selectedCand = null;
          $("#candidat-detail").replaceChildren(h("p", { class: "muted", text: "Terme rejeté. Sélectionnez un autre terme." }));
          await loadCandidats(); refreshPendingCount();
        }) }),
      );
    } else if (c.statut === "publie") {
      actions.append(h("button", { type: "button", class: "danger", text: "Annuler la publication…", onclick: () => askMotif(actions, "Motif de l'annulation", async (motif) => {
        const r = await api(`/api/dalila/apprentissage/${c.id}/annuler`, { method: "POST", body: { motif } });
        notify(`Publication annulée : l'ontologie passe en version ${r.version_ontologie}.`, "ok");
        await loadCandidats();
      }) }));
    }
    if (actions.childElementCount) blocks.push(actions);
    box.replaceChildren(...blocks);
  }

  function upsert(c) {
    const i = state.candidats.findIndex((x) => x.id === c.id);
    if (i >= 0) state.candidats[i] = c;
  }

  async function decide(c) {
    try {
      const r = await api(`/api/dalila/apprentissage/${c.id}/decider`, { method: "POST" });
      const failed = Object.entries(r.controles).filter(([, v]) => !v.ok).map(([k]) => CONTROLES[k] || k);
      let outcome;
      if (r.statut === "publie") {
        outcome = h("div", { class: "outcome ok", text: "✓ Publié : Dalila reconnaît désormais ce terme. L'ajout est journalisé et peut être annulé." });
        notify(`« ${c.terme} » publié.`, "ok");
      } else if (r.statut === "candidat") {
        outcome = h("div", { class: "outcome wait", text: `⏳ Pas encore publiable — à satisfaire : ${failed.join(" ; ")}.` });
      } else {
        outcome = h("div", { class: "outcome ko", text: `✗ Rejeté par les contrôles : ${failed.join(" ; ")}.` });
      }
      await loadCandidats();
      refreshPendingCount();
      const fresh = await api("/api/dalila/apprentissage", { query: { statut: "" } });
      const updated = fresh.find((x) => x.id === c.id);
      if (updated) { state.selectedCand = updated.id; renderCandidatDetail(updated, outcome); }
    } catch (err) { fail(err); }
  }

  function askMotif(container, label, onConfirm) {
    if (container.querySelector(".motif")) return;
    const input = h("input", { "aria-label": label, placeholder: `${label} (obligatoire)`, minlength: "3", maxlength: "300" });
    const row = h("div", { class: "motif" }, input,
      h("button", { type: "button", class: "danger", text: "Confirmer", onclick: async () => {
        const motif = input.value.trim();
        if (motif.length < 3) { input.focus(); notify("Indiquez un motif (3 caractères au moins).", "error"); return; }
        try { await onConfirm(motif); } catch (err) { fail(err); }
      } }),
      h("button", { type: "button", class: "secondary", text: "Annuler", onclick: () => row.remove() }));
    container.after(row);
    input.focus();
  }

  // ------------------------------------------------------------------------------------------- questions incomprises
  async function loadIncomprises() {
    const langue = $("#f-inc-langue").value;
    const data = await api("/api/dalila/incomprises", { query: { langue } });
    const sel = $("#f-inc-langue");
    if (sel.options.length === 1) {
      for (const code of ["fr", "en", "ar", "tn", "dz", "ly", "de", "tr"]) sel.append(h("option", { value: code, text: langLabel(code) }));
    }
    $("#inc-chips").replaceChildren(...Object.entries(data.par_langue).sort((a, b) => b[1] - a[1]).map(([code, n]) => {
      const base = code.split("_")[0];
      return h("span", { class: "chip", text: `${langLabel(DIALECTS.has(base) ? code : base)} : ${n}` });
    }));
    $("#t-incomprises tbody").replaceChildren(...data.questions.map((q) => h("tr", {},
      h("td", { class: "nowrap", text: fmtDate(q.ts) }),
      h("td", {}, langCell(q.dialecte ? `${q.langue}_${q.ecriture}` : q.langue)),
      h("td", { dir: "auto", text: q.question }))));
    $("#empty-incomprises").hidden = data.questions.length > 0;
  }

  // ------------------------------------------------------------------------------------------- sources
  function sourceState(s) {
    const parts = [];
    if (s.dernier_statut === "ok") parts.push(pill("ok", "✓ Lue"));
    else if (s.dernier_statut === "echec") parts.push(pill("ko", "✗ Échec"));
    else parts.push(pill("info", "Jamais lue"));
    if (s.injection_detectee) parts.push(" ", pill("ko", "⚠ Consignes retirées"));
    return parts;
  }

  async function loadSources() {
    state.sources = await api("/api/dalila/sources");
    $("#t-sources tbody").replaceChildren(...state.sources.map((s) => {
      const demo = s.url.startsWith("demo://");
      const toggle = h("button", { type: "button", class: "small secondary", disabled: demo,
        text: s.active ? "Désactiver" : "Activer",
        "aria-label": `${s.active ? "Désactiver" : "Activer"} ${s.titre}`,
        onclick: async (e) => {
          e.stopPropagation();
          try {
            await api(`/api/dalila/sources/${s.id}/activation`, { method: "POST", body: { active: !s.active } });
            notify(`Source ${s.active ? "désactivée" : "activée"} : ${s.titre}.`, "ok");
            await loadSources();
          } catch (err) { fail(err); }
        } });
      const reread = h("button", { type: "button", class: "small", disabled: demo, text: "Relire",
        "aria-label": `Relire ${s.titre}`,
        onclick: async (e) => {
          e.stopPropagation();
          e.currentTarget.disabled = true;
          try {
            const r = await api(`/api/dalila/sources/${s.id}/rafraichir`, { method: "POST" });
            const msg = { ok: `nouvelle version ${r.version}`, inchange: "contenu inchangé", echec: `échec — copie v${r.version} conservée (${r.detail})`, ignore: "ignorée" }[r.statut];
            notify(`${s.titre} : ${msg}${r.injection ? " · consignes cachées retirées" : ""}.`, r.statut === "echec" ? "error" : "ok");
            await loadSources();
            if (state.selectedSource === s.id) await showSource(s.id);
          } catch (err) { fail(err); }
        } });
      const tr = h("tr", { class: "clickable" + (s.id === state.selectedSource ? " selected" : ""), tabindex: "0" },
        h("td", {}, h("span", { class: "term", text: s.titre }), h("span", { class: "url", text: `${s.type === "pdf" ? "PDF · " : ""}${s.url}` })),
        h("td", {}, s.active ? pill("ok", "✓ Oui") : pill("info", "Non"), h("div", {}, toggle)),
        h("td", { class: "num", text: s.version ? `v${s.version}` : "—" }),
        h("td", { class: "nowrap", text: fmtDate(s.derniere_lecture) }),
        h("td", {}, ...sourceState(s)),
        h("td", {}, reread));
      const open = () => showSource(s.id);
      tr.addEventListener("click", open);
      tr.addEventListener("keydown", (e) => { if (e.target === tr && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); open(); } });
      return tr;
    }));
  }

  async function showSource(id) {
    state.selectedSource = id;
    document.querySelectorAll("#t-sources tbody tr").forEach((tr, i) => tr.classList.toggle("selected", state.sources[i]?.id === id));
    try {
      const d = await api(`/api/dalila/sources/${id}`);
      const blocks = [
        h("h2", {}, h("span", { text: d.titre })),
        h("p", { class: "muted" }, h("span", { text: d.url })),
        h("p", {}, ...sourceState(d), h("span", { class: "muted", text: d.prochaine_lecture ? `  · prochaine lecture : ${fmtDate(d.prochaine_lecture)}` : "" })),
      ];
      if (d.derniere_erreur) blocks.push(h("div", { class: "alert", text: `Dernière erreur : ${d.derniere_erreur}. La copie précédente reste utilisée.` }));
      if (d.injection_detectee) blocks.push(h("div", { class: "alert", text: "Des phrases à forme d'instruction (ou du contenu masqué) ont été retirées de cette source. Le reste est utilisé comme simple donnée." }));
      blocks.push(h("h3", { text: `Copie conservée${d.longueur ? ` (${fmtInt(d.longueur)} caractères)` : ""}` }));
      blocks.push(d.extrait ? h("div", { class: "excerpt", dir: "auto", text: d.extrait + (d.longueur > d.extrait.length ? "\n…" : "") })
        : h("p", { class: "muted", text: "Aucune copie : la source n'a jamais été lue avec succès." }));
      if (d.versions.length) {
        blocks.push(h("h3", { text: "Versions" }), h("div", { class: "table-wrap" }, h("table", {},
          h("thead", {}, h("tr", {}, h("th", { text: "Version" }), h("th", { text: "Lue le" }), h("th", { class: "num", text: "Taille" }), h("th", { text: "Empreinte" }))),
          h("tbody", {}, ...d.versions.map((v) => h("tr", {},
            h("td", { text: `v${v.version}` }), h("td", { class: "nowrap", text: fmtDate(v.lu_le) }),
            h("td", { class: "num", text: fmtInt(v.longueur) }), h("td", {}, h("code", { text: v.empreinte.slice(0, 12) + "…" }))))))));
      }
      $("#source-detail").replaceChildren(...blocks);
    } catch (err) { fail(err); }
  }

  async function refreshAll(force) {
    try {
      const results = await api("/api/dalila/sources/rafraichir", { method: "POST", body: { force } });
      const n = (st) => results.filter((r) => r.statut === st).length;
      notify(results.length
        ? `${results.length} source(s) relue(s) : ${n("ok")} nouvelle(s) version(s), ${n("inchange")} inchangée(s), ${n("echec")} échec(s).`
        : "Aucune source active à relire.", n("echec") ? "error" : "ok");
      await loadSources();
    } catch (err) { fail(err); }
  }

  // ------------------------------------------------------------------------------------------- ontologie
  async function loadOntologie() {
    const s = await api("/api/dalila/statistiques");
    $("#onto-version").textContent = String(s.version_ontologie);
    const sel = $("#sparql-sample");
    if (!sel.options.length) {
      SPARQL_SAMPLES.forEach(([label], i) => sel.append(h("option", { value: String(i), text: label })));
      $("#sparql-query").value = SPARQL_SAMPLES[0][1];
    }
  }

  async function checkCoherence() {
    const box = $("#coherence");
    box.replaceChildren(h("span", { class: "muted", text: "Raisonnement OWL RL en cours…" }));
    try {
      const r = await api("/api/dalila/ontologie/coherence");
      box.replaceChildren(
        h("p", {}, r.coherent ? pill("ok", "✓ Cohérente") : pill("ko", "✗ Incohérences détectées"),
          h("span", { class: "muted", text: `  version ${r.version} · ${fmtInt(r.triplets)} triplets · ${fmtInt(r.triplets_infere)} après inférence` })),
        r.problemes.length ? h("ul", {}, ...r.problemes.map((p) => h("li", { text: p }))) : "");
    } catch (err) { box.replaceChildren(); fail(err); }
  }

  async function runSparql(e) {
    e.preventDefault();
    const out = $("#sparql-result");
    out.hidden = false;
    out.replaceChildren(h("p", { class: "muted", text: "Exécution…" }));
    try {
      const r = await api("/api/dalila/ontologie/sparql", { method: "POST", body: { query: $("#sparql-query").value } });
      if (r.type === "ASK") {
        out.replaceChildren(h("p", {}, h("strong", { text: "Réponse : " }), h("span", { text: r.boolean ? "vrai" : "faux" })));
        return;
      }
      const short = (v) => (v || "").replace("https://w3id.org/afi/dalila#", "afi:");
      out.replaceChildren(
        h("p", { class: "hint", text: `${r.rows.length} résultat(s)` }),
        h("div", { class: "table-wrap" }, h("table", {},
          h("thead", {}, h("tr", {}, ...r.vars.map((v) => h("th", { text: v })))),
          h("tbody", {}, ...r.rows.map((row) => h("tr", {}, ...r.vars.map((v) => h("td", { dir: "auto", text: short(row[v]) }))))))));
    } catch (err) {
      out.replaceChildren(h("div", { class: "alert", text: err.message }));
    }
  }

  // ------------------------------------------------------------------------------------------- journal
  function detailsText(d) {
    return Object.entries(d || {}).filter(([, v]) => v !== null && v !== undefined && !(Array.isArray(v) && !v.length))
      .map(([k, v]) => `${k} : ${typeof v === "object" ? JSON.stringify(v) : v}`).join(" · ");
  }

  async function loadJournal() {
    const rows = await api("/api/audit", { query: { module: "dalila", limit: 300 } });
    $("#t-journal tbody").replaceChildren(...rows.map((e) => h("tr", {},
      h("td", { class: "nowrap", text: fmtDate(e.ts) }),
      h("td", {}, h("span", { text: e.actor }), h("span", { class: "url", text: e.role })),
      h("td", { text: ACTIONS[e.action] || e.action }),
      h("td", { class: "nowrap", text: e.object_type ? `${e.object_type} #${e.object_id}` : "—" }),
      h("td", { class: "details-cell", dir: "auto", text: detailsText(e.details) }))));
  }

  async function verifyChain() {
    try {
      const r = await api("/api/audit/verify");
      $("#verify-result").replaceChildren(r.ok
        ? pill("ok", `✓ Chaîne intègre — ${fmtInt(r.entries)} entrées vérifiées`)
        : pill("ko", `✗ Chaîne rompue à l'entrée #${r.first_invalid_id}`));
    } catch (err) { fail(err); }
  }

  // ------------------------------------------------------------------------------------------- démarrage
  document.querySelectorAll(".tabs button").forEach((b) => b.addEventListener("click", () => showTab(b.dataset.tab)));
  window.addEventListener("hashchange", () => {
    const tab = location.hash.slice(1);
    const btn = document.querySelector(`.tabs button[data-tab="${CSS.escape(tab)}"]`);
    if (btn && !btn.hidden && tab !== state.tab) showTab(tab);
  });
  $("#f-statut").addEventListener("change", () => { state.selectedCand = null; loadCandidats().catch(fail); });
  $("#f-langue").addEventListener("change", renderCandidats);
  $("#f-terme").addEventListener("input", renderCandidats);
  $("#btn-traiter").addEventListener("click", async () => {
    try {
      const results = await api("/api/dalila/apprentissage/traiter", { method: "POST" });
      const n = (st) => results.filter((r) => r.statut === st).length;
      notify(results.length ? `${results.length} candidat(s) contrôlé(s) : ${n("publie")} publié(s), ${n("candidat")} en attente, ${n("rejete")} rejeté(s).`
        : "Aucun candidat rattaché à un concept.", "ok");
      await loadCandidats(); refreshPendingCount();
    } catch (err) { fail(err); }
  });
  $("#f-inc-langue").addEventListener("change", () => loadIncomprises().catch(fail));
  $("#btn-demandes").addEventListener("click", () => loadDemandes().catch(fail));
  $("#btn-refresh-due").addEventListener("click", () => refreshAll(false));
  $("#btn-refresh-all").addEventListener("click", () => refreshAll(true));
  $("#form-source").addEventListener("submit", async (e) => {
    e.preventDefault();
    const form = e.currentTarget;
    const fd = new FormData(form);
    try {
      const r = await api("/api/dalila/sources", { method: "POST", body: { url: fd.get("url"), titre: fd.get("titre"), type: fd.get("type") } });
      notify(`Source ajoutée et active. Elle sera lue à la prochaine relecture (ou cliquez sur « Relire »).`, "ok");
      form.reset();
      await loadSources();
      await showSource(r.id);
    } catch (err) { fail(err); }
  });
  $("#btn-coherence").addEventListener("click", checkCoherence);
  $("#sparql-sample").addEventListener("change", (e) => { $("#sparql-query").value = SPARQL_SAMPLES[Number(e.target.value)][1]; });
  $("#form-sparql").addEventListener("submit", runSparql);
  $("#btn-verify").addEventListener("click", verifyChain);

  $("#logout-btn").addEventListener("click", logout);
  initSession().catch(fail);
})();
