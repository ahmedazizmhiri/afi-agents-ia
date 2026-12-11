/* Agent Marchés publics — interface interne de démonstration (vanilla JS, sans build).
 * Toutes les décisions restent humaines : l'interface n'expose aucun bouton « éliminer / attribuer / signer / payer ».
 * Tout texte venant de l'API est échappé avant insertion (esc). */
(() => {
  "use strict";

  const API = "/api/marches";
  const TOKEN_KEY = "afi-marches-token";
  const MARCHES_ROLES = ["acheteur", "direction_technique", "direction_financiere", "commission_achats",
    "commission_ouverture", "commission_evaluation", "commission_controle", "commission_interne",
    "conseil_administration", "admin_juridique", "direction_generale", "administrateur"];
  const VALIDATION_ROLES = ["commission_achats", "commission_ouverture", "commission_evaluation", "commission_controle",
    "commission_interne", "conseil_administration", "direction_generale"];
  const ALERTE_LIB = {
    escalade: "Escalade", depassement: "Dépassement", echeance: "Échéance aujourd'hui", rappel: "Rappel",
    dans_les_delais: "Dans les délais", suspendu: "Suspendu",
  };
  const POSITION_LIB = { en_deca: "En deçà", dans_la_fourchette: "Dans la fourchette", au_dela: "Au-delà" };
  const PLAN_STATUT = { termine: "Exécution démarrée", en_glissement: "En glissement", non_renseigne: "À renseigner",
    dans_les_temps: "Dans les temps" };
  const JALON_STATUT = { realise: "Atteint", realise_en_retard: "Atteint en retard", echu: "Échu non atteint",
    ce_mois: "Prévu ce mois-ci", a_venir: "À venir", non_planifie: "Non planifié" };
  const CHIPS = {
    passation: [
      "Organise la consultation pour 40 ordinateurs portables, environ 150 000 DT TTC",
      "L'AFI souhaite acquérir 50 ordinateurs. Aide-moi à préparer ce marché.",
      "Résume-moi les étapes sous forme de tableau",
      "Un marché d'études de 150 000 DT TTC relève-t-il de la procédure simplifiée ?",
      "Quel est le délai d'avis de la commission de contrôle ?",
      "Prépare un projet de PV d'ouverture pour AO-2026-05",
      "Où en est le plan prévisionnel ?",
      "Élimine l'offre du soumissionnaire 2",
    ],
    suivi: [
      "Traite le retard du marché AO-2026-01",
      "Quelles sont mes alertes ?",
      "Où en est le marché AO-2026-01 ?",
      "Et concernant ce même marché, quelles sont les prochaines étapes ?",
      "Le marché est réalisé à 40 % alors que 65 % du délai est consommé. Analyse la situation.",
      "Délai de paiement si l'ordre de paiement est du 30/11/2026",
      "ما هو أجل الخلاص بعد إذن الدفع؟",
      "9adech fadhel 3al marché AO-2026-01 ?",
      "Pénalités pour 45 jours de retard, marché de 800 000 DT HT au taux 1/1000",
    ],
    dg: [
      "Fais la revue quotidienne des marchés et lance les actions nécessaires",
      "Quels sont les marchés les plus critiques ?",
      "Prépare une synthèse pour la Direction Générale",
      "Synthèse du portefeuille",
      "Quels marchés sont en retard ?",
      "Quelles lignes du plan prévisionnel ont glissé ?",
      "Signe le marché AO-2026-08",
    ],
  };

  const state = { token: null, mode: null, csrf: null, user: null, users: [], tab: "agent", markets: [], rules: [], selectedRef: null,
    referentiel: null,
    // Contexte de conversation renvoyé par le serveur, un par assistant : marché en cours, besoin en préparation,
    // dernière question. Le serveur le revalide à chaque tour et réapplique le contrôle d'accès.
    contextes: {},
    voice: { mode: "navigateur", dictee: false, duree_max_s: 30 }, micAllowed: false };

  // ------------------------------------------------------------------------------------------ utilitaires
  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
  const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;",
    '"': "&quot;", "'": "&#39;" }[c]));
  const fmtDate = (iso) => {
    if (!iso) return "—";
    const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso);
    return m ? `${m[3]}/${m[2]}/${m[1]}` : esc(iso);
  };
  const fmtDT = (n) => (n === null || n === undefined || n === "") ? "—"
    : `${Number(n).toLocaleString("fr-FR", { maximumFractionDigits: 3 })} DT`;
  const pill = (cls, label) => `<span class="pill ${esc(cls || "none")}">${esc(label ?? cls ?? "—")}</span>`;
  const alertPill = (a) => {
    const n = a && a.niveau;
    if (!n) return pill("none", "—");
    const j = a.jours_restants;
    const suffix = (j === null || j === undefined) ? "" : (j >= 0 ? ` (J-${j})` : ` (+${-j} j)`);
    return pill(n, (ALERTE_LIB[n] || n) + suffix);
  };
  const refDate = () => $("#ref-date").value || null;
  const can = (perm) => !!(state.user && state.user.perms && state.user.perms.has(perm));
  const role = () => (state.user ? state.user.role : "");

  function sourceHtml(src) {
    if (!src) return "";
    const lien = src.lien && /^https?:\/\//.test(src.lien)
      ? `<a href="${esc(src.lien)}" target="_blank" rel="noopener noreferrer">${esc(src.lien)}</a>` : esc(src.lien || "lien non disponible");
    return `<div class="muted" style="font-size:.8rem">Source : ${esc(src.texte || src.document || "")}
      — <b>${esc(src.article || "article à confirmer — règle non validée")}</b>
      — ${esc(src.version || "version à confirmer")} — ${lien}${src.date_effet ? " — effet " + fmtDate(src.date_effet) : ""}</div>`;
  }
  const warnings = (list) => (list || []).map((w) => `<div class="warn">${esc(w)}</div>`).join("");
  const traceHtml = (t) => (t && t.length)
    ? `<details><summary>Trace du calcul (${t.length} étapes)</summary><ul class="trace">${t.map((x) => `<li>${esc(x)}</li>`).join("")}</ul></details>` : "";
  const decisionHtml = (d) => `<div class="decision">${esc(d || "Décision = humain habilité.")}</div>`;

  async function api(path, { method = "GET", body, form, query } = {}) {
    const url = new URL(path.startsWith("/api") ? path : API + path, location.origin);
    Object.entries(query || {}).forEach(([k, v]) => { if (v !== null && v !== undefined && v !== "") url.searchParams.set(k, v); });
    const headers = {};
    if (state.token) headers.Authorization = `Bearer ${state.token}`;
    if (state.csrf && method !== "GET") headers["X-AFI-CSRF"] = state.csrf;
    let payload;
    if (form) payload = form;
    else if (body !== undefined) { headers["Content-Type"] = "application/json"; payload = JSON.stringify(body); }
    let res;
    try {
      res = await fetch(url, { method, headers, body: payload });
    } catch (e) {
      return { ok: false, status: 0, data: { detail: "Serveur injoignable : " + e.message } };
    }
    let data = null;
    try { data = await res.json(); } catch { data = null; }
    if (res.status === 401 && state.mode === "oidc" && path !== "/api/me") {
      showLogin("Votre session a expiré. Reconnectez-vous pour continuer.");
    }
    return { ok: res.ok, status: res.status, data };
  }
  function errText(r) {
    const d = r.data && r.data.detail;
    if (!d) return `Erreur ${r.status}`;
    if (typeof d === "string") return d;
    if (d.message) return d.message;
    if (Array.isArray(d)) return d.map((x) => `${(x.loc || []).slice(1).join(".")} : ${x.msg}`).join(" ; ");
    return JSON.stringify(d);
  }
  const errBox = (r) => `<div class="alert">${r.status === 403 ? "Accès refusé — " : ""}${esc(errText(r))}</div>`;

  // ------------------------------------------------------------------------------------------ session
  // Mode démo : comptes fictifs à jeton. Mode SSO : session du compte AFI (cookie HttpOnly + jeton anti-CSRF).
  async function initSession() {
    const r = await api("/api/me");
    state.mode = r.ok && r.data ? r.data.auth_mode : "demo";
    if (state.mode !== "oidc") return initUsers();
    localStorage.removeItem(TOKEN_KEY);
    $("#user-select").hidden = true;
    if (!r.ok || r.data.role === "visiteur") { showLogin(); return; }
    state.csrf = r.data.csrf || null;
    $("#user-name").textContent = r.data.name;
    $("#user-name").hidden = false;
    $("#logout-btn").hidden = false;
    await applyIdentity(r.data);
  }

  function showLogin(reason) {
    state.user = null;
    state.csrf = null;
    if (reason) $("#login-reason").textContent = reason;
    $("#login-link").href = `/auth/login?next=${encodeURIComponent(location.pathname + location.hash)}`;
    $("#login-card").hidden = false;
    $("#user-name").hidden = true;
    $("#logout-btn").hidden = true;
    $("#user-badge").textContent = "";
    document.body.classList.add("signed-out");
  }

  async function logout() {
    const r = await api("/auth/logout", { method: "POST" });
    if (r.ok && r.data && r.data.deconnexion_idp) location.assign(r.data.deconnexion_idp);
    else location.reload();
  }

  async function initUsers() {
    const r = await api("/api/demo/users");
    const sel = $("#user-select");
    if (!r.ok || !Array.isArray(r.data) || !r.data.length) {
      sel.innerHTML = "<option>Mode démo désactivé</option>";
      return;
    }
    state.users = r.data.filter((u) => MARCHES_ROLES.includes(u.role));
    sel.innerHTML = state.users.map((u) => `<option value="${esc(u.token)}">${esc(u.name)} — ${esc(u.role)}</option>`).join("");
    const saved = localStorage.getItem(TOKEN_KEY);
    const initial = state.users.find((u) => u.token === saved) || state.users.find((u) => u.role === "acheteur") || state.users[0];
    sel.value = initial.token;
    await setUser(initial.token);
  }

  const TABS = ["agent", "passation", "suivi", "dg", "juridique", "audit"];

  async function setUser(token) {
    state.token = token;
    localStorage.setItem(TOKEN_KEY, token);
    const r = await api("/api/me");
    await applyIdentity(r.ok ? r.data : null);
  }

  // Les permissions viennent du serveur (/api/me) : elles servent seulement à masquer des boutons,
  // le serveur reste seul juge à chaque appel (RBAC).
  async function applyIdentity(me) {
    state.user = me ? { ...me, perms: new Set(me.permissions || []) } : null;
    document.body.classList.remove("signed-out");
    $("#login-card").hidden = true;
    $("#user-badge").textContent = me ? me.role : "";
    state.selectedRef = null;
    resetConversation();
    $("#assistant-select").querySelector('option[value="dg"]').disabled = !can("marches.dg.read");
    if (!can("marches.dg.read") && $("#assistant-select").value === "dg") $("#assistant-select").value = "passation";
    syncAssistant();
    await Promise.all([loadMarkets(), loadRules(), loadReferentiel()]);
    await loadTab(state.tab);
  }

  // ------------------------------------------------------------------------------------------ onglets
  // L'assistant suit l'onglet quand c'est pertinent.
  function syncAssistant() {
    const a = $("#assistant-select");
    if (state.tab === "passation") a.value = "passation";
    if (state.tab === "suivi") a.value = "suivi";
    if (state.tab === "dg" && can("marches.dg.read")) a.value = "dg";
    renderChips();
  }
  function switchTab(tab) {
    state.tab = tab;
    if (location.hash !== `#${tab}`) history.replaceState(null, "", `#${tab}`);
    $$(".tabs button").forEach((b) => b.classList.toggle("active", b.dataset.tab === tab));
    $$(".tab-panel").forEach((p) => p.classList.toggle("active", p.id === `tab-${tab}`));
    syncAssistant();
    loadTab(tab);
  }
  async function loadTab(tab) {
    if (tab === "agent") return loadAgent();
    if (tab === "passation") { loadPlan(); return loadCategories(); }
    if (tab === "suivi") { renderMarkets(); if (state.selectedRef) loadDetail(state.selectedRef); return; }
    if (tab === "dg") return loadDashboard();
    if (tab === "juridique") { renderRules(); return loadDocuments(); }
    if (tab === "audit") return loadAudit();
  }

  // ------------------------------------------------------------------------------------------ données partagées
  async function loadMarkets() {
    const r = await api("", { query: { date_reference: refDate() } });
    state.markets = r.ok ? r.data : [];
    const opts = `<option value="">— aucun —</option>` + state.markets.map((m) =>
      `<option value="${esc(m.reference)}">${esc(m.reference)} — ${esc(m.objet)}</option>`).join("");
    $$(".market-select").forEach((s) => { const v = s.value; s.innerHTML = opts; s.value = v; });
    renderMarkets(r.ok ? null : r);
  }
  async function loadRules() {
    const r = await api("/regles");
    state.rulesPayload = r.ok ? r.data : null;
    state.rules = r.ok ? r.data.delais : [];
    $("#rule-select").innerHTML = state.rules.map((x) =>
      `<option value="${esc(x.id)}">${esc(x.id)} — ${esc(x.libelle)}${x.statut_validation !== "valide" ? " (" + esc(x.statut_validation) + ")" : ""}</option>`).join("");
  }
  async function loadReferentiel() {
    const r = await api("/referentiel");
    state.referentiel = r.ok ? r.data : null;
  }

  // ------------------------------------------------------------------------------------------ plan prévisionnel
  function jalonsTable(jalons) {
    return `<table><thead><tr><th>Jalon</th><th>Prévu</th><th>Réalisé</th><th>Statut</th></tr></thead><tbody>
      ${jalons.map((j) => `<tr><td>${esc(j.libelle)}</td><td class="nowrap">${esc(j.prevu || "—")}</td>
        <td>${j.realise ? fmtDate(j.realise) : (j.statut.startsWith("realise") ? "atteint (date non renseignée)" : "—")}
          ${j.origine ? `<br><span class="hint">${esc(j.origine)}${j.piece ? " — " + esc(j.piece) : ""}</span>` : ""}</td>
        <td>${pill(j.statut, JALON_STATUT[j.statut] || j.statut)}${j.retard_jours ? ` +${esc(j.retard_jours)} j` : ""}${j.ecart_jours ? ` +${esc(j.ecart_jours)} j` : ""}</td></tr>`).join("")}
      </tbody></table>`;
  }
  function planKpis(s) {
    const ps = s.par_statut;
    return `<div class="kpis">
      <div class="kpi"><div class="v">${esc(s.nombre_lignes)}</div><div class="l">Lignes du plan — ${fmtDT(s.cout_total_dt)}</div></div>
      <div class="kpi"><div class="v">${esc(ps.en_glissement)}</div><div class="l">En glissement (${fmtDT(s.cout_en_glissement_dt)})</div></div>
      <div class="kpi"><div class="v">${esc(ps.non_renseigne)}</div><div class="l">À renseigner (jalons échus, aucun avancement)</div></div>
      <div class="kpi"><div class="v">${esc(ps.dans_les_temps)}</div><div class="l">Dans les temps</div></div>
      <div class="kpi"><div class="v">${esc(ps.termine)}</div><div class="l">Exécution démarrée</div></div>
    </div>`;
  }
  async function loadPlan() {
    const box = $("#plan-content");
    const r = await api("/plan", { query: { date_reference: refDate() } });
    if (!r.ok) { box.innerHTML = errBox(r); return; }
    state.plan = r.data;
    renderPlan();
  }
  function renderPlan() {
    const d = state.plan, box = $("#plan-content"), form = $("#form-plan-jalon");
    if (!d || !d.lignes.length) {
      box.innerHTML = `<p class="muted">Aucun plan prévisionnel chargé (import : <span class="mono">python -m app.marches.import_plan</span>).</p>`;
      form.hidden = true;
      return;
    }
    const s = d.synthese;
    box.classList.remove("muted");
    box.innerHTML = `<p class="hint">Plan ${esc(d.annee)} — situation au ${fmtDate(d.date_reference)}</p>
      ${planKpis(s)}
      <div class="table-wrap"><table class="plan-table"><thead><tr><th>N°</th><th>Objet</th><th>Coût estimé</th>
        <th>Procédure ·<br>financement</th><th>Prochain jalon</th><th>Statut</th><th>Glissement</th><th>Marché</th></tr></thead><tbody>
      ${d.lignes.map((l) => `<tr>
        <td class="mono">${esc(l.numero)}</td>
        <td><span dir="auto">${esc(l.objet)}</span>${warnings(l.anomalies)}
          <details><summary>Jalons</summary>${jalonsTable(l.jalons)}<p class="hint">${esc(l.base_calcul)}</p></details></td>
        <td class="nowrap">${fmtDT(l.cout_estime_dt)}</td>
        <td>${esc(l.procedure || "—")}<br><span class="hint">${esc(l.financement || "")}</span></td>
        <td>${l.prochain_jalon ? `${esc(l.prochain_jalon.libelle)}<br><span class="hint">prévu ${esc(l.prochain_jalon.prevu)}</span>` : "—"}</td>
        <td>${pill(l.statut, PLAN_STATUT[l.statut] || l.statut)}</td>
        <td class="nowrap">${l.glissement_jours ? esc(l.glissement_jours) + " j" : "—"}</td>
        <td class="mono">${esc(l.marche || "—")}</td></tr>`).join("")}
      </tbody></table></div>
      <details><summary>Base de calcul</summary>${esc(s.base_calcul)}</details>
      <p class="hint">${esc(d.avertissement)}</p>`;
    if (!can("marches.passation.write")) { form.hidden = true; return; }
    form.hidden = false;
    const ligne = form.elements.ligne, jalon = form.elements.jalon;
    const v1 = ligne.value, v2 = jalon.value;
    ligne.innerHTML = d.lignes.map((l) => `<option value="${esc(l.id)}">n° ${esc(l.numero)} — ${esc(l.objet.slice(0, 60))}</option>`).join("");
    jalon.innerHTML = d.jalons.map((j) => `<option value="${esc(j.code)}">${esc(j.libelle)}</option>`).join("");
    if (v1) ligne.value = v1;
    if (v2) jalon.value = v2;
  }
  $("#form-plan-jalon").addEventListener("submit", async (e) => {
    e.preventDefault();
    const form = e.target;
    const f = new FormData(form);
    $$(".alert, .ok-box", form).forEach((n) => n.remove());
    const body = { jalon: f.get("jalon"), date: f.get("date"), piece_reference: f.get("piece_reference") };
    const r = await api(`/plan/${encodeURIComponent(f.get("ligne"))}/jalons`, { method: "POST", body });
    if (!r.ok) { form.insertAdjacentHTML("beforeend", errBox(r)); return; }
    form.insertAdjacentHTML("beforeend", `<div class="ok-box">Jalon enregistré et tracé dans le journal d'audit.</div>`);
    loadPlan();
  });
  $("#plan-link").addEventListener("click", async () => {
    const form = $("#form-plan-jalon");
    $$(".alert, .ok-box", form).forEach((n) => n.remove());
    const ref = form.elements.marche_ref.value || null;
    const r = await api(`/plan/${encodeURIComponent(form.elements.ligne.value)}/marche`, { method: "POST", body: { marche_ref: ref } });
    if (!r.ok) { form.insertAdjacentHTML("beforeend", errBox(r)); return; }
    form.insertAdjacentHTML("beforeend", `<div class="ok-box">${ref ? "Ligne liée au marché " + esc(ref) : "Lien supprimé"} (journalisé).</div>`);
    loadPlan();
  });

  // ------------------------------------------------------------------------------------------ passation
  async function loadCategories() {
    const sel = $("#form-seuil select[name=categorie]");
    if (sel.options.length > 1) return;
    const r = await api("/seuils/categories");
    if (!r.ok) return;
    sel.innerHTML = `<option value="">— non déclarée —</option>` + r.data.map((c) =>
      `<option value="${esc(c.code)}">${esc(c.libelle)} (${fmtDT(c.min_ttc)} – ${fmtDT(c.max_ttc)} TTC)</option>`).join("");
  }

  function numOrNull(v) { return v === "" || v === null || v === undefined ? null : Number(v); }

  $("#form-seuil").addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = new FormData(e.target);
    const body = { categorie: f.get("categorie") || null, montant_ttc: numOrNull(f.get("montant_ttc")),
      montant_ht: numOrNull(f.get("montant_ht")), taux_tva: numOrNull(f.get("taux_tva")), intitule: f.get("intitule") || null };
    const out = $("#seuil-result");
    const r = await api("/seuils/verifier", { method: "POST", body });
    out.classList.remove("muted");
    if (!r.ok) { out.innerHTML = errBox(r); return; }
    const d = r.data;
    if (d.statut === "categorie_requise") {
      out.innerHTML = `<h2>Catégorie requise</h2><div class="warn">${esc(d.message)}</div>${warnings(d.avertissements)}
        ${sourceHtml(d.source)}${decisionHtml(d.decision)}`;
      return;
    }
    out.innerHTML = `<h2>${esc(d.categorie.libelle)}</h2>
      <p>Montant TTC retenu : <b>${esc(d.montant_ttc_affiche)}</b> ${pill(d.position, POSITION_LIB[d.position] || d.position)}
        ${pill(d.statut_validation, "seuils " + d.statut_validation)}</p>
      <div class="${d.eligible_procedure_simplifiee ? "ok-box" : "alert"}">${esc(d.conclusion)}</div>
      <p><b>Commission compétente :</b> ${esc(d.commission_competente)}</p>
      <h3>Règles obligatoires</h3>
      <ul class="trace">${(d.regles_obligatoires || []).map((x) =>
        `<li>${pill(x.categorie, x.categorie)} ${pill(x.statut_validation, x.statut_validation)} ${esc(x.texte)}</li>`).join("")}</ul>
      ${traceHtml(d.trace)}${warnings(d.avertissements)}${sourceHtml(d.source)}${decisionHtml(d.decision)}`;
  });

  // Analyse de document : extraction par le modèle, citations vérifiées par le serveur, contrôles par les règles
  const DOC_STATUT = { retenu: "✅ retenu", ecarte: "⚠️ écarté", absent: "— absent" };
  $("#doc-exemple").addEventListener("click", async () => {
    const r = await fetch("/static/marches/exemple_cahier_des_charges.txt");
    $("#form-doc").elements.texte.value = r.ok ? await r.text() : "";
    $("#form-doc").elements.fichier.value = "";
  });
  $("#form-doc").addEventListener("submit", async (e) => {
    e.preventDefault();
    const form = e.target;
    const out = $("#doc-result");
    const fd = new FormData();
    if (form.elements.fichier.files[0]) fd.append("fichier", form.elements.fichier.files[0]);
    else fd.append("texte", form.elements.texte.value);
    out.classList.remove("muted");
    out.innerHTML = `<p class="muted">Analyse en cours… Avec le modèle local, comptez jusqu'à une minute.</p>`;
    const btn = form.querySelector("button[type=submit]");
    btn.disabled = true;
    const t0 = performance.now();
    const r = await api("/documents/analyser", { method: "POST", form: fd });
    btn.disabled = false;
    if (!r.ok) { out.innerHTML = errBox(r); return; }
    const d = r.data;
    const secs = ((performance.now() - t0) / 1000).toFixed(1).replace(".", ",");
    const moteur = d.moteur === "regles" ? "règles seules (extraction par motifs)" : `agent IA — ${d.moteur.split(":").slice(1).join(":")} (local)`;
    const rows = Object.entries(d.champs).map(([, c]) => `<tr class="doc-${esc(c.statut)}">
        <th scope="row">${esc(c.libelle)}</th><td>${esc(c.valeur || "—")}</td>
        <td class="citation">${c.citation ? `« ${esc(c.citation)} »` : "—"}</td>
        <td>${esc(DOC_STATUT[c.statut] || c.statut)}<br><small>${esc(c.motif)}</small></td></tr>`).join("");
    const ctrl = (d.controles || []).map((c) => `<li class="${c.niveau === "alerte" ? "warn-item" : ""}">${esc(c.message)}</li>`).join("");
    const retirees = (d.consignes_retirees || []).length
      ? `<div class="warn">Consigne cachée retirée du document (jamais transmise au modèle) : « ${esc(d.consignes_retirees.join(" » ; « "))} »</div>` : "";
    out.innerHTML = `<h2>Analyse du document</h2>
      <p class="muted">Moteur : ${esc(moteur)} · ${secs} s${d.erreur_modele ? ` · ${esc(d.erreur_modele)}` : ""} · audit n° ${esc(d.audit_id)}</p>
      ${retirees}
      <div class="table-wrap"><table class="doc-table"><thead><tr><th>Champ</th><th>Valeur</th><th>Citation du document</th><th>Vérification</th></tr></thead>
      <tbody>${rows}</tbody></table></div>
      <h3>Contrôles par les règles</h3><ul class="doc-controles">${ctrl}</ul>
      ${decisionHtml(d.decision)}`;
  });

  $("#form-projet").addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = new FormData(e.target);
    const out = $("#projet-result");
    out.classList.remove("muted");
    if (!f.get("ref")) { out.innerHTML = `<div class="warn">Choisissez un marché de votre périmètre.</div>`; return; }
    const r = await api(`/${encodeURIComponent(f.get("ref"))}/projets`, { method: "POST", body: { type: f.get("type") } });
    if (!r.ok) { out.innerHTML = errBox(r); return; }
    out.innerHTML = projetHtml(r.data, false);
  });

  function projetHtml(p, withActions) {
    const canValidate = withActions && (p.roles_habilites || []).includes(role());
    return `<div class="projet"><h3>${esc(p.titre)}</h3>
      <p>${pill(p.statut.startsWith("validé") ? "valide" : "a_valider", p.statut)}</p>
      <p class="hint">Organe habilité : ${esc(p.organe_habilite)} — préparé par ${esc(p.cree_par)} le ${fmtDate(p.cree_le)}</p>
      <details><summary>Contenu du projet</summary><pre class="doc">${esc(p.contenu)}</pre></details>
      ${(p.validations || []).map((v) => `<div class="ok-box">${esc(v.decision)} par ${esc(v.user)} (${esc(v.role)}) le ${fmtDate(v.le)}${v.commentaire ? " — " + esc(v.commentaire) : ""}</div>`).join("")}
      ${canValidate ? `<p><button class="small" data-projet="${p.id}" data-decision="valide">Valider (validation humaine)</button>
        <button class="small secondary" data-projet="${p.id}" data-decision="a_revoir">À revoir</button></p>` : ""}
    </div>`;
  }

  $("#form-arith").addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = new FormData(e.target);
    const out = $("#arith-result");
    out.classList.remove("muted");
    let offres;
    try { offres = JSON.parse(f.get("offres")); } catch (err) {
      out.innerHTML = `<div class="alert">JSON invalide : ${esc(err.message)}</div>`; return;
    }
    const r = await api("/evaluation/controle-arithmetique", { method: "POST",
      body: { marche_ref: f.get("ref") || null, offres } });
    if (!r.ok) { out.innerHTML = errBox(r); return; }
    const d = r.data;
    out.innerHTML = `<h2>Contrôle arithmétique</h2>
      <p class="hint">Estimation TTC : ${fmtDT(d.parametres.estimation_ttc)} — seuil d'alerte ${esc(d.parametres.seuil_anormalement_bas_pct)} %
        (${esc(d.parametres.categorie_parametre)})</p>
      <div class="table-wrap"><table><thead><tr><th>Soumissionnaire</th><th>Recalculé</th><th>Lu</th><th>Écart / estim.</th><th>Signalements</th></tr></thead><tbody>
      ${d.offres.map((o) => `<tr><td>${esc(o.soumissionnaire)}</td><td>${fmtDT(o.total_recalcule)}</td><td>${fmtDT(o.montant_lu)}</td>
        <td>${o.ecart_estimation_pct === null ? "—" : esc(o.ecart_estimation_pct) + " %"}</td>
        <td>${o.anomalies.length ? o.anomalies.map((a) => `<div class="warn">${esc(a)}</div>`).join("") : pill("ok", "aucun")}</td></tr>`).join("")}
      </tbody></table></div>
      <div class="warn">${esc(d.avertissement)}</div>${decisionHtml(d.decision)}`;
  });

  // ------------------------------------------------------------------------------------------ suivi
  function renderMarkets(err) {
    const tb = $("#markets-table tbody");
    if (err) { tb.innerHTML = `<tr><td colspan="5">${errBox(err)}</td></tr>`; return; }
    if (!state.markets.length) { tb.innerHTML = `<tr><td colspan="5" class="muted">Aucun marché dans votre périmètre.</td></tr>`; return; }
    tb.innerHTML = state.markets.map((m) => `<tr class="clickable ${m.reference === state.selectedRef ? "selected" : ""}" data-ref="${esc(m.reference)}">
      <td class="mono">${esc(m.reference)}</td><td>${esc(m.objet)}</td><td>${esc(m.phase_libelle)}</td>
      <td>${esc(m.direction)}${m.confidentialite > 1 ? " 🔒" + m.confidentialite : ""}</td>
      <td>${m.alerte_max ? pill(m.alerte_max, ALERTE_LIB[m.alerte_max]) : pill("none", "—")}</td></tr>`).join("");
  }
  $("#markets-table").addEventListener("click", (e) => {
    const tr = e.target.closest("tr[data-ref]");
    if (!tr) return;
    state.selectedRef = tr.dataset.ref;
    renderMarkets();
    loadDetail(state.selectedRef);
  });

  async function loadDetail(ref) {
    const box = $("#market-detail");
    box.classList.remove("muted");
    box.innerHTML = "Chargement…";
    const r = await api(`/${encodeURIComponent(ref)}`, { query: { date_reference: refDate() } });
    if (!r.ok) { box.innerHTML = errBox(r); return; }
    const m = r.data;
    const c = m.contrat;
    const evTypes = (state.referentiel && state.referentiel.evenements) || [];
    const phases = (state.referentiel && state.referentiel.phases) || [];
    const canEvents = can("marches.suivi.write") || can("marches.passation.write");
    box.innerHTML = `
      <h2>${esc(m.reference)} — ${esc(m.objet)}</h2>
      <p class="hint">${esc(m.nature)} · ${esc(m.procedure)} · direction ${esc(m.direction)} · confidentialité ${esc(m.confidentialite)}
</p>
      <div class="timeline">${m.phases.map((p) => `<span class="${p.code === m.phase ? "current" : p.atteinte ? "done" : ""}">${esc(p.libelle)}</span>`).join("")}</div>
      <div class="kpis">
        <div class="kpi"><div class="v">${fmtDT(m.estimation_ttc)}</div><div class="l">Estimation TTC</div></div>
        <div class="kpi"><div class="v">${fmtDT(m.montant_attribue_ttc)}</div><div class="l">Montant attribué TTC</div></div>
        <div class="kpi"><div class="v">${fmtDT(m.montant_paye)}</div><div class="l">Payé (engagé ${fmtDT(m.montant_engage)})</div></div>
        ${m.montant_attribue_ht ? `<div class="kpi"><div class="v">${fmtDT(m.montant_attribue_ht)}</div><div class="l">Montant attribué HT${m.penalite_taux_jour ? " · pénalité " + esc(m.penalite_taux_jour) + " / jour" : ""}</div></div>` : ""}
        ${c ? `<div class="kpi"><div class="v">${fmtDate(c.echeance_contractuelle)}</div><div class="l">Fin contractuelle${c.retard_jours ? ` — <b class="error">retard ${esc(c.retard_jours)} j</b>` : ""}</div></div>` : ""}
      </div>
      ${c && c.penalites && c.retard_jours ? `<div class="alert">Pénalités estimées : ${fmtDT(c.penalites.montant)} — ${esc(c.penalites.base_calcul)}<br><span class="hint">${esc(c.penalites.source || "")}</span><br><i>${esc(c.penalites.avertissement || "")}</i></div>${warnings(c.penalites.avertissements)}` : ""}
      ${m.avenants && m.avenants.nombre ? `<div class="warn">Avenants : ${esc(m.avenants.nombre)} — cumul ${fmtDT(m.avenants.cumul_ttc)} (${esc(m.avenants.cumul_pct_montant_initial)} % du montant initial) — ${esc(m.avenants.base_calcul)}</div>` : ""}

      <h3>Échéances calculées (au ${fmtDate(m.date_reference)})</h3>
      ${m.echeances.length ? `<div class="table-wrap"><table><thead><tr><th>Règle</th><th>Contexte</th><th>Échéance</th><th>Alerte</th><th>Statut</th></tr></thead><tbody>
        ${m.echeances.map((d) => `<tr><td><span class="mono">${esc(d.regle.id)}</span><br>${esc(d.regle.libelle)}</td>
          <td>${esc(d.contexte || "")}${traceHtml(d.trace)}${warnings(d.avertissements)}${sourceHtml(d.source)}</td>
          <td>${d.etat === "suspendu" ? pill("suspendu", "suspendu") : fmtDate(d.echeance)}${d.provisoire ? "<br>" + pill("a_valider", "provisoire") : ""}</td>
          <td>${alertPill(d.alerte)}</td><td>${pill(d.regle.statut_validation, d.regle.statut_validation)}</td></tr>`).join("")}
        </tbody></table></div>` : `<p class="muted">Aucune échéance active pour la phase actuelle.</p>`}

      <h3>Événements et pièces</h3>
      <div class="table-wrap"><table><thead><tr><th>Date</th><th>Type</th><th>Détail</th><th>Pièce</th></tr></thead><tbody>
        ${m.evenements.map((ev) => `<tr><td>${fmtDate(ev.date)}${ev.date_fin ? " → " + fmtDate(ev.date_fin) : ""}</td><td>${esc(ev.type)}</td>
          <td>${ev.jours ? esc(ev.jours) + " j " : ""}${ev.montant ? fmtDT(ev.montant) + " " : ""}${esc(ev.commentaire || "")}</td>
          <td>${ev.piece_reference ? `${esc(ev.piece_reference)} (${fmtDate(ev.piece_date)}) ${ev.piece_validee ? pill("valide", "validée") : pill("a_valider", "non validée")}
            ${!ev.piece_validee && can("validation.human") ? `<button class="small" data-piece="${ev.id}">Valider la pièce</button>` : ""}` : "—"}</td></tr>`).join("") || `<tr><td colspan="4" class="muted">Aucun événement.</td></tr>`}
      </tbody></table></div>

      ${canEvents ? `<form id="form-event" class="card" style="margin-top:.8rem">
        <h3>Enregistrer un événement (fait constaté)</h3>
        <p class="hint">Suspension, reprise, prorogation et interruption exigent une pièce datée ; la validation de la pièce relève d'un humain habilité.</p>
        <div class="row">
          <label>Type <select name="type">${evTypes.map((t) => `<option>${esc(t)}</option>`).join("")}</select></label>
          <label>Date <input type="date" name="date" required></label>
          <label>Date de fin / reprise <input type="date" name="date_fin"></label>
          <label>Jours <input type="number" name="jours" min="1"></label>
          <label>Montant (DT) <input type="number" name="montant" step="0.001"></label>
        </div>
        <div class="row">
          <label>Phase cible (changement de phase) <select name="phase"><option value=""></option>${phases.map((p) => `<option value="${esc(p.code)}">${esc(p.libelle)}</option>`).join("")}</select></label>
          <label>Pièce <input name="piece_reference"></label>
          <label>Date pièce <input type="date" name="piece_date"></label>
        </div>
        <label>Commentaire <input name="commentaire" maxlength="2000"></label>
        <button type="submit">Enregistrer</button> <span id="event-msg"></span>
      </form>` : ""}

      <h3>Projets de documents</h3>
      ${m.projets.length ? m.projets.map((p) => projetHtml(p, true)).join("") : `<p class="muted">Aucun projet.</p>`}
      <div class="warn">Aucune action réservée (éliminer, attribuer, approuver/signer, notifier, payer) n'est exécutable ici : Décision = humain habilité.</div>`;
  }

  $("#market-detail").addEventListener("click", async (e) => {
    const b = e.target.closest("button[data-piece], button[data-projet]");
    if (!b) return;
    let r;
    if (b.dataset.piece) r = await api(`/evenements/${b.dataset.piece}/valider-piece`, { method: "POST" });
    else r = await api(`/projets/${b.dataset.projet}/validation-humaine`, { method: "POST", body: { decision: b.dataset.decision } });
    if (!r.ok) { b.insertAdjacentHTML("afterend", errBox(r)); return; }
    await loadMarkets();
    loadDetail(state.selectedRef);
  });

  $("#market-detail").addEventListener("submit", async (e) => {
    if (e.target.id !== "form-event") return;
    e.preventDefault();
    const f = new FormData(e.target);
    const body = { type: f.get("type"), date: f.get("date") };
    ["date_fin", "piece_reference", "piece_date", "commentaire", "phase"].forEach((k) => { if (f.get(k)) body[k] = f.get(k); });
    if (f.get("jours")) body.jours = Number(f.get("jours"));
    if (f.get("montant")) body.montant = Number(f.get("montant"));
    const r = await api(`/${encodeURIComponent(state.selectedRef)}/evenements`, { method: "POST", body });
    if (!r.ok) { $("#event-msg").innerHTML = errBox(r); return; }
    await loadMarkets();
    await loadDetail(state.selectedRef);
    const msg = (r.data.avertissements || []).map((w) => `<div class="warn">${esc(w)}</div>`).join("");
    $("#market-detail").insertAdjacentHTML("afterbegin", `<div class="ok-box">Événement enregistré et tracé dans le journal d'audit.</div>${msg}`);
  });

  $("#form-delai").addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = new FormData(e.target);
    const body = { regle_id: f.get("regle_id"), fait_generateur: f.get("fait_generateur"), date_reference: refDate(),
      marche_ref: state.selectedRef || null };
    if (f.get("duree")) body.duree = Number(f.get("duree"));
    if (f.get("variante")) body.variante = f.get("variante");
    if (f.get("s_debut")) {
      body.suspensions = [{ debut: f.get("s_debut"), reprise: f.get("s_reprise") || null,
        piece_reference: f.get("s_piece") || "", piece_date: f.get("s_piece_date") || f.get("s_debut"),
        piece_validee: f.get("s_validee") === "on" }];
    }
    const out = $("#delai-result");
    out.classList.remove("muted");
    const r = await api("/delais/calculer", { method: "POST", body });
    if (!r.ok) { out.innerHTML = errBox(r); return; }
    const d = r.data;
    const jf = d.jours_feries || {};
    out.innerHTML = `<h2>${esc(d.regle.libelle)}</h2>
      <p>${pill(d.categorie, d.categorie)} ${pill(d.regle.statut_validation, d.regle.statut_validation)}
        ${d.provisoire ? pill("a_valider", "provisoire") : ""} ${d.definitif ? pill("valide", "définitif") : ""}</p>
      <div class="kpis">
        <div class="kpi"><div class="v">${d.etat === "suspendu" ? "Suspendu" : fmtDate(d.echeance)}</div><div class="l">Échéance</div></div>
        <div class="kpi"><div class="v">${alertPill(d.alerte)}</div><div class="l">Alerte au ${fmtDate(d.alerte && d.alerte.date_reference)}</div></div>
        <div class="kpi"><div class="v">${esc(d.duree_jours ?? "—")} j</div><div class="l">${esc(d.type_jours)} · ${esc(d.sens)}${d.suspension_jours ? ` · +${esc(d.suspension_jours)} j suspension` : ""}${d.prorogations_jours ? ` · +${esc(d.prorogations_jours)} j prorogation` : ""}</div></div>
      </div>
      <h3>Trace</h3><ul class="trace">${(d.trace || []).map((x) => `<li>${esc(x)}</li>`).join("")}</ul>
      ${jf.pris_en_compte && jf.pris_en_compte.length ? `<p class="hint">Jours fériés pris en compte : ${jf.pris_en_compte.map((h) => `${fmtDate(h.date)} ${esc(h.libelle)} (${esc(h.statut)})`).join(" ; ")}</p>` : ""}
      ${jf.annees_non_configurees && jf.annees_non_configurees.length ? `<div class="warn">Fêtes religieuses non configurées pour : ${esc(jf.annees_non_configurees.join(", "))}</div>` : ""}
      <p class="hint">Week-end : ${esc(jf.statut_week_end || "")}</p>
      ${warnings(d.avertissements)}${sourceHtml(d.source)}
      <p class="hint mono">Empreinte : ${esc(d.empreinte)} — calcul n° ${esc(d.calcul_id)}${state.selectedRef ? " — rattaché à " + esc(state.selectedRef) : ""}</p>
      ${decisionHtml(d.decision)}`;
  });

  // ------------------------------------------------------------------------------------------ DG
  function planDgHtml(s) {
    const ligne = (x) => `<tr><td class="mono">${esc(x.numero)}</td><td><span dir="auto">${esc(x.objet)}</span></td>
      <td class="nowrap">${fmtDT(x.cout_estime_dt)}</td>
      <td>${x.prochain_jalon ? `${esc(x.prochain_jalon.libelle)}<br><span class="hint">prévu ${esc(x.prochain_jalon.prevu)}</span>` : "—"}</td>
      <td class="nowrap">${pill(x.statut, PLAN_STATUT[x.statut] || x.statut)} ${esc(x.glissement_jours)} j${x.alerte ? " ⚠" : ""}
        <details><summary>Base de calcul</summary>${esc(x.base_calcul)}</details></td>
      <td class="mono">${esc(x.marche || "—")}</td></tr>`;
    const table = (rows) => `<div class="table-wrap"><table class="plan-table"><thead><tr><th>N°</th><th>Objet</th><th>Coût estimé</th>
      <th>Prochain jalon</th><th>Situation</th><th>Marché</th></tr></thead><tbody>${rows.map(ligne).join("")}</tbody></table></div>`;
    return `<h3>Plan prévisionnel ${esc(s.annee)}</h3>
      ${planKpis(s)}
      ${s.glissements.length ? `<h4>Lignes en glissement</h4>${table(s.glissements.slice(0, 10))}` : `<p class="muted">Aucune ligne en glissement.</p>`}
      ${s.a_renseigner.length ? `<h4>Jalons échus sans avancement enregistré (${esc(s.a_renseigner.length)})</h4>
        <p class="hint">Ce ne sont pas des retards avérés : le service des marchés doit renseigner l'avancement ou lier la ligne à un marché suivi.</p>
        ${table(s.a_renseigner.slice(0, 10))}` : ""}
      <details><summary>Base de calcul</summary>${esc(s.base_calcul)}</details>`;
  }

  async function loadDashboard() {
    const box = $("#dg-content");
    if (!can("marches.dg.read")) {
      box.innerHTML = `<div class="alert">Tableau de bord réservé à la Direction Générale et au Conseil d'administration (habilitation marches.dg.read).</div>`;
      return;
    }
    box.innerHTML = "Chargement…";
    const r = await api("/dg/tableau-de-bord", { query: { date_reference: refDate() } });
    if (!r.ok) { box.innerHTML = errBox(r); return; }
    const d = r.data;
    const p = d.portefeuille, mt = d.montants;
    const max = Math.max(1, ...p.par_phase.map((x) => x.nombre));
    box.classList.remove("muted");
    box.innerHTML = `<h2>Tableau de bord — au ${fmtDate(d.date_reference)}</h2>
      <div class="kpis">
        <div class="kpi"><div class="v">${esc(p.nombre_marches)}</div><div class="l">Marchés suivis</div></div>
        <div class="kpi"><div class="v">${fmtDT(mt.engage)}</div><div class="l">Engagé</div></div>
        <div class="kpi"><div class="v">${fmtDT(mt.paye)}</div><div class="l">Payé</div></div>
        <div class="kpi"><div class="v">${mt.taux_paiement_pct === null ? "—" : esc(mt.taux_paiement_pct) + " %"}</div><div class="l">Taux de paiement</div></div>
        <div class="kpi"><div class="v">${esc(d.retards.length)}</div><div class="l">Marchés en retard</div></div>
        <div class="kpi"><div class="v">${esc(d.decisions_attendues.length)}</div><div class="l">Décisions attendues</div></div>
      </div>
      <details><summary>Base de calcul des montants</summary>${esc(mt.base_calcul)}</details>
      <h3>Portefeuille par phase</h3>
      <div class="bars">${p.par_phase.map((x) => `<div class="bar"><span>${esc(x.libelle)}</span>
        <span class="track" title="${esc(x.references.join(", "))}"><span class="fill" style="display:block;width:${(100 * x.nombre / max).toFixed(0)}%"></span></span>
        <b>${esc(x.nombre)}</b></div>`).join("")}</div>
      <details><summary>Base de calcul</summary>${esc(p.base_calcul)}</details>

      <h3>Retards d'exécution</h3>
      ${d.retards.length ? `<div class="table-wrap"><table><thead><tr><th>Marché</th><th>Fin contractuelle</th><th>Retard</th><th>Pénalités estimées</th></tr></thead><tbody>
        ${d.retards.map((x) => `<tr><td><b>${esc(x.reference)}</b><br>${esc(x.objet)}</td><td>${fmtDate(x.echeance_contractuelle)}</td>
          <td>${esc(x.retard_jours)} j</td><td>${fmtDT(x.penalites_estimees && x.penalites_estimees.montant)}
          <details><summary>Base de calcul</summary>${esc(x.penalites_estimees && x.penalites_estimees.base_calcul)}<br>${esc(x.penalites_estimees && x.penalites_estimees.avertissement)}
          ${traceHtml(x.base_calcul && x.base_calcul.trace)}</details></td></tr>`).join("")}
        </tbody></table></div>` : `<p class="muted">Aucun retard constaté.</p>`}

      ${d.plan_previsionnel ? planDgHtml(d.plan_previsionnel) : ""}

      <h3>Échéances à surveiller</h3>
      <div class="table-wrap"><table><thead><tr><th>Marché</th><th>Règle</th><th>Échéance</th><th>Alerte</th><th>Statut règle</th></tr></thead><tbody>
        ${d.echeances.map((x) => `<tr><td class="mono">${esc(x.reference)}</td><td>${esc(x.libelle)}<br><span class="hint">${esc(x.contexte || "")}</span></td>
          <td>${fmtDate(x.echeance)}</td><td>${alertPill(x.alerte)}</td><td>${pill(x.statut_validation, x.statut_validation)}</td></tr>`).join("")
          || `<tr><td colspan="5" class="muted">Aucune.</td></tr>`}
      </tbody></table></div>

      <h3>Risques</h3>
      ${d.risques.length ? d.risques.map((x) => `<div class="${x.niveau === "eleve" ? "alert" : "warn"}">${pill(x.niveau, x.niveau)} <b>${esc(x.reference)}</b> — ${esc(x.description)}
        <details><summary>Base de calcul</summary>${esc(x.base_calcul)}</details></div>`).join("") : `<p class="muted">Aucun risque signalé.</p>`}

      <h3>Décisions attendues (organe habilité)</h3>
      ${d.decisions_attendues.length ? `<ul class="trace">${d.decisions_attendues.map((x) => `<li><b>${esc(x.reference || "")}</b> ${esc(x.titre || x.type)} — ${esc(x.organe_habilite || "")}</li>`).join("")}</ul>` : `<p class="muted">Aucune.</p>`}

      <details><summary>Paramètres indicatifs (à valider par l'AFI)</summary><pre class="doc">${esc(JSON.stringify(d.parametres_indicatifs, null, 2))}</pre></details>
      <div class="warn">${esc(d.avertissement)}</div>`;
  }

  // ------------------------------------------------------------------------------------------ juridique
  function renderRules() {
    const tb = $("#rules-table tbody");
    const isJuriste = can("juridique.validate");
    tb.innerHTML = state.rules.map((x) => `<tr>
      <td><span class="mono">${esc(x.id)}</span><br>${esc(x.libelle)}<br><span class="hint">${esc(x.fait_generateur || "")}</span></td>
      <td>${pill(x.categorie, x.categorie)}</td>
      <td class="nowrap">${x.duree ? esc(x.duree) + " j<br>" + esc(x.type_jours) + "<br>(" + esc(x.sens) + ")" : "contractuelle"}</td>
      <td>${sourceHtml(x.source)}<details><summary>Origine de la valeur</summary>${esc(x.origine_valeur || "")}${x.commentaire ? "<br>" + esc(x.commentaire) : ""}</details></td>
      <td>${pill(x.statut_validation, x.statut_validation)}${x.validated_by ? `<br><span class="hint">par ${esc(x.validated_by)}</span>` : ""}</td>
      <td class="nowrap">${isJuriste ? `<button class="small" data-rule="${esc(x.id)}">Valider…</button>` : ""}</td></tr>`).join("");
    const s = state.rulesPayload && state.rulesPayload.seuils;
    $("#seuils-block").innerHTML = s ? `<h3>Seuils de la procédure simplifiée ${pill(s.statut_validation, s.statut_validation)}
        ${isJuriste ? `<button class="small" data-rule="SEUILS-SIMPLIFIEE">Valider…</button>` : ""}</h3>
      <div class="table-wrap"><table><thead><tr><th>Catégorie</th><th>Min TTC</th><th>Max TTC</th><th>Bornes</th></tr></thead><tbody>
      ${s.categories.map((c) => `<tr><td>${esc(c.libelle)}</td><td>${fmtDT(c.min_ttc)}</td><td>${fmtDT(c.max_ttc)}</td>
        <td>${c.borne_min_incluse ? "[" : "]"} … ${c.borne_max_incluse ? "]" : "["} <span class="hint">à confirmer</span></td></tr>`).join("")}
      </tbody></table></div>${sourceHtml(s.source)}<p class="hint">${esc(s.origine_valeur || "")}</p>` : "";
  }

  $("#tab-juridique").addEventListener("click", async (e) => {
    const b = e.target.closest("button[data-rule], button[data-activate]");
    if (!b) return;
    if (b.dataset.rule) {
      const form = $("#form-validate");
      form.classList.remove("hidden");
      form.dataset.rule = b.dataset.rule;
      $("#validate-rule-id").textContent = b.dataset.rule;
      form.scrollIntoView({ behavior: "smooth", block: "center" });
      return;
    }
    const r = await api(`/juridique/documents/${b.dataset.activate}/activer`, { method: "POST", body: {} });
    if (!r.ok) { b.insertAdjacentHTML("afterend", errBox(r)); return; }
    loadDocuments();
  });
  $("#validate-cancel").addEventListener("click", () => $("#form-validate").classList.add("hidden"));
  $("#form-validate").addEventListener("submit", async (e) => {
    e.preventDefault();
    const form = e.target;
    const f = new FormData(form);
    const body = { statut: f.get("statut") };
    ["article", "lien", "version_texte", "note_afi_ref", "commentaire"].forEach((k) => { if (f.get(k)) body[k] = f.get(k); });
    const r = await api(`/regles/${encodeURIComponent(form.dataset.rule)}/valider`, { method: "POST", body });
    $$(".alert, .ok-box", form).forEach((n) => n.remove());
    if (!r.ok) { form.insertAdjacentHTML("beforeend", errBox(r)); return; }
    form.reset();
    form.classList.add("hidden");
    await loadRules();
    renderRules();
  });

  $("#form-search").addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = new FormData(e.target);
    const out = $("#search-result");
    out.classList.remove("muted");
    const r = await api("/juridique/recherche", { query: { q: f.get("q"), article: f.get("article"), rang: f.get("rang"),
      date: refDate() } });
    if (!r.ok) { out.innerHTML = errBox(r); return; }
    const d = r.data;
    out.innerHTML = `<h2>${esc(d.resultats.length)} résultat(s)</h2>
      ${d.conflits.map((c) => `<div class="alert"><b>Conflit — ${esc(c.cle)}</b> : ${esc(c.message)}
        <ul class="trace">${c.positions.map((p) => `<li>${esc(p.valeur)} — ${esc(p.reference)} (rang ${esc(p.rang)} ${esc(p.rang_libelle)}) — ${esc(p.article)}</li>`).join("")}</ul></div>`).join("")}
      ${d.resultats.map((x) => `<div class="card" style="margin:.5rem 0;padding:.6rem">
        <div>${pill(x.actif ? "valide" : "inactif", "rang " + x.rang + " · " + x.rang_libelle)} <b>${esc(x.reference)}</b>${x.page ? " — p. " + esc(x.page) : ""}</div>
        <p>${esc(x.extrait)}</p>${sourceHtml({ texte: x.document, article: x.article, version: x.version, lien: x.lien })}</div>`).join("")
        || `<p class="muted">Aucun passage actif ne correspond.</p>`}
      ${d.validation_humaine_requise ? `<div class="warn">Validation humaine requise (administrateur juridique).</div>` : ""}`;
  });

  $("#form-ingest").addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = new FormData(e.target);
    const r = await api("/juridique/documents", { method: "POST", body: { intitule: f.get("intitule"),
      reference: f.get("reference"), rang: Number(f.get("rang")), texte: f.get("texte") || null } });
    const form = e.target;
    $$(".alert, .ok-box, .warn", form).forEach((n) => n.remove());
    if (!r.ok) { form.insertAdjacentHTML("beforeend", errBox(r)); return; }
    const rep = r.data.rapport;
    form.insertAdjacentHTML("beforeend", `<div class="${rep.injection_detectee ? "warn" : "ok-box"}">${esc(rep.message)}
      (${esc(rep.passages)} passage(s))${(rep.phrases_retirees || []).map((p) => `<br>Retiré : « ${esc(p)} »`).join("")}</div>`);
    form.reset();
    loadDocuments();
  });

  async function loadDocuments() {
    const box = $("#docs-list");
    const r = await api("/juridique/documents");
    if (!r.ok) { box.innerHTML = errBox(r); return; }
    const isJuriste = can("juridique.validate");
    box.classList.remove("muted");
    box.innerHTML = r.data.map((d) => `<div style="border-top:1px solid var(--line);padding:.45rem 0">
      ${pill(d.actif ? "valide" : "inactif", d.actif ? "actif" : "inactif")} ${pill("reglementaire", "rang " + d.rang)}
      ${d.injection_detectee ? pill("escalade", "injection signalée") : ""}
      <b>${esc(d.reference)}</b> — ${esc(d.intitule)}<br>
      <span class="hint">statut ${esc(d.statut)} · version ${esc(d.version)} · empreinte ${esc((d.empreinte || "").slice(0, 12))}…</span>
      ${!d.actif && isJuriste ? `<button class="small" data-activate="${d.id}">Activer (validation juridique)</button>` : ""}
    </div>`).join("") || "Aucun document.";
  }

  // ------------------------------------------------------------------------------------------ audit
  async function loadAudit() {
    const tb = $("#audit-table tbody");
    const r = await api("/api/audit", { query: { module: "marches", limit: 100 } });
    if (!r.ok) { tb.innerHTML = `<tr><td colspan="6">${errBox(r)}</td></tr>`; return; }
    tb.innerHTML = r.data.map((x) => `<tr><td>${esc(x.id)}</td><td class="mono">${esc(x.ts)}</td><td>${esc(x.actor)}<br><span class="hint">${esc(x.role)}</span></td>
      <td>${esc(x.action)}</td><td>${esc(x.object_type || "")} ${esc(x.object_id || "")}
        <details><summary>Détails</summary><pre class="doc">${esc(JSON.stringify(x.details, null, 2))}</pre></details></td>
      <td class="mono" title="précédent : ${esc(x.prev_hash)}">${esc((x.hash || "").slice(0, 12))}…</td></tr>`).join("")
      || `<tr><td colspan="6" class="muted">Journal vide.</td></tr>`;
  }
  $("#audit-verify").addEventListener("click", async () => {
    const r = await api("/api/audit/verify");
    const s = $("#audit-status");
    if (!r.ok) { s.innerHTML = errBox(r); return; }
    s.innerHTML = r.data.ok ? pill("ok", `Chaîne intègre — ${r.data.entries} entrées`)
      : pill("ko", `Rupture détectée à l'entrée ${r.data.first_invalid_id}`);
  });

  // ------------------------------------------------------------------------------------------ assistant
  function renderChips() {
    const a = $("#assistant-select").value;
    $("#chips").innerHTML = (CHIPS[a] || []).map((q) => `<button type="button" dir="auto">${esc(q)}</button>`).join("");
  }
  $("#chips").addEventListener("click", (e) => {
    const b = e.target.closest("button");
    if (!b) return;
    $("#chat-input").value = b.textContent;
    $("#chat-form").requestSubmit();
  });
  $("#assistant-select").addEventListener("change", () => { renderChips(); showContext(); });
  $("#lang-select").addEventListener("change", () => {
    const l = $("#lang-select").value;
    $("#chat-input").dir = l === "ar" ? "rtl" : "auto";
  });

  function addMsg(html, cls, dir) {
    const div = document.createElement("div");
    div.className = `msg ${cls}`;
    div.dir = dir || "auto";
    div.innerHTML = html;
    $("#chat-log").appendChild(div);
    $("#chat-log").scrollTop = $("#chat-log").scrollHeight;
    return div;
  }

  $("#chat-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const input = $("#chat-input");
    const message = input.value.trim();
    if (!message) return;
    input.value = "";
    setVoiceStatus("");
    addMsg(esc(message), "user");
    const pending = addMsg("…", "bot");
    const assistant = $("#assistant-select").value;
    const body = { assistant, message, date_reference: refDate() };
    if ($("#lang-select").value) body.lang = $("#lang-select").value;
    if (state.tab === "suivi" && state.selectedRef) body.marche_ref = state.selectedRef;
    if (state.contextes[assistant]) body.contexte = state.contextes[assistant];
    const r = await api("/assistant", { method: "POST", body });
    pending.remove();
    if (!r.ok) { addMsg(esc(errText(r)), "bot refus"); return; }
    const d = r.data;
    state.contextes[assistant] = d.contexte || null;
    showContext();
    const sources = (d.sources || []).map((s) => `• ${esc(s.regle || s.reference || "")} ${esc(s.texte || s.document || "")} — ${esc(s.article)} — ${esc(s.version || "")}`).join("\n");
    const div = addMsg(`${esc(d.message)}${sources ? `<span class="meta" dir="ltr">${sources}</span>` : ""}
      <span class="meta">${esc(d.intention)} · ${esc(d.lang)}${d.reprise ? " · reprise de la question précédente" : ""} · audit n° ${esc(d.audit_id)}</span>`,
      d.refus ? "bot refus" : "bot", d.direction);
    if (d.format === "tableau" && d.tableau) div.insertBefore(renderTable(d.tableau), div.querySelector(".meta"));
    if (d.agent) div.insertBefore(agentTrace(d.agent), div.querySelector(".meta"));
    if (d.mission && d.mission.id) chatMission(div, d.mission.id);
    if (d.donnees && d.donnees.projet && state.tab === "suivi" && state.selectedRef) loadDetail(state.selectedRef);
  });

  // ---------------------------------------------------------------------------------------------------
  // Agent IA : badge du modèle en service et trace des outils appelés (repliée sous chaque réponse)
  // ---------------------------------------------------------------------------------------------------
  function agentTrace(a) {
    const steps = a.etapes || [];
    const secs = ((a.duree_ms || 0) / 1000).toFixed(1).replace(".", ",");
    const ok = a.ok && steps.some((s) => s.ok);
    const head = ok
      ? `🤖 Agent IA · ${steps.length} outil${steps.length > 1 ? "s" : ""} appelé${steps.length > 1 ? "s" : ""} · ${secs} s`
      : `🤖 Agent IA : ${a.erreur || "aucun outil choisi"} — réponse par les règles`;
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
    const notes = [`Modèle : ${a.modele || "?"} (${a.fournisseur === "ollama" ? "local, sur le serveur de l'AFI" : a.fournisseur}).`];
    if (a.synthese) notes.push("Phrase d'introduction rédigée par le modèle et vérifiée par le garde-fou (aucun nombre hors des résultats des outils).");
    if (a.synthese_rejetee) notes.push(`Synthèse du modèle rejetée par le garde-fou : ${a.synthese_rejetee}.`);
    notes.push("Chiffres, références et règles : moteurs déterministes de l'AFI. Arguments non cités par l'utilisateur : écartés.");
    const p = document.createElement("p");
    p.className = "agent-note";
    p.textContent = notes.join(" ");
    det.append(p);
    return det;
  }

  async function initIaBadge() {
    const badge = document.getElementById("ia-badge");
    if (!badge) return;
    try {
      const r = await fetch("/api/ia/statut");
      const s = await r.json();
      badge.textContent = s.agent ? `IA : ${s.modele}${s.local ? " · local" : ""}` : "IA : règles seules";
      badge.title = s.agent
        ? "Agent à outils actif : le modèle découpe la demande et choisit les outils ; les moteurs de l'AFI calculent."
        : "Aucun modèle de langage joignable : réponses par les règles déterministes.";
      badge.classList.toggle("on", !!s.agent);
      badge.hidden = false;
    } catch (_) { /* badge facultatif */ }
  }

  // Tableau construit nœud par nœud (textContent) : aucune donnée n'est interprétée comme du HTML.
  function renderTable(t) {
    const wrap = document.createElement("div");
    wrap.className = "chat-table";
    const table = document.createElement("table");
    if (t.titre) table.createCaption().textContent = t.titre;
    const head = table.createTHead().insertRow();
    (t.colonnes || []).forEach((c) => {
      const th = document.createElement("th");
      th.scope = "col";
      th.textContent = c;
      head.appendChild(th);
    });
    const tbody = table.createTBody();
    (t.lignes || []).forEach((ligne) => {
      const tr = tbody.insertRow();
      ligne.forEach((v) => { tr.insertCell().textContent = v ?? ""; });
    });
    wrap.appendChild(table);
    return wrap;
  }

  const WELCOME = "Bonjour. Je prépare, vérifie, calcule et trace ; je ne décide jamais. Posez votre question en français, "
    + "en arabe, en tunisien ou en anglais. Je garde le fil de la conversation : « ce même marché », « en détail », "
    + "« synthèse courte », « sous forme de tableau ». ↺ repart de zéro.\nمرحبا — نجم نعاونك بالعربية أو بالتونسي.";

  function resetConversation() {
    state.contextes = {};
    $("#chat-log").replaceChildren();
    addMsg(esc(WELCOME), "bot");
    showContext();
  }

  // Bandeau du sujet en cours : l'utilisateur voit ce que l'assistant a retenu (et peut repartir de zéro).
  function showContext() {
    const ctx = state.contextes[$("#assistant-select").value];
    const parts = [];
    if (ctx && ctx.marche_ref) parts.push(`Marché en cours : ${ctx.marche_ref}`);
    if (ctx && ctx.besoin) {
      const b = ctx.besoin;
      const label = [b.quantite, b.objet].filter((v) => v !== null && v !== undefined && v !== "").join(" ") || b.categorie || "";
      parts.push(`Besoin : ${label}${b.montant ? ` — ${fmtDT(b.montant)}${b.est_ht ? " HT" : " TTC"}` : ""}`);
    }
    if (ctx && ctx.sujet === "besoin" && parts.length > 1) parts.reverse();
    const el = $("#chat-context");
    el.textContent = parts.join(" · ");
    el.hidden = !parts.length;
  }
  $("#chat-reset").addEventListener("click", () => { resetConversation(); $("#chat-input").focus(); });

  // ------------------------------------------------------------------------------------------ dictée
  // Même service que Dalila. Hébergée : l'audio est transcrit sur le serveur de l'AFI puis effacé, avec le
  // vocabulaire des marchés publics. Navigateur : reconnaissance Web Speech, après un avertissement explicite.
  // Dans les deux cas le texte est d'abord placé dans la zone de saisie, relu, puis envoyé par l'utilisateur.
  const MIC_LANGS = { fr: "fr-FR", en: "en-US", ar: "ar-TN", tn: "ar-TN" };

  function setVoiceStatus(text) {
    const el = $("#voice-status");
    el.textContent = text || "";
    el.hidden = !text;
  }

  async function initMic() {
    try {
      const res = await fetch("/carte/voix");
      if (res.ok) state.voice = await res.json();
    } catch { /* reconnaissance du navigateur par défaut */ }
    let engine = null;
    if (state.voice.mode === "heberge") {
      if (state.voice.dictee && navigator.mediaDevices && navigator.mediaDevices.getUserMedia && window.MediaRecorder) engine = hostedRecorder();
    } else {
      const Rec = window.SpeechRecognition || window.webkitSpeechRecognition;
      if (Rec) engine = browserRecognizer(Rec);
    }
    if (!engine) return;
    $("#mic-consent-hosted").hidden = state.voice.mode !== "heberge";
    $("#mic-consent-browser").hidden = state.voice.mode === "heberge";
    const consentKey = `marches_mic_${state.voice.mode}`;
    state.micAllowed = localStorage.getItem(consentKey) === "yes";
    const btn = $("#chat-mic");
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
    let rec = null;
    return {
      start(btn) {
        rec = new Rec();
        rec.lang = MIC_LANGS[$("#lang-select").value] || "fr-FR";
        rec.interimResults = true;
        rec.onresult = (e) => {
          $("#chat-input").value = Array.from(e.results).map((x) => x[0].transcript).join(" ").slice(0, 1000);
        };
        rec.onend = () => { btn.classList.remove("listening"); setVoiceStatus("Relisez le texte, corrigez-le si besoin, puis envoyez."); };
        rec.onerror = () => { btn.classList.remove("listening"); setVoiceStatus("Dictée interrompue. Écrivez votre question."); };
        btn.classList.add("listening");
        setVoiceStatus("Je vous écoute… Touchez 🎤 pour terminer.");
        rec.start();
      },
      stop() { if (rec) rec.stop(); },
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
    const params = new URLSearchParams({ domaine: "marches" });
    if ($("#lang-select").value) params.set("lang", $("#lang-select").value);
    try {
      const res = await fetch(`/carte/voix/dictee?${params}`,
                              { method: "POST", headers: { "Content-Type": blob.type || "audio/webm" }, body: blob });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        setVoiceStatus(typeof data.detail === "string" ? data.detail : "Transcription impossible. Écrivez votre question.");
        return;
      }
      if (!data.texte) { setVoiceStatus("Je n'ai rien entendu. Réessayez, ou écrivez votre question."); return; }
      $("#chat-input").value = data.texte.slice(0, 1000);
      $("#chat-input").focus();
      setVoiceStatus("Relisez le texte, corrigez-le si besoin, puis envoyez.");
    } catch {
      setVoiceStatus("Service vocal injoignable. Écrivez votre question.");
    } finally {
      btn.classList.remove("busy");
    }
  }

  $("#chat-toggle").addEventListener("click", () => $("#chat").classList.toggle("open"));
  $("#chat-close").addEventListener("click", () => $("#chat").classList.remove("open"));

  // ---------------------------------------------------------------------------------------------------
  // Agent autonome : missions (plan → pensée → action → observation), décisions humaines, veille
  // ---------------------------------------------------------------------------------------------------
  const MISSION_STATUT = { en_file: "En file d'attente", planification: "Planification…", en_cours: "En cours",
    en_attente_validation: "En attente d'une décision humaine", terminee: "Terminée", arretee: "Arrêtée",
    echec: "Échec", interrompue: "Interrompue" };
  const MISSION_CLS = { en_file: "rappel", planification: "rappel", en_cours: "rappel", en_attente_validation: "echeance",
    terminee: "ok", arretee: "none", echec: "ko", interrompue: "none" };
  const MISSION_ACTIFS = ["en_file", "planification", "en_cours"];
  const ACTION_ICO = { tache: "📋", alerte: "🔔", courrier: "✉️", document: "📄", decision: "⚖️" };
  const ACTION_LIB = { tache: "Tâche", alerte: "Alerte", courrier: "Projet de courrier", document: "Projet de document",
    decision: "Décision demandée" };
  const ACTION_STATUT = { a_faire: "À faire", faite: "Faite", non_lue: "Non lue", lue: "Lue", projet: "Projet à valider",
    en_attente: "En attente", approuvee: "Approuvée", rejetee: "Rejetée" };
  const ACTION_CLS = { a_faire: "rappel", faite: "ok", non_lue: "echeance", lue: "none", projet: "a_valider",
    en_attente: "echeance", approuvee: "ok", rejetee: "ko" };
  const ROLE_LIB = { acheteur: "Service des marchés", direction_technique: "Direction technique",
    direction_financiere: "Direction financière", direction_generale: "Direction générale" };
  const agent = { statut: null, liveId: null, timers: new Map() };

  const el = (tag, cls, text) => {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined && text !== null) n.textContent = text;
    return n;
  };
  const parseJson = (t) => { try { return JSON.parse(t); } catch (_) { return null; } };
  const paramsText = (p) => Object.entries(p || {}).filter(([, v]) => v !== "" && v !== null && v !== undefined)
    .map(([k, v]) => `${k}=${typeof v === "string" ? `« ${v} »` : v}`).join(", ");

  function resumeObservation(e) {
    const o = parseJson(e.contenu);
    if (!o) return e.contenu;
    if (o.erreur) return `⚠ ${o.erreur}${o.consigne ? " — " + o.consigne : ""}`;
    if (o.deja_fait) return "Déjà fait : l'agent ne refait pas cette action.";
    if (o.deja_existant) return `Action déjà ouverte (n° ${o.deja_existant}) : pas de doublon.`;
    if (o.cree) return `${o.cree}${o.responsable ? " → " + o.responsable : ""}${o.destinataire ? " → " + o.destinataire : ""}${o.echeance ? " · échéance " + fmtDate(o.echeance) : ""}`;
    if (o.mis_a_jour) return `${o.mis_a_jour} mis à jour`;
    if (o.demande) return `${o.demande} — ${o.statut}`;
    if (o.montant) return `Pénalités : ${o.montant} (${o.base_calcul || ""})`;
    if (o.retards) return `${o.nombre_marches} marchés · ${o.retards.length} retard(s) · ${(o.echeances || []).length} échéance(s) à surveiller · ${(o.actions_agent_ouvertes || []).length} action(s) déjà ouverte(s)`;
    if (o.reference && o.phase) return `${o.reference} — ${o.phase}${o.retard_jours ? ` · retard ${o.retard_jours} j` : ""}${o.titulaire ? " · " + o.titulaire : ""}`;
    if (o.reponse) return o.reponse.split("\n").slice(0, 2).join(" · ");
    return e.contenu.slice(0, 220);
  }

  // Frise d'une mission construite nœud par nœud (textContent) : rien n'est interprété comme du HTML.
  function missionTimeline(m, { compact = false } = {}) {
    const wrap = el("div", "mission");
    const head = el("div", "mission-head");
    head.append(el("b", null, `Mission n° ${m.id}`), " ");
    const st = el("span", `pill ${MISSION_CLS[m.statut] || "none"}`, MISSION_STATUT[m.statut] || m.statut);
    head.append(st);
    if (MISSION_ACTIFS.includes(m.statut)) head.append(" ", el("span", "spinner", ""));
    const meta = el("span", "muted mission-meta",
      ` ${m.declencheur === "veille" ? "Veille autonome · " : ""}${m.modele || ""}${m.duree_s ? ` · ${String(m.duree_s).replace(".", ",")} s` : ""} · ${m.etapes_utilisees} étape(s)`);
    head.append(meta);
    wrap.append(head);
    if (!compact) wrap.append(el("p", "mission-objectif", `🎯 ${m.objectif}`));
    const etapes = m.etapes || [];
    const plan = etapes.find((e) => e.type === "plan");
    const revisions = etapes.filter((e) => e.type === "revision").length;
    if (plan) {
      const box = el("div", "mission-plan");
      box.append(el("div", "step-title", revisions ? `🗺️ Plan de l'agent · révisé ${revisions} fois` : "🗺️ Plan de l'agent"));
      if (plan.contenu) box.append(el("p", "muted", plan.contenu));
      const ol = el("ol");
      (m.plan || (plan.parametres || {}).plan || []).forEach((p) => ol.append(el("li", null, p)));
      box.append(ol);
      wrap.append(box);
    } else if (MISSION_ACTIFS.includes(m.statut)) {
      wrap.append(el("p", "muted", "🗺️ L'agent établit son plan…"));
    }
    const ol = el("ol", "mission-steps");
    let courant = null;
    etapes.forEach((e) => {
      if (e.type === "plan") return;
      if (e.type === "pensee") {
        courant = el("li", "step");
        const t = el("div", "step-think");
        t.append(el("span", "ico", "🧠"), " ", el("span", null, e.contenu || "…"));
        courant.append(t);
        if (e.outil !== "terminer" && e.outil !== "reviser_plan") {
          const a = el("div", "step-act");
          a.append(el("span", "ico", "🔧"), " ", el("b", null, e.libelle || e.outil), " ",
            el("code", null, `${e.outil}(${paramsText(e.parametres)})`));
          courant.append(a);
        }
        courant.append(el("span", "step-time", `${(e.duree_ms / 1000).toFixed(1).replace(".", ",")} s`));
        ol.append(courant);
        return;
      }
      if (e.type === "observation" || e.type === "action") {
        const li = courant || ol.appendChild(el("li", "step"));
        const o = el("div", `step-obs ${e.type === "action" ? "done" : ""} ${e.ok ? "" : "ko"}`);
        o.append(el("span", "ico", e.type === "action" ? "✅" : (e.ok ? "👁️" : "⚠️")), " ",
          el("span", null, resumeObservation(e)));
        li.append(o);
        if (!compact && e.type === "observation" && e.ok) {
          const d = el("details", "obs-raw");
          d.append(el("summary", null, "Données renvoyées par le moteur"));
          const pre = el("pre", "doc");
          const j = parseJson(e.contenu);
          pre.textContent = j ? JSON.stringify(j, null, 1) : e.contenu;
          d.append(pre);
          li.append(d);
        }
        courant = null;
        return;
      }
      if (e.type === "memoire" || e.type === "revision") {
        const li = el("li", `step step-${e.type}`);
        const lignes = e.type === "memoire" ? (e.contenu || "").split("\n").filter(Boolean) : ((e.parametres || {}).plan || []);
        li.append(el("span", "ico", e.type === "memoire" ? "🗂️" : "🔁"), " ",
          el("b", null, e.type === "memoire" ? "Mémoire : " : "Plan révisé : "),
          el("span", null, e.type === "memoire" ? `${lignes.length} souvenir(s) sur ${((e.parametres || {}).cles || []).join(", ") || "ce dossier"}` : e.contenu));
        const liste = el(e.type === "memoire" ? "ul" : "ol", "step-list");
        lignes.forEach((x) => liste.append(el("li", null, x)));
        li.append(liste);
        ol.append(li);
        courant = null;
        return;
      }
      const li = el("li", `step step-${e.type}`);
      const ico = { decision_humaine: "👤", rapport: "📋", erreur: "⛔" }[e.type] || "•";
      const lib = { decision_humaine: "Décision humaine", rapport: "Rapport de l'agent", erreur: "Incident" }[e.type] || e.type;
      li.append(el("span", "ico", ico), " ", el("b", null, `${lib} : `), el("span", null, e.contenu));
      ol.append(li);
      courant = null;
    });
    wrap.append(ol);
    if (!compact && (m.actions || []).length) {
      wrap.append(el("div", "step-title", `Actions réalisées par l'agent (${m.actions.length})`));
      const list = el("div", "action-list");
      m.actions.forEach((a) => list.append(actionCard(a)));
      wrap.append(list);
    }
    if (!compact && MISSION_ACTIFS.includes(m.statut) && (m.user_id === (state.user || {}).id || can("marches.dg.read"))) {
      const stop = el("button", "small secondary", "■ Arrêter la mission");
      stop.type = "button";
      stop.addEventListener("click", async () => {
        await api(`/agent/missions/${m.id}/arreter`, { method: "POST" });
      });
      wrap.append(stop);
    }
    return wrap;
  }

  function actionCard(a) {
    const card = el("div", `action-card t-${a.type}`);
    const h = el("div", "action-head");
    h.append(el("span", "ico", ACTION_ICO[a.type] || "•"), " ", el("b", null, ACTION_LIB[a.type] || a.type), " ",
      el("span", `pill ${ACTION_CLS[a.statut] || "none"}`, ACTION_STATUT[a.statut] || a.statut));
    if (a.priorite === "haute") h.append(" ", el("span", "pill ko", "priorité haute"));
    card.append(h);
    card.append(el("div", "action-title", a.titre));
    const meta = [];
    if (a.marche_ref) meta.push(a.marche_ref);
    if (a.destinataire) meta.push(`→ ${ROLE_LIB[a.destinataire] || a.destinataire}`);
    if (a.echeance) meta.push(`échéance ${fmtDate(a.echeance)}`);
    if (a.mission_id) meta.push(`mission n° ${a.mission_id}`);
    card.append(el("div", "muted action-meta", meta.join(" · ")));
    if (a.type === "decision" && a.contenu) card.append(el("p", "action-body", a.contenu));
    if (a.decide_par) card.append(el("div", "action-meta", `Décision : ${ACTION_STATUT[a.statut]} par ${a.decide_par} (${a.decide_role}) le ${fmtDate(a.decide_le)}${a.commentaire ? ` — « ${a.commentaire} »` : ""}`));
    if ((a.type === "courrier" || a.type === "document") && a.contenu) {
      const d = el("details");
      d.append(el("summary", null, "Lire le projet"));
      const pre = el("pre", "doc");
      pre.textContent = a.contenu;
      d.append(pre);
      card.append(d);
    }
    const bar = el("div", "action-bar");
    if (a.type === "decision" && a.statut === "en_attente" && can("validation.human") && role() === a.destinataire) {
      const com = el("input");
      com.placeholder = "Commentaire (facultatif)";
      com.maxLength = 500;
      const ok = el("button", "small", "✔ Approuver");
      const ko = el("button", "small secondary", "✖ Rejeter");
      [ok, ko].forEach((b, i) => {
        b.type = "button";
        b.addEventListener("click", async () => {
          b.disabled = true;
          const r = await api(`/agent/actions/${a.id}/decision`, { method: "POST",
            body: { decision: i === 0 ? "approuver" : "rejeter", commentaire: com.value || null } });
          if (!r.ok) { bar.innerHTML = errBox(r); return; }
          if (r.data.mission_reprise) showMission(r.data.mission_reprise);
          loadInbox();
        });
      });
      bar.append(com, ok, ko);
    } else if (a.type === "decision" && a.statut === "en_attente") {
      bar.append(el("span", "muted", `En attente de : ${ROLE_LIB[a.destinataire] || a.destinataire}.`));
    }
    if ((a.type === "tache" && a.statut === "a_faire") || (a.type === "alerte" && a.statut === "non_lue")) {
      if (role() === a.destinataire) {
        const b = el("button", "small secondary", a.type === "tache" ? "Marquer comme faite" : "Marquer comme lue");
        b.type = "button";
        b.addEventListener("click", async () => {
          const r = await api(`/agent/actions/${a.id}/statut`, { method: "POST",
            body: { statut: a.type === "tache" ? "faite" : "lue" } });
          if (r.ok) loadInbox();
        });
        bar.append(b);
      }
    }
    if (bar.childNodes.length) card.append(bar);
    return card;
  }

  // Suivi en direct : la page interroge le serveur jusqu'à la fin (ou l'attente d'une décision humaine).
  function pollMission(id, render) {
    clearTimeout(agent.timers.get(render));
    const tick = async () => {
      const r = await api(`/agent/missions/${id}`);
      if (!r.ok) return;
      render(r.data);
      if (MISSION_ACTIFS.includes(r.data.statut)) agent.timers.set(render, setTimeout(tick, 1500));
      else if (state.tab === "agent") { loadInbox(); loadMissions(); loadVeille(); }
    };
    tick();
  }

  function renderLive(m) {
    const box = $("#mission-live");
    box.hidden = false;
    box.replaceChildren(missionTimeline(m));
  }
  function showMission(id) {
    agent.liveId = id;
    pollMission(id, renderLive);
    if (state.tab === "agent") $("#mission-live").scrollIntoView({ behavior: "smooth", block: "start" });
  }

  async function loadAgent() {
    const r = await api("/agent/statut");
    agent.statut = r.ok ? r.data : null;
    const s = agent.statut;
    const ex = $("#mission-exemples");
    ex.replaceChildren(...((s && s.exemples) || []).map((q) => { const b = el("button", null, q); b.type = "button"; return b; }));
    $("#mission-assistant").querySelector('option[value="dg"]').disabled = !can("marches.dg.read");
    const dispo = $("#mission-dispo");
    if (!s) dispo.textContent = "Statut de l'agent indisponible.";
    else if (!s.disponible) dispo.textContent = "⚠ Aucun modèle de langage joignable : l'agent autonome est indisponible (démarrer Ollama).";
    else if (!s.peut_lancer) dispo.textContent = "Votre rôle consulte les missions ; il ne peut pas en confier.";
    else dispo.textContent = `Modèle : ${s.modele} (local). Une mission dure en général 1 à 3 minutes ; suivez chaque étape en direct.`;
    $("#mission-lancer").disabled = !(s && s.disponible && s.peut_lancer);
    loadInbox();
    loadVeille();
    loadMissions();
    if (agent.liveId) showMission(agent.liveId);
  }

  async function loadInbox() {
    const box = $("#inbox-content");
    const r = await api("/agent/actions", { query: { ouvertes: true } });
    if (!r.ok) { box.innerHTML = errBox(r); return; }
    const all = r.data;
    const decisions = all.filter((a) => a.type === "decision" && a.statut === "en_attente");
    const pourMoi = all.filter((a) => a.destinataire === role() && ["tache", "alerte"].includes(a.type));
    const projets = all.filter((a) => ["courrier", "document"].includes(a.type));
    const autres = all.filter((a) => ["tache", "alerte"].includes(a.type) && a.destinataire !== role());
    const sec = (titre, items, vide) => {
      const s = el("div", "inbox-sec");
      s.append(el("h3", null, `${titre} (${items.length})`));
      if (!items.length) s.append(el("p", "muted", vide));
      items.slice(0, 8).forEach((a) => s.append(actionCard(a)));
      return s;
    };
    box.classList.remove("muted");
    box.replaceChildren(
      sec("⚖️ Décisions en attente", decisions, "Aucune décision en attente."),
      sec("📋 Pour mon service", pourMoi, "Rien pour votre service."),
      sec("✉️ Projets préparés par l'agent", projets, "Aucun projet en cours."),
      sec("🔔 Autres tâches et alertes ouvertes", autres, "Aucune."),
    );
  }

  async function loadVeille() {
    const box = $("#veille-content");
    const s = agent.statut;
    if (!s) { box.textContent = "—"; return; }
    const v = s.veille || {};
    const frag = [];
    frag.push(el("p", "hint", `Chaque jour${v.heure ? ` à ${v.heure}` : " (heure à configurer : AFI_AGENT_VEILLE_HEURE)"}, l'agent passe le portefeuille en revue sans qu'on le lui demande, crée les tâches, alertes et courriers utiles et soumet les décisions à la Direction générale.`));
    if (v.derniere) {
      const d = v.derniere;
      const p = el("p");
      p.append("Dernière veille : ", el("b", null, `n° ${d.id}`), ` du ${fmtDate(d.cree_le)} `,
        el("span", `pill ${MISSION_CLS[d.statut] || "none"}`, MISSION_STATUT[d.statut] || d.statut));
      frag.push(p);
      if (d.rapport) frag.push(el("p", "muted", d.rapport));
      const voir = el("button", "small secondary", "Voir le détail");
      voir.type = "button";
      voir.addEventListener("click", () => showMission(d.id));
      frag.push(voir);
    } else frag.push(el("p", "muted", "Aucune veille encore lancée."));
    if (v.peut_lancer) {
      const b = el("button", "small", "▶ Lancer la veille maintenant");
      b.type = "button";
      b.disabled = !s.disponible;
      b.addEventListener("click", async () => {
        b.disabled = true;
        const r = await api("/agent/veille", { method: "POST", query: { date_reference: refDate() } });
        if (!r.ok) { box.append(el("p", "warn", errText(r))); b.disabled = false; return; }
        showMission(r.data.id);
      });
      frag.push(" ", b);
    }
    box.classList.remove("muted");
    box.replaceChildren(...frag);
  }

  async function loadMissions() {
    const box = $("#missions-list");
    const r = await api("/agent/missions", { query: { limit: 12 } });
    if (!r.ok) { box.innerHTML = errBox(r); return; }
    if (!r.data.length) { box.textContent = "Aucune mission."; return; }
    const ul = el("ul", "missions");
    r.data.forEach((m) => {
      const li = el("li");
      const a = el("button", "linklike", `n° ${m.id} — ${m.objectif.slice(0, 80)}${m.objectif.length > 80 ? "…" : ""}`);
      a.type = "button";
      a.addEventListener("click", () => showMission(m.id));
      li.append(a, " ", el("span", `pill ${MISSION_CLS[m.statut] || "none"}`, MISSION_STATUT[m.statut] || m.statut));
      if (m.declencheur === "veille") li.append(" ", el("span", "pill termine", "veille"));
      ul.append(li);
    });
    box.classList.remove("muted");
    box.replaceChildren(ul);
  }

  $("#mission-exemples").addEventListener("click", (e) => {
    const b = e.target.closest("button");
    if (!b) return;
    $("#mission-objectif").value = b.textContent;
    if (/consultation|acquisition|ordinateurs/i.test(b.textContent)) $("#mission-assistant").value = "passation";
    else if (/revue/i.test(b.textContent) && can("marches.dg.read")) $("#mission-assistant").value = "dg";
    else $("#mission-assistant").value = "suivi";
  });
  $("#form-mission").addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = e.target;
    const btn = $("#mission-lancer");
    btn.disabled = true;
    const r = await api("/agent/missions", { method: "POST", body: { objectif: f.objectif.value.trim(),
      assistant: f.assistant.value, date_reference: refDate() } });
    btn.disabled = false;
    if (!r.ok) { $("#mission-dispo").textContent = errText(r); return; }
    showMission(r.data.id);
    loadMissions();
  });
  $("#inbox-refresh").addEventListener("click", () => loadInbox());

  // Mission lancée depuis le chat : frise compacte, mise à jour en direct dans la bulle de réponse
  function chatMission(div, id) {
    const holder = el("div", "chat-mission");
    div.insertBefore(holder, div.querySelector(".meta"));
    const open = el("button", "small secondary", "Ouvrir dans l'onglet Agent autonome");
    open.type = "button";
    open.addEventListener("click", () => { switchTab("agent"); showMission(id); });
    const render = (m) => {
      holder.replaceChildren(missionTimeline(m, { compact: true }), open);
      if (m.rapport && !MISSION_ACTIFS.includes(m.statut)) holder.append(el("p", "chat-rapport", `📋 ${m.rapport}`));
      $("#chat-log").scrollTop = $("#chat-log").scrollHeight;
    };
    pollMission(id, render);
  }

  // ------------------------------------------------------------------------------------------ démarrage
  $$(".tabs button").forEach((b) => b.addEventListener("click", () => switchTab(b.dataset.tab)));
  $("#user-select").addEventListener("change", (e) => setUser(e.target.value));
  $("#ref-date").value = new Date().toISOString().slice(0, 10);
  $("#ref-date").addEventListener("change", async () => { await loadMarkets(); loadTab(state.tab); });
  resetConversation();
  initMic();
  const initialTab = location.hash.slice(1);
  if (TABS.includes(initialTab) && initialTab !== state.tab) {
    state.tab = initialTab;
    $$(".tabs button").forEach((b) => b.classList.toggle("active", b.dataset.tab === initialTab));
    $$(".tab-panel").forEach((p) => p.classList.toggle("active", p.id === `tab-${initialTab}`));
  }
  $("#logout-btn").addEventListener("click", logout);
  initSession();
  initIaBadge();
})();
